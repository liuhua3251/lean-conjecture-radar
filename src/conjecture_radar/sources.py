"""Read-only inventories. A missing or stale inventory cannot clear a collision."""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import subprocess
import tempfile
import time
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

AGGREGATORS = ("lefttosolve2/open-math-agents", "plby/lean-proofs", "rjwalters/lean-genius")
REGISTRY = "https://data.palomar-registry.org"
CACHE_VERSION = 1
GROUPS = ("issues", "pulls", "palomar", *AGGREGATORS)
SLUG = re.compile(r"[\w.-]+/[\w.-]+\Z", re.ASCII)
PALOMAR_ID = re.compile(r"PALOMAR-\d{4}-\d{2}-\d{2}-\d{6}\Z")


class Incomplete(ValueError):
    """Transport worked, but the response cannot support an exhaustive inventory."""


def _require(ok, detail):
    if not ok:
        raise Incomplete(detail)


def _field(row, key, kind):
    _require(isinstance(row, dict) and type(row.get(key)) is kind, f"invalid field {key}")
    return row[key]


def _gh(endpoint):
    # Bind to github.com even if the command is run inside an enterprise checkout.
    result = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "--method", "GET", endpoint],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        timeout=60, check=False, env={**os.environ, "GH_PROMPT_DISABLED": "1"},
    )
    if result.returncode:
        message = result.stderr.decode("utf-8", "replace").lower()
        status = re.search(r"http\s+(\d{3})", message)
        reason = "HTTP " + status.group(1) if status else f"exit {result.returncode}"
        if "rate limit" in message:
            reason += ", rate limited"
        elif any(word in message for word in ("connect", "resolve", "lookup")):
            reason += ", network unavailable"
        raise Incomplete("gh api " + reason)
    return json.loads(result.stdout)


def _http(url):
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "lean-conjecture-radar"})
    with urlopen(req, timeout=30) as response:
        return json.load(response)


def _issues_or_pulls(repo, group, records):
    state = "open" if group == "issues" else "all"
    seen = set()
    for page in itertools.count(1):
        args = urlencode(dict(state=state, sort="created", direction="asc", per_page=100, page=page))
        rows = _gh(f"repos/{repo}/{group}?{args}")
        _require(isinstance(rows, list), f"{group} page is not an array")
        for row in rows:
            number = _field(row, "number", int)
            _require(number > 0 and number not in seen, f"duplicate or invalid {group} number")
            seen.add(number)
            if group == "issues" and "pull_request" in row:
                continue
            state_value = _field(row, "state", str).lower()
            _require(state_value in (("open",) if group == "issues" else ("open", "closed")),
                     f"unexpected {group} state")
            if group == "pulls":
                _require("merged_at" in row and (row["merged_at"] is None or isinstance(row["merged_at"], str)),
                         "invalid merged_at on pull request")
                if row["merged_at"]:
                    state_value = "merged"
            _require("body" in row and (row["body"] is None or isinstance(row["body"], str)),
                     "invalid issue/PR body")
            assignees = [_field(user, "login", str) for user in _field(row, "assignees", list)]
            label_rows = _field(row, "labels", list) if "labels" in row else []
            labels = [label if isinstance(label, str) else _field(label, "name", str)
                      for label in label_rows]
            records.append(dict(number=number, title=_field(row, "title", str),
                                body=row["body"] or "", url=_field(row, "html_url", str),
                                state=state_value, assignees=assignees, labels=labels, draft=bool(row.get("draft")),
                                author=(row.get("user") or {}).get("login", ""), repository=repo))
        if len(rows) < 100:
            return


def _palomar_page_scan(records):
    filters = {"order": "registered", "trust": "all"}
    seen_cursors, seen_ids = set(), set()
    revision = expected = None
    while True:
        page = _http(REGISTRY + "/api/v1/results?" + urlencode(filters))
        _require(_field(page, "schema_version", int) == 1, "unknown Palomar page schema")
        if "dropped" in page:
            _require(not _field(page, "dropped", list), "Palomar reported dropped search terms")
        current = _field(page, "revision", int)
        total = _field(_field(page, "totals", dict), "results", int)
        _require(total >= 0 and (expected is None or total == expected), "registry total changed")
        _require(revision is None or current == revision, "registry revision changed")
        revision, expected = current, total
        rows = _field(page, "entries", list)
        for row in rows:
            pid, version = _field(row, "id", str), _field(row, "version", int)
            _require(PALOMAR_ID.fullmatch(pid) and version > 0 and pid not in seen_ids,
                     "invalid or duplicate registry ID/version")
            seen_ids.add(pid)
            abbr = row.get("abbreviated", False)
            _require(type(abbr) is bool, "invalid abbreviation flag")
            if abbr:
                row = _http(f"{REGISTRY}/entries/{pid}-v{version}.json")
                _require(_field(row, "id", str) == pid and _field(row, "version", int) == version
                         and not row.get("abbreviated"), "versioned record mismatch")
            names = _field(_field(row, "formalization", dict), "theorem_names", list)
            _require(all(isinstance(name, str) for name in names), "invalid theorem names")
            records.append(dict(id=pid, version=version, title=_field(row, "title", str),
                                abstract=_field(row, "abstract", str), theorem_names=names,
                                repository=_field(_field(row, "source", dict), "repository", str),
                                url=f"https://palomar-registry.org/entry?id={pid}&version={version}"))
        _require("next" in page, "missing Palomar cursor")
        cursor = page["next"]
        if cursor is None:
            _require(len(records) == total, "unfiltered registry count differs from totals.results")
            return
        _require(rows, "empty nonterminal Palomar page")
        _require(isinstance(cursor, str) and cursor and cursor not in seen_cursors,
                 "invalid or repeated Palomar cursor")
        seen_cursors.add(cursor)
        filters["cursor"] = cursor


def _palomar(records):
    # A cursor is tied to a registry revision. Never splice different revisions.
    try:
        _palomar_page_scan(records)
    except HTTPError as error:
        if error.code != 409:
            raise
        records.clear()
        _palomar_page_scan(records)


def _read_tree_pages(endpoint):
    recursive = _gh(endpoint + "?recursive=1")
    truncated = _field(recursive, "truncated", bool)
    yield _field(recursive, "tree", list), False
    if truncated:
        # Visible evidence from the first page remains usable if this call fails.
        # Only a complete list of immediate children can recover omitted subtrees.
        immediate = _gh(endpoint)
        _require(not _field(immediate, "truncated", bool), "immediate tree truncated")
        yield _field(immediate, "tree", list), True


def _aggregator(repo, records):
    branch = _field(_gh("repos/" + repo), "default_branch", str)
    branch_ref = quote(branch, safe="")
    branch_tip = _gh(f"repos/{repo}/branches/{branch_ref}")
    commit = _field(branch_tip, "commit", dict)
    commit_sha = _field(commit, "sha", str)
    tree_sha = _field(_field(_field(commit, "commit", dict), "tree", dict), "sha", str)
    _require(all(re.fullmatch(r"[0-9a-f]{40}", val) for val in (commit_sha, tree_sha)),
             "invalid branch tip")
    trees = f"repos/{repo}/git/trees/"
    pending = [("", tree_sha)]
    seen_files = set()
    while pending:
        prefix, sha = pending.pop()
        for items, descend in _read_tree_pages(trees + sha):
            for item in items:
                kind, path = _field(item, "type", str), _field(item, "path", str)
                _require(kind in ("blob", "tree", "commit"), "unknown git tree item type")
                qualified = prefix + path
                if descend and kind == "tree":
                    pending.append((qualified + "/", _field(item, "sha", str)))
                if kind == "blob" and path.endswith(".lean") and qualified not in seen_files:
                    seen_files.add(qualified)
                    records.append(dict(repository=repo, branch=branch, commit=commit_sha,
                                        path=qualified, title=qualified, sha=_field(item, "sha", str),
                                        url=f"https://github.com/{repo}/blob/{commit_sha}/{quote(qualified)}"))


def _cache_scope(name, repo):
    if name == "palomar":
        query = REGISTRY + "/api/v1/results?order=registered&trust=all"
    elif name in AGGREGATORS:
        query = f"github.com/{name}:default_branch:all-lean-tree"
    else:
        state = "open" if name == "issues" else "all"
        query = f"github.com/{repo}/{name}?state={state}&sort=created&direction=asc"
    return {"schema": CACHE_VERSION, "source": name, "query": query}


def _cache_path(directory, scope):
    digest = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()[:24]
    return directory / (scope["source"].replace("/", "--") + "-" + digest + ".json")


def _load_cache(path, scope):
    with path.open(encoding="utf-8") as stream:
        entry = json.load(stream)
    _require(entry.get("scope") == scope and entry.get("complete") is True, "cache scope/format mismatch")
    stamp, rows = entry.get("fetched_at"), _field(entry, "records", list)
    _require(type(stamp) in (float, int) and math.isfinite(stamp), "invalid cache timestamp")
    _require(_field(entry, "count", int) == len(rows), "invalid cache count")
    name = scope["source"]
    required = {"title": str, "url": str, "repository": str}
    if name == "palomar":
        required.update(id=str, abstract=str, theorem_names=list, version=int)
    elif name in AGGREGATORS:
        required.update(path=str, sha=str, commit=str)
    else:
        required.update(number=int, body=str, state=str, assignees=list, labels=list)
    for row in rows:
        for key, kind in required.items():
            value = _field(row, key, kind)
            if kind is list:
                _require(all(isinstance(item, str) for item in value), f"invalid cached {key}")
    return entry


def _store_cache(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
            temp_path = tmp.name
            json.dump(value, tmp, ensure_ascii=False, separators=(",", ":"))
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)


def _collect_one(name, cache_dir, repo, offline, refresh, ttl):
    scope = _cache_scope(name, repo)
    path = _cache_path(cache_dir, scope)
    cached = None
    try:
        cached = _load_cache(path, scope)
        cache_problem = ""
    except FileNotFoundError:
        cache_problem = "no cached snapshot"
    except (OSError, ValueError, TypeError, AttributeError) as error:
        cache_problem = f"unreadable cache ({type(error).__name__})"
    stamp = cached["fetched_at"] if cached else None
    fresh = cached is not None and 0 <= time.time() - stamp < ttl
    if fresh and (offline or not refresh):
        return dict(records=cached["records"], complete=True, status="cached", detail="TTL valid", fetched_at=stamp)
    previous = cached["records"] if cached else []
    if offline:
        return dict(records=previous, complete=False, status="stale" if cached else "unavailable",
                    detail=cache_problem or "offline, TTL expired", fetched_at=stamp)
    records = []
    try:
        if name == "palomar":
            _palomar(records)
        elif name in AGGREGATORS:
            _aggregator(name, records)
        else:
            _issues_or_pulls(repo, name, records)
    except (OSError, ValueError, TypeError, AttributeError, HTTPException, URLError, subprocess.SubprocessError) as error:
        # Keep prior positive evidence when a later page or a refresh failed.
        merged = {r["url"]: r for r in previous}
        merged.update((r["url"], r) for r in records)
        return dict(records=list(merged.values()), complete=False,
                    status="partial" if merged else "unavailable",
                    detail=f"{type(error).__name__}: {error}", fetched_at=stamp)
    stamp = time.time()
    detail = "all pages read"
    try:
        _store_cache(path, dict(scope=scope, count=len(records), records=records,
                                complete=True, fetched_at=stamp))
    except OSError as error:
        detail += f"; cache write failed ({type(error).__name__})"
    return dict(records=records, complete=True, status="live", detail=detail, fetched_at=stamp)


def collect(names, cache_dir: Path, *, offline=False, refresh=False, ttl=86400,
            repo="google-deepmind/formal-conjectures"):
    """Return selected inventories. Offline never accesses the network or writes a cache."""
    if not SLUG.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
        raise ValueError("expected a GitHub owner/repository")
    names = tuple(dict.fromkeys(names))
    if any(name not in GROUPS for name in names):
        raise ValueError("unknown remote source")
    if not math.isfinite(ttl) or ttl < 0:
        raise ValueError("cache TTL must be finite and nonnegative")
    cache_dir = Path(cache_dir)
    return {name: _collect_one(name, cache_dir, repo, offline, refresh, ttl) for name in names}
