"""Palomar Readiness Scorer: comment/string-safe static feasibility analysis for Lean 4."""

import csv
import io
import os
import re
from collections import Counter
from pathlib import Path

from .scanner import (
    _BARRIERS,
    _CLOSE,
    _COMMAND,
    _DECLS,
    _EXCLUDE,
    _MODIFIERS,
    _OPEN,
    _SCOPE,
    _group,
    _metadata,
    _name,
    _qualify,
    _tokens,
)

EXCLUDE_DIRS = _EXCLUDE | {"__pycache__"}
CUSTOM_DEF_KINDS = {"def", "abbrev", "structure"}
TARGET_KINDS = {"theorem", "lemma"}

PURE_TOKENS = (
    "ℝ",
    "Real",
    "ℕ",
    "Nat",
    "ℤ",
    "Int",
    "ℚ",
    "Rat",
    "Finset",
    "Fintype",
    "SimpleGraph",
    "ZMod",
    "Prime",
)
_PURE_SET = set(PURE_TOKENS)

HEAVY_PREFIXES = (
    "MeasureTheory",
    "AlgebraicGeometry",
    "Hardy",
    "CategoryTheory",
    "ProbabilityTheory",
    "ModularForm",
    "RiemannZeta",
    "SmoothManifold",
)
HEAVY_EXACT = {"Scheme", "Manifold", "LocallyRingedSpace"}

TIER_ORDER = ("tier-1-fast", "tier-2-medium", "tier-3-heavy", "excluded")
_PALOMAR_HOST = "palomar-registry.org"
_CSV_COLUMNS = (
    "full_name",
    "name",
    "module",
    "path",
    "line",
    "kind",
    "category",
    "ams",
    "formal_proof",
    "palomar_registered",
    "uses_formal_conjectures_util",
    "custom_defs_count",
    "statement_length",
    "sorry_count",
    "pure_signals",
    "heavy_signals",
    "score",
    "tier",
    "reasons",
)


def _is_literal(word):
    return word.startswith(('"', "'", 'r"', "r#"))


def _match_pure(word):
    return word if word in _PURE_SET else None


def _match_heavy(word):
    if word in HEAVY_EXACT:
        return word
    for prefix in HEAVY_PREFIXES:
        if word.startswith(prefix):
            return prefix
    return None


def _extract_palomar_urls(groups):
    urls = []
    for part in groups:
        for tok in part:
            cleaned = tok.strip('"')
            if _PALOMAR_HOST in cleaned.lower() and cleaned not in urls:
                urls.append(cleaned)
    return urls


def _apply_attributes(row, groups):
    _metadata(row, groups)
    for url in _extract_palomar_urls(groups):
        if url not in row["palomar_urls"]:
            row["palomar_urls"].append(url)
    row["palomar_registered"] = bool(row["palomar_urls"])


def _resolve_readiness_targets(rows, later):
    by_name = {}
    for row in rows:
        by_name.setdefault(row["full_name"], []).append(row)
    for namespace, name, attrs in later:
        scopes = namespace.split(".") if namespace else []
        while True:
            matches = by_name.get(_qualify(".".join(scopes), name), ())
            if matches:
                if len(matches) == 1:
                    _apply_attributes(matches[0], attrs)
                break
            if not scopes or name.startswith("_root_."):
                break
            scopes.pop()


def _record_open_signals(items, pure_set, heavy_set, uses_util):
    for ident in items:
        for part in ident.split("."):
            if part == "FormalConjecturesUtil":
                uses_util = True
            pure = _match_pure(part)
            if pure:
                pure_set.add(pure)
            heavy = _match_heavy(part)
            if heavy:
                heavy_set.add(heavy)
    return uses_util


def score_declaration(entry):
    """Compute deterministic 0-100 feasibility score, 8 GB RAM tier, and reasons."""
    reasons = []
    category = entry["category"]
    cat_lower = category.lower()

    if entry["sorry_count"] == 0:
        reasons.append("already proved locally (0 sorry)")
        return 0, "excluded", reasons
    if entry["palomar_registered"]:
        reasons.append("already registered on palomar-registry.org")
        if entry["formal_proof"]:
            reasons.append("has @[formal_proof] attribute")
        return 0, "excluded", reasons
    if entry["formal_proof"]:
        reasons.append("already has @[formal_proof] attribute")
        return 0, "excluded", reasons
    if cat_lower in {"test", "api"}:
        reasons.append(f"excluded category '{category}'")
        return 0, "excluded", reasons

    score = 65
    reasons.append("base feasibility (65)")

    if cat_lower in {"research solved", "textbook", "undergraduate"}:
        score += 10
        reasons.append(f"category '{category}' (+10)")
    elif cat_lower == "research open":
        score -= 20
        reasons.append("category 'research open' (-20)")
    elif category:
        reasons.append(f"category '{category}' (+0)")

    heavy = entry["heavy_signals"]
    pure = entry["pure_signals"]
    if heavy:
        penalty = min(55, 25 + 15 * (len(heavy) - 1))
        score -= penalty
        reasons.append(f"heavy domain signals: {', '.join(heavy)} (-{penalty})")
    elif pure:
        score += 15
        reasons.append(f"pure domain signals: {', '.join(pure)} (+15)")

    sorries = entry["sorry_count"]
    if sorries == 1:
        score += 5
        reasons.append("single sorry (+5)")
    else:
        penalty = min(20, (sorries - 1) * 5)
        score -= penalty
        reasons.append(f"multiple sorries: {sorries} (-{penalty})")

    stmt_len = entry["statement_length"]
    if stmt_len <= 160:
        score += 5
        reasons.append(f"concise statement ({stmt_len} chars, +5)")
    elif stmt_len <= 400:
        reasons.append(f"moderate statement ({stmt_len} chars, +0)")
    elif stmt_len <= 800:
        score -= 10
        reasons.append(f"long statement ({stmt_len} chars, -10)")
    else:
        score -= 20
        reasons.append(f"very long statement ({stmt_len} chars, -20)")

    custom_defs = entry["custom_defs_count"]
    if custom_defs == 0:
        score += 5
        reasons.append("no custom def/abbrev/structure helpers (+5)")
    elif custom_defs <= 2:
        score -= 5
        reasons.append(f"{custom_defs} custom def/abbrev/structure helper(s) (-5)")
    elif custom_defs <= 5:
        score -= 12
        reasons.append(f"{custom_defs} custom def/abbrev/structure helpers (-12)")
    else:
        score -= 20
        reasons.append(f"{custom_defs} custom def/abbrev/structure helpers (-20)")

    if entry["uses_formal_conjectures_util"]:
        score -= 5
        reasons.append("uses FormalConjecturesUtil (-5)")

    score = max(0, min(100, score))
    if score >= 70:
        tier = "tier-1-fast"
    elif score >= 40:
        tier = "tier-2-medium"
    else:
        tier = "tier-3-heavy"
    return score, tier, reasons


def _scan_readiness_file(source, rel_path):
    tokens = _tokens(source)
    source_lines = source.splitlines()
    module = ".".join(
        part if re.fullmatch(r"[^\W\d][\w'!?]*", part) else f"«{part}»"
        for part in Path(rel_path).with_suffix("").parts
    )
    rows, later, scopes, pending = [], [], [], []
    open_stack = [[]]
    pending_opens = []
    file_heavy_imports = set()
    file_uses_util = False
    custom_defs_count = 0

    current, namespace, depth, i, last_line, command_col = None, "", 0, 0, 0, 0
    while i < len(tokens):
        tok = tokens[i]
        word = tok.text
        first = not i or tok.line != tokens[i - 1].end
        quoted = i > 0 and tokens[i - 1].text in {".", "`"}
        top = depth == 0 and not quoted
        is_decl = top and word in _DECLS and not (i and tokens[i - 1].text in {"let", "have"})
        if top and word in _MODIFIERS:
            j = i + 1
            while j < len(tokens) and tokens[j].text in _MODIFIERS:
                j += 1
            modifier_starts_command = j < len(tokens) and tokens[j].text in _COMMAND
        else:
            modifier_starts_command = False
        is_scope = top and word in _SCOPE
        is_attr = top and word == "@["
        is_barrier = top and word in _BARRIERS and (
            (first and (current is None or tok.column <= command_col))
            or (i and tokens[i - 1].text in _MODIFIERS)
        )
        if current is not None and (is_decl or is_scope or is_attr or is_barrier or modifier_starts_command):
            current["end_line"] = last_line
            current["lines"] = last_line - current["line"] + 1
            current = None

        if is_attr:
            attrs, i = _group(tokens, i)
            pending.extend(attrs)
            continue
        if is_scope:
            pending.clear()
            pending_opens.clear()
            i += 1
            if word == "end":
                if scopes:
                    namespace = scopes.pop()
                if len(open_stack) > 1:
                    open_stack.pop()
                if i < len(tokens) and tokens[i].line == tok.line:
                    if tokens[i].text not in _COMMAND:
                        _, i = _name(tokens, i)
            else:
                scopes.append(namespace)
                open_stack.append(list(open_stack[-1]))
                if word == "namespace":
                    name, i = _name(tokens, i)
                    namespace = _qualify(namespace, name)
                elif word == "section" and i < len(tokens) and tokens[i].line == tok.line:
                    if tokens[i].text not in _COMMAND:
                        _, i = _name(tokens, i)
            continue

        if is_barrier:
            pending.clear()
            if word == "import":
                mod_name, j = _name(tokens, i + 1)
                if mod_name:
                    for part in mod_name.split("."):
                        if part == "FormalConjecturesUtil":
                            file_uses_util = True
                        heavy = _match_heavy(part)
                        if heavy:
                            file_heavy_imports.add(heavy)
                i = j
                continue
            if word == "open":
                j = i + 1
                opened = []
                scoped_in = False
                while j < len(tokens) and tokens[j].line == tok.line:
                    if tokens[j].text == "in":
                        scoped_in = True
                        j += 1
                        break
                    if tokens[j].text in _COMMAND:
                        break
                    ident, stop = _name(tokens, j)
                    if not ident:
                        break
                    opened.append(ident)
                    j = stop
                if scoped_in:
                    pending_opens.extend(opened)
                else:
                    open_stack[-1].extend(opened)
                i = j
                continue
            if word == "attribute" and i + 1 < len(tokens) and tokens[i + 1].text == "[":
                attrs, j = _group(tokens, i + 1)
                if any(
                    p and (p[0] in {"category", "AMS", "formal_proof", "conditional"} or _extract_palomar_urls([p]))
                    for p in attrs
                ):
                    local = i and tokens[i - 1].line == tok.line and tokens[i - 1].text in {"local", "scoped"}
                    while j < len(tokens) and tokens[j].text not in _DECLS | _BARRIERS | _MODIFIERS:
                        if tokens[j].text in {"namespace", "section", "end", "mutual"}:
                            break
                        target, stop = _name(tokens, j)
                        if not target:
                            break
                        if not local:
                            later.append((namespace, target, attrs))
                        j = stop
                i = j
                continue

        if is_decl:
            j = i + 1
            kind = word
            if word == "class" and j < len(tokens) and tokens[j].text == "inductive":
                kind, j = "class inductive", j + 1
            if word == "instance" and j + 1 < len(tokens) and tokens[j].text == "(" and tokens[j + 1].text == "priority":
                while j < len(tokens) and tokens[j].text != ")":
                    j += 1
                j += 1
            name, after = ("", j) if word == "example" else _name(tokens, j)
            if not name and word not in {"instance", "example"}:
                i += 1
                continue
            if kind in CUSTOM_DEF_KINDS:
                custom_defs_count += 1
                pending.clear()
                pending_opens.clear()
                decl_line = source_lines[tok.line - 1]
                command_col = len(decl_line) - len(decl_line.lstrip())
                last_line = tokens[max(i, after - 1)].end
                i = after
                continue
            if kind in TARGET_KINDS:
                pure_set, heavy_set = set(), set(file_heavy_imports)
                decl_uses_util = _record_open_signals(open_stack[-1] + pending_opens, pure_set, heavy_set, False)
                current = {
                    "path": rel_path,
                    "module": module,
                    "namespace": namespace,
                    "name": name,
                    "full_name": _qualify(namespace, name),
                    "kind": kind,
                    "line": tok.line,
                    "end_line": tok.line,
                    "lines": 1,
                    "category": "",
                    "ams": [],
                    "formal_proof": False,
                    "conditional_formal_proof": False,
                    "unconditional_formal_proof": False,
                    "formal_proofs": [],
                    "palomar_urls": [],
                    "palomar_registered": False,
                    "sorry_count": 0,
                    "_stmt_tokens": [],
                    "_in_stmt": True,
                    "_pure_set": pure_set,
                    "_heavy_set": heavy_set,
                    "_decl_uses_util": decl_uses_util,
                }
                _apply_attributes(current, pending)
                rows.append(current)
            pending.clear()
            pending_opens.clear()
            decl_line = source_lines[tok.line - 1]
            command_col = len(decl_line) - len(decl_line.lstrip())
            last_line = tokens[max(i, after - 1)].end
            i = after
            continue

        if current is not None:
            if word == "sorry" and not quoted:
                current["sorry_count"] += 1
            if not _is_literal(word) and not quoted:
                if word == "FormalConjecturesUtil":
                    current["_decl_uses_util"] = True
                pure = _match_pure(word)
                if pure:
                    current["_pure_set"].add(pure)
                heavy = _match_heavy(word)
                if heavy:
                    current["_heavy_set"].add(heavy)
            if current["_in_stmt"]:
                is_assign = (
                    depth == 0
                    and word == ":"
                    and i + 1 < len(tokens)
                    and tokens[i + 1].text == "="
                    and tok.line == tokens[i + 1].line
                    and tok.column + 1 == tokens[i + 1].column
                )
                if is_assign or (depth == 0 and word in {"where", "|"}):
                    current["_in_stmt"] = False
                else:
                    current["_stmt_tokens"].append(word)
            last_line = tok.end

        if word in _OPEN:
            depth += 1
        elif word in _CLOSE:
            depth = max(0, depth - 1)
        i += 1

    if current is not None:
        current["end_line"] = last_line
        current["lines"] = last_line - current["line"] + 1

    _resolve_readiness_targets(rows, later)

    results = []
    for row in rows:
        stmt_tokens = row.pop("_stmt_tokens")
        row.pop("_in_stmt")
        pure_set = row.pop("_pure_set")
        heavy_set = row.pop("_heavy_set")
        decl_uses_util = row.pop("_decl_uses_util")

        row["uses_formal_conjectures_util"] = bool(file_uses_util or decl_uses_util)
        row["custom_defs_count"] = custom_defs_count
        row["statement_length"] = len(" ".join(stmt_tokens))
        row["pure_signals"] = [t for t in PURE_TOKENS if t in pure_set]
        row["heavy_signals"] = sorted(heavy_set)
        score, tier, reasons = score_declaration(row)
        row["score"] = score
        row["tier"] = tier
        row["reasons"] = reasons
        results.append(row)
    return results


def _collect_lean_files(target: Path):
    target = Path(target)
    if not target.exists():
        raise ValueError("source path does not exist: " + str(target))
    if target.is_file():
        return target.parent, [target.name]
    if not target.is_dir():
        raise ValueError("source path is neither a file nor a directory: " + str(target))
    files = []
    for base, dirs, names in os.walk(target, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS)
        for name in names:
            if not name.endswith(".lean"):
                continue
            entry = Path(base) / name
            if not entry.is_symlink() and entry.is_file():
                files.append(entry.relative_to(target).as_posix())
    files.sort()
    return target, files


def assess_readiness(target, *, top=None, min_score=0, exclude_registered=False):
    """Scan a Lean file or directory and score conjectures for 8 GB RAM / Palomar readiness."""
    if top is not None and top < 0:
        raise ValueError("--top must be nonnegative")
    if not (0 <= min_score <= 100):
        raise ValueError("--min-score must be between 0 and 100")

    target_path = Path(target)
    base_dir, files = _collect_lean_files(target_path)
    all_entries = []
    for rel_path in files:
        text = (base_dir / rel_path).read_text(encoding="utf-8")
        all_entries.extend(_scan_readiness_file(text, rel_path))

    filtered = []
    for entry in all_entries:
        if exclude_registered and entry["palomar_registered"]:
            continue
        if entry["score"] < min_score:
            continue
        filtered.append(entry)

    filtered.sort(key=lambda r: (-r["score"], r["path"], r["line"], r["full_name"]))
    if top is not None:
        filtered = filtered[:top]

    counts = Counter(r["tier"] for r in filtered)
    tier_counts = {tier: counts.get(tier, 0) for tier in TIER_ORDER}
    return {
        "command": "readiness",
        "target": str(target_path),
        "files_scanned": len(files),
        "total_scanned": len(all_entries),
        "returned": len(filtered),
        "exclude_registered": bool(exclude_registered),
        "min_score": min_score,
        "tier_counts": tier_counts,
        "results": filtered,
    }


def _md_cell(value):
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("|", "&#124;")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def format_readiness_markdown(data):
    lines = [
        "# Conjecture Radar · readiness",
        "",
        f"- **Target:** `{_md_cell(data['target'])}`",
        f"- **Files scanned:** {data['files_scanned']} | **Declarations scored:** {data['total_scanned']} | **Returned:** {data['returned']}",
        "",
        "| Tier | Count |",
        "|---|---:|",
    ]
    for tier in TIER_ORDER:
        lines.append(f"| {tier} | {data['tier_counts'].get(tier, 0)} |")
    lines.append("")
    if not data["results"]:
        lines.append("_No matching declarations._")
        return "\n".join(lines) + "\n"
    lines.extend([
        "| Score | Tier | Theorem | Module | Category | AMS | Sorries | Registered | Reasons |",
        "|---:|---|---|---|---|---|---:|---|---|",
    ])
    for row in data["results"]:
        ams = ", ".join(map(str, row["ams"]))
        lines.append(
            "| {} | {} | {} | {}:{} | {} | {} | {} | {} | {} |".format(
                row["score"],
                _md_cell(row["tier"]),
                _md_cell(row["full_name"]),
                _md_cell(row["module"]),
                row["line"],
                _md_cell(row["category"] or "uncategorized"),
                _md_cell(ams),
                row["sorry_count"],
                "yes" if row["palomar_registered"] else "no",
                _md_cell("; ".join(row["reasons"])),
            )
        )
    return "\n".join(lines) + "\n"


def format_readiness_table(data):
    header = (
        f"Palomar Readiness · {data['returned']}/{data['total_scanned']} declarations "
        f"(files: {data['files_scanned']}, "
        + ", ".join(f"{t}={data['tier_counts'].get(t, 0)}" for t in TIER_ORDER)
        + ")"
    )
    rows = data["results"]
    if not rows:
        return header + "\nNo matching declarations.\n"

    cols = ["SCORE", "TIER", "SORRY", "REG", "CATEGORY", "AMS", "THEOREM", "MODULE"]
    table_rows = []
    for r in rows:
        table_rows.append([
            str(r["score"]),
            r["tier"],
            str(r["sorry_count"]),
            "yes" if r["palomar_registered"] else "no",
            r["category"] or "uncategorized",
            ",".join(map(str, r["ams"])) or "-",
            r["full_name"],
            f"{r['module']}:{r['line']}",
        ])
    widths = [max(len(cols[idx]), max(len(row[idx]) for row in table_rows)) for idx in range(len(cols))]
    fmt_line = "  ".join(f"{{:<{w}}}" for w in widths)
    sep_line = "  ".join("-" * w for w in widths)
    lines = [header, "", fmt_line.format(*cols), sep_line]
    for row in table_rows:
        lines.append(fmt_line.format(*row))
    return "\n".join(lines) + "\n"


def format_readiness_csv(data):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(_CSV_COLUMNS)
    for row in data["results"]:
        writer.writerow([
            row["full_name"],
            row["name"],
            row["module"],
            row["path"],
            row["line"],
            row["kind"],
            row["category"],
            ",".join(map(str, row["ams"])),
            "true" if row["formal_proof"] else "false",
            "true" if row["palomar_registered"] else "false",
            "true" if row["uses_formal_conjectures_util"] else "false",
            row["custom_defs_count"],
            row["statement_length"],
            row["sorry_count"],
            "; ".join(row["pure_signals"]),
            "; ".join(row["heavy_signals"]),
            row["score"],
            row["tier"],
            "; ".join(row["reasons"]),
        ])
    return buf.getvalue()
