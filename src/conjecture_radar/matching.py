"""Index local and remote records by mathematical identity and triage candidates."""
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from .sources import AGGREGATORS

ISSUE_FEEDS = ("issues", "pulls")
SOLVED_FEEDS = ("issues", "pulls", "palomar") + AGGREGATORS
ORDER = {"clear": 0, "unknown": 1, "review": 2, "collision": 3}

# Every number must carry a collection name. GitHub issue numbers are a separate index.
GAP = r"[\s./_:#«»–—'’-]*"
PATTERNS = {
    "OEIS": [r"\boeis" + GAP + r"a?" + GAP + r"(\d{1,6})(?!\d)",
             r"(?<![a-z0-9])a(\d{6})(?!\d)"],
    "Erdős": [r"\berdos(?:\s*[-’']?s)?(?:[\s_/.-]*(?:problems?|conjecture))?"
              + GAP + r"(\d{1,5})(?!\d)", r"erdosproblems\.com/(?:forum/thread/)?(\d+)"],
    "Green": [r"\bgreen(?:['’]?s)?(?:[\s_/.-]*(?:open[\s_-]*)?problems?)?"
              + GAP + r"(\d{1,4})(?!\d)"],
    "MathOverflow": [r"\bmathoverflow(?:\.net/(?:questions|q))?" + GAP + r"(\d+)",
                     r"\bmo[\s_:#.-]+(\d{4,})\b"],
    "WOWII": [r"\b(?:wow\s*(?:ii|2)|written[\s_-]*on[\s_-]*the[\s_-]*wall[\s_-]*(?:ii|2))"
              + GAP + r"(?:graph[\s_.-]*)?(?:conj(?:ecture)?\.?)?" + GAP + r"(\d+)",
              r"\bgraphconjecture" + GAP + r"(\d+)"],
    "Hilbert": [r"\bhilbert(?:['’]s)?(?:[\s_.-]*problems?)?" + GAP + r"(\d+)"],
    "Litt": [r"\blitt(?:['’]s)?(?:[\s_.-]*problems?)?" + GAP + r"(\d+)"],
    "OpenQuantum": [r"\bopen[\s_-]*quantum[\s_-]*problems?" + GAP + r"(\d+)"],
    "Kourovka": [r"\bkourovka(?:[\s_.-]*(?:notebook|problem))*" + GAP + r"(\d+[._]\d+[a-z]?)"],
    "arXiv": [r"\barxiv(?:\.org/(?:abs|pdf))?" + GAP + r"(\d{4}\.\d{4,5})(?:v\d+)?"],
}
PATTERNS = {key: [re.compile(rule) for rule in rules] for key, rules in PATTERNS.items()}
STOP = set(("the a an at of in on as or is for from with by are be has have that this its some every any "
            "and if to all implies about where given which their does there conjecture conjectures theorem "
            "formalize formalise formalization formalisation formalizing formalising problem problems solved "
            "solve proof proofs prove proving link add adds added feat fix fixed collection references "
            "lean lean4 formal formalconjectures formalconjecturesformathlib google deepmind research open "
            "issue issues github comment proposed proposal question math mathematics statement statements "
            "request new update show associated namespace category api github com org https http www "
            "mathlib exercise lemma lemmas other erdos greens oeis mathoverflow arxiv copyright "
            "conjectured variant variants number numbers test readme main challenge solution "
            "following repository grabs plan type prerequisite suggested adding would like somebody "
            "else version using file files theorem conjecture result established known").split())
PROOF_WORD = re.compile(r"\b(?:prov(?:e[sd]?|ing)|proofs?|disprov\w*|refut\w*|counterexamples?|palomar|solv(?:e[sd]?|ing))\b")
STATEMENT_PR = re.compile(r"\b(?:statement|state|formaliz\w*|formalis\w*|add\w*)\b")
ACTIVE_CLAIM = re.compile(r"\b(?:i(?:['’]m| am)|we(?:['’]re| are))\s+(?:working on|proving|formalizing)"
                          r"|\b(?:i|we)\s+(?:will|plan to)\s+(?:prove|formalize)\b")
PARTIAL = re.compile(r"(?i)(?:\breductions?[/.:]|[./]R\d+(?:\b|[._/])|[./]H\d+(?:\b|[._/])|(?:\b|[._/])(?:wip|partial|subcase)(?:\b|[._/]))")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
CHECK = re.compile(r"^ {0,3}[-*+]\s+\[[xX]\]\s+(.*)$")
CLAIM = re.compile(r"^i plan on (?:adding this (?:conjecture|erdos problem) to the repository|working on this issue)\b")
GRABS = re.compile(r"^this issue is up for grabs(?:\s*:\s*i would like to see this "
                   r"(?:(?:conjecture|erdos problem) added|misformalization fixed) by somebody else)?[.!]?\s*$")
FC_URL = r"https?://github\.com/google-deepmind/formal-conjectures/issues/"
FC_REF = re.compile(r"(?:\bgoogle-deepmind/formal-conjectures#|" + FC_URL + r")(\d+)\b")
LOCAL_REF = re.compile(r"(?<![\w/])#(\d+)\b")
CLOSE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)(?:\s*:)?\s+"
                   r"(?:(?:google-deepmind/formal-conjectures)?#|" + FC_URL + r")(\d+)\b")


def fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(c)).lower()


def prose(text):
    """Skip quotes, code fences, indented code and HTML comments in GitHub Markdown."""
    text = re.sub(r"<!--.*?(?:-->|\Z)", "", str(text or ""), flags=re.S)
    marker = None
    lines = []
    for line in text.splitlines():
        if marker:
            if re.fullmatch(r" {0,3}" + re.escape(marker[0]) + "{%d,}\\s*" % len(marker), line):
                marker = None
            continue
        opening = FENCE.match(line)
        if opening:
            marker = opening.group(1)
        elif not line.startswith(("    ", "\t")) and not line.lstrip().startswith(">"):
            lines.append(line)
    return "\n".join(lines)


def checked_choices(body):
    return [fold(m.group(1)).strip() for line in prose(body).splitlines()
            for m in [CHECK.match(line)] if m]


def available(body):
    checked = checked_choices(body)
    return any(GRABS.match(s) for s in checked) and not any(CLAIM.match(s) for s in checked)


def issue_subject(body):
    """Keep quoted statements and identifiers while removing GitHub template prompts."""
    prompts = (
        "a description, ideally with some reference", "a clear and concise description of what",
        "please also add a permalink here", "if available provide a (counter)example",
        "showing that the formalization does not faithfully represent", "if available a suggestion of how",
        "add any other context about the problem here", "mathematical context that needs to be formalized",
        "consider linking any open mathlib", "[copy the main statement from erdosproblems.com here]",
        "https://www.erdosproblems.com/[put a number here!]", "status: open",
    )
    headings = {
        "what is the conjecture", "what is the erdos problem?", "prerequisites needed",
        "choose either option", "describe the misformalization", "trivial proof/disproof",
        "suggested fix", "additional context", "ams categories",
    }
    subject = []
    for raw in re.sub(r"<!--.*?(?:-->|\Z)", "", body, flags=re.S).splitlines():
        line = re.sub(r"^(?:\s*>)+\s*", "", raw).strip()
        if line.startswith("#"):
            line = line.lstrip("#").strip()
            if fold(line) in headings or line.lower().startswith("[ams categories]"):
                continue
        if (not line or line.startswith(("```", "~~~")) or line.lower().startswith(prompts)
                or re.match(r"(?:[-*+]\s+)?(?:\[[ xX]\]|ams[- :])", line, re.I)):
            continue
        subject.append(line)
    return "\n".join(subject)


def identities(text):
    normalized = fold(text)
    result = set()
    for family, rules in PATTERNS.items():
        for rule in rules:
            for match in rule.finditer(normalized):
                number = match.group(1)
                number = str(int(number)) if number.isdigit() else number.replace("_", ".")
                result.add((family, number))
    return result


def words(value):
    value = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(value))
    return {w for w in re.findall(r"[a-z]{3,}", fold(value)) if w not in STOP}


def references(value):
    value = re.sub(r"(`+)[^\n]*?\1", "", fold(value))
    result = {int(m.group(1)) for m in FC_REF.finditer(value)}
    for m in LOCAL_REF.finditer(value):
        # The hash in "Erdős problem #123" is part of a mathematical identifier.
        prefix = value[max(0, m.start() - 40):m.start()]
        if not re.search(r"(?:erdos|greens?|oeis|wowii|mathoverflow|problems?|conjecture)\s*$", prefix):
            result.add(int(m.group(1)))
    closing = set()
    for m in CLOSE.finditer(value):
        prefix = value[max(0, m.start() - 40):m.start()]
        if not re.search(r"\b(?:not|never|won['’]t|doesn['’]t)(?:\s+\w+){0,2}\s*$", prefix):
            closing.add(int(m.group(1)))
    return result, closing


def items(value):
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, str)]
    return [value] if isinstance(value, str) else []


def normalized_name(value):
    return fold(value).replace("«", "").replace("»", "")


def qualified_names(value):
    value = re.sub(r"\.lean\b", "", normalized_name(value))
    return set(re.findall(r"(?<![\w.])[^\W\d]\w*(?:\.[^\W\d]\w*)+", value))


@dataclass
class Entry:
    source: str
    title: str
    body: str
    url: str
    state: str
    ids: set
    title_ids: set
    tokens: set
    title_tokens: set
    refs: set
    closes: set
    names: set
    theorem_names: set
    number: int
    claimed: bool


class Index:
    def __init__(self, scan, feeds, with_local=False, required=None):
        self.entries = []
        self.by_id = defaultdict(list)
        self.by_token = defaultdict(list)
        self.by_ref = defaultdict(list)
        self.by_name = defaultdict(list)
        required = tuple(required) if required is not None else (ISSUE_FEEDS if with_local else SOLVED_FEEDS)
        self.missing = [name for name in required if not feeds.get(name, {}).get("complete")]
        if with_local:
            for path in scan.get("filenames", scan.get("files", [])):
                if isinstance(path, dict):
                    path = path.get("path")
                if isinstance(path, str):
                    self.add("local", path, "", path, "local")
        for source in required:
            feed = feeds.get(source, {})
            for rec in feed.get("records", []):
                if not isinstance(rec, dict):
                    continue
                if source in ("issues", "pulls"):
                    self.add(source, rec.get("title", ""), rec.get("body", ""), rec.get("url", ""),
                             fold(rec.get("state", "")), rec.get("number"), claimed=bool(rec.get("assignees")))
                elif source == "palomar":
                    aliases = items(rec.get("theorem_names")) + items(rec.get("theorems"))
                    body = aliases + items(rec.get("abstract")) + items(rec.get("repository"))
                    self.add(source, rec.get("title", ""), "\n".join(body),
                             rec.get("url", ""), "registry", theorem_names=aliases)
                elif source in AGGREGATORS:
                    path = rec.get("path", "")
                    if path.lower().endswith(".lean"):
                        self.add(source, path, "", rec.get("url", ""), "artifact")

    def add(self, source, title, body, url, state, number=None, theorem_names=(), claimed=False):
        title = str(title or "")
        body = re.sub(r"<!--.*?(?:-->|\Z)", "", str(body or ""), flags=re.S)
        title_ids = identities(title)
        title_tokens = words(title)
        content = title + "\n" + body
        refs, closes = references(title + "\n" + prose(body)) if source == "pulls" else (set(), set())
        names = qualified_names(content)
        declared = {normalized_name(s) for s in theorem_names}
        if source == "issues":
            plain = prose(body)
            # An unchecked template option must not become a self-claim.
            narrative = "\n".join(s for s in plain.splitlines()
                                  if not re.match(r"^\s*[-*+]\s+\[[ xX]\]", s))
            claimed = (claimed or any(CLAIM.match(choice) for choice in checked_choices(body))
                       or bool(ACTIVE_CLAIM.search(fold(narrative))))
        entry = Entry(source, title, body, str(url or ""), state, title_ids | identities(body), title_ids,
                      title_tokens | words(body), title_tokens, refs, closes, names, declared, number, claimed)
        key = len(self.entries)
        self.entries.append(entry)
        for ident in entry.ids:
            self.by_id[ident].append(key)
        for term in entry.tokens:
            self.by_token[term].append(key)
        for ref in entry.refs | entry.closes:
            self.by_ref[ref].append(key)
        for name in names | declared:
            self.by_name[name].append(key)

    def candidates(self, ids, tokens, number, full_name):
        hits = set(self.by_ref.get(number, ()))
        hits.update(self.by_name.get(normalized_name(full_name), ()))
        for ident in ids:
            hits.update(self.by_id.get(ident, ()))
        # Rare terms can locate unnumbered topics without pairing every candidate
        # with every proof file. A lone uncommon word remains a weak signal.
        terms = sorted((t for t in tokens if self.by_token.get(t)),
                       key=lambda t: (len(self.by_token[t]), t))[:7]
        overlap = Counter()
        for term in terms:
            postings = self.by_token[term]
            if len(postings) <= 1500:
                overlap.update(postings)
        hits.update(key for key, count in overlap.items() if count >= 2 or
                    any(len(t) >= 8 and t in self.entries[key].tokens and
                        len(self.by_token[t]) <= 12 for t in terms))
        return sorted(hits)


def evidence(source, kind, text, url=""):
    return dict(source=source, kind=kind, text=text, url=url)


def classify(entry, ids, tokens, full_name, issue_number, is_correction):
    source, state = entry.source, entry.state
    if source == "issues" and (entry.number == issue_number or entry.state != "open"):
        return None
    subject = entry.ids & ids
    primary = bool(entry.title_ids & ids)
    overlap = tokens & entry.tokens
    name = normalized_name(full_name)
    exact = bool(name) and (name in entry.names or name in entry.theorem_names)
    partial = bool(PARTIAL.search(entry.title))
    if issue_number and source == "pulls" and issue_number in entry.refs | entry.closes:
        closing = issue_number in entry.closes
        strong = closing and state in ("open", "merged")
        return ("collision" if strong else "review", state + ("-closing-ref" if closing else "-reference"))
    if subject or exact:
        if source == "issues":
            if entry.claimed or PROOF_WORD.search(fold(entry.title)):
                return ("review", "claimed-issue" if entry.claimed else "proof-issue")
            return ("review" if issue_number else "clear", "related-issue")
        if source == "local":
            if is_correction and primary:
                return ("clear", "file-under-correction")
            return ("collision" if primary and entry.title.endswith(".lean") else "review", "existing-file")
        if source == "pulls":
            # Numbers in the body often refer to related work. A closed,
            # unmerged submission is evidence of an attempt, not a live claim.
            title = fold(entry.title)
            proof_title = bool(PROOF_WORD.search(title))
            if (not issue_number or is_correction) and state == "merged" and not proof_title and STATEMENT_PR.search(title):
                content = fold(entry.body)
                marker = ("formal_proof using" in content or "palomar-registry.org/entry" in content or
                          bool(re.search(r"(?:we |this pr |this pull request )(?:proves?|disproves?)\b", content)))
                if not marker:
                    return ("clear", "merged-statement-context")
            base = re.fullmatch(r"(?:erdos_?\d+|green_?\d+|conjecture(?:\d+)?|problem_?\d+)", name.split(".")[-1])
            variant = bool(re.search(r"\b(?:variant|case|subproblem|conditional)\b", title))
            broad_base = bool(base and "variants" not in name and not variant and
                              (not name.split(".")[-1].startswith("conjecture") or name.endswith(".conjecture")))
            strong = primary if issue_number else proof_title and (exact or primary and broad_base)
            return ("collision" if strong and state in ("open", "merged") and not partial else "review",
                    state + ("-primary" if primary or exact else "-mention"))
        if source == "palomar":
            same_theorem = bool(name and name in entry.theorem_names)
            return ("collision" if same_theorem or (primary and issue_number) else "review",
                    "registered-theorem" if same_theorem else "registered-related")
        # A file tree alone cannot certify absence of sorry, axioms or stubs.
        return ("review", "partial-artifact" if partial else "related-artifact")
    if source == "issues" and not issue_number and not entry.claimed and not PROOF_WORD.search(fold(entry.title)):
        return None
    if len(overlap) >= 2 or any(len(t) >= 8 for t in overlap):
        return ("review", "keyword-overlap")
    return None


def assess(index, ids, tokens, full_name="", number=None, is_correction=False):
    status = "clear"
    records = []
    for key in index.candidates(ids, tokens, number, full_name):
        entry = index.entries[key]
        result = classify(entry, ids, tokens, full_name, number, is_correction)
        if result:
            severity, kind = result
            if ORDER[severity] > ORDER[status]:
                status = severity
            records.append((severity, evidence(entry.source, kind, entry.title, entry.url)))
    records.sort(key=lambda pair: (-ORDER[pair[0]], pair[1]["kind"] == "keyword-overlap",
                                   pair[1]["source"], pair[1]["text"]))
    evidence_rows = [row for _, row in records]
    if not ids and not tokens:
        evidence_rows.append(evidence("matching", "no-identity", "No distinctive title or problem identifier"))
        if status == "clear":
            status = "unknown"
    if index.missing:
        evidence_rows.append(evidence("coverage", "incomplete", ", ".join(index.missing)))
        if status == "clear":
            status = "unknown"
    return status, evidence_rows


def row_order(row):
    return (ORDER[row["status"]], row.get("lines", 0), str(row.get("title", "")), row.get("number", 0))


def rank_issues(scan, feeds):
    index = Index(scan, feeds, with_local=True)
    rows = []
    for item in feeds.get("issues", {}).get("records", []):
        title, body = str(item.get("title", "")), str(item.get("body") or "")
        if fold(item.get("state", "")) != "open" or item.get("assignees") or not available(body):
            continue
        subject = issue_subject(body)
        ids = identities(title) | identities(subject)
        ams = {int(s) for s in re.findall(r"\bams[-\s:]+(\d{1,2})\b", fold(prose(body)))}
        for label in item.get("labels", []):
            name = label.get("name", "") if isinstance(label, dict) else str(label)
            ams.update(map(int, re.findall(r"\bams[-\s:]+(\d{1,2})\b", fold(name))))
        number = item.get("number")
        is_correction = any("misformalization fixed" in c for c in checked_choices(body))
        status, hits = assess(index, ids, words(title) | words(subject), number=number,
                              is_correction=is_correction)
        rows.append(dict(item, title=title, topic=", ".join(sorted({family for family, _ in ids})) or "Other",
                         ams=sorted(ams), status=status, evidence=hits))
    return sorted(rows, key=row_order)


def rank_solved(scan, feeds, categories=("research solved",)):
    index = Index(scan, feeds)
    allowed = None if (categories is None or "all" in categories) else set(categories)
    rows = []
    for decl in scan.get("declarations", []):
        if (not decl.get("sorry") or
                any(decl.get(k) for k in ("formal_proof", "unconditional_formal_proof", "conditional_formal_proof"))):
            continue
        if allowed is not None and decl.get("category") not in allowed:
            continue
        path = str(decl.get("path", ""))
        name = str(decl.get("full_name") or decl.get("name") or "")
        title = str(decl.get("title") or name)
        ident = identities(path) | identities(name)
        terms = words(name) | words(title) | words(path.split("/")[-1])
        status, hits = assess(index, ident, terms, full_name=name)
        topic = ", ".join(sorted({family for family, _ in ident}))
        if not topic:
            topic = path.split("/")[1] if "/" in path else "Other"
        rows.append(dict(decl, title=title, ams=decl.get("ams") or [], topic=topic,
                         status=status, evidence=hits))
    return sorted(rows, key=row_order)


def check_target(terms, scan, feeds, *, full_name="", number=None):
    index = Index(scan, feeds, with_local=True, required=SOLVED_FEEDS)
    joined = " ".join(str(t) for t in terms if str(t).strip())
    resolved_name = str(full_name or "").strip()
    if not resolved_name:
        for term in terms:
            found = sorted(qualified_names(str(term)))
            if found:
                resolved_name = found[0]
                break
    ident = identities(joined) | identities(resolved_name)
    tokens = words(joined) | words(resolved_name)
    status, hits = assess(index, ident, tokens, full_name=resolved_name, number=number)
    return {
        "query": [str(t) for t in terms],
        "full_name": resolved_name,
        "issue_number": number,
        "identities": [{"family": fam, "id": num} for fam, num in sorted(ident)],
        "tokens": sorted(tokens),
        "status": status,
        "evidence": hits,
    }
