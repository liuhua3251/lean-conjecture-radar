"""Command-line interface for a static checkout and read-only remote indexes."""
import argparse
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .dashboard import render_html
from .matching import check_target, rank_issues, rank_solved
from .readiness import (
    assess_readiness,
    format_readiness_csv,
    format_readiness_markdown,
    format_readiness_table,
)
from .scanner import scan_repo
from .sources import AGGREGATORS, collect


def default_cache():
    home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return home / "conjecture-radar"


def make_parser():
    parser = argparse.ArgumentParser(
        prog="conjecture-radar", description="Find Lean conjectures and check for prior work."
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    commands = parser.add_subparsers(dest="command", required=True)
    modes = [
        ("scan-repo", "Inventory Lean declarations without invoking a toolchain"),
        ("up-for-grabs", "Check unassigned issues explicitly marked up for grabs"),
        ("unclaimed-solved", "Check prior work for locally unproved research-solved declarations"),
        ("check", "Check a specific problem, issue, or declaration for prior work"),
        ("html", "Build a searchable, self-contained dashboard"),
    ]
    for mode, help_text in modes:
        sub = commands.add_parser(mode, help=help_text, description=help_text)
        sub.add_argument("--cache-dir", type=Path, default=default_cache(),
                         help="source caches and last scanned checkout")
        sub.add_argument("--out", type=Path, default=Path("radar.html") if mode == "html" else None,
                         help="output file (default: radar.html for html; stdout for reports)")
        if mode == "scan-repo":
            sub.add_argument("path", type=Path, metavar="FORMAL_CONJECTURES_DIR")
            sub.add_argument("--summary", action="store_true", help="only report aggregate counts")
        else:
            sub.add_argument("--repo-dir", type=Path,
                             help="checkout (also FORMAL_CONJECTURES_DIR or the most recent scan)")
            scope = sub.add_mutually_exclusive_group()
            scope.add_argument("--offline", action="store_true", help="use cached sources only")
            scope.add_argument("--refresh", action="store_true", help="re-fetch even fresh caches")
            sub.add_argument("--ttl", type=int, default=86400, metavar="SECONDS",
                             help="maximum age of a fresh remote cache (default: 86400 seconds)")
            sub.add_argument("--fast-open-prs", action="store_true",
                             help="fetch open PRs via GraphQL instead of all PRs via REST; marks pulls coverage incomplete")
            sub.add_argument("--require-complete", action="store_true",
                             help="write the report, then exit 3 if external coverage is incomplete")
        if mode != "html":
            sub.add_argument("--format", choices=("json", "markdown", "md"), default="json")
        if mode == "unclaimed-solved":
            sub.add_argument(
                "--category", action="append",
                choices=("research solved", "research open", "textbook", "test", "API",
                         "undergraduate", "graduate", "all"),
                help="filter declaration category (repeatable; default: 'research solved'; 'all' for any)",
            )
        if mode == "check":
            sub.add_argument("terms", nargs="+", metavar="TERM",
                             help="problem IDs, keywords, or qualified declaration names")
            sub.add_argument("--name", help="explicit qualified declaration name")
            sub.add_argument("--issue", type=int, help="GitHub issue number")
            sub.add_argument("--fail-on-collision", action="store_true",
                             help="exit 1 if the verdict is collision")
        if mode in ("up-for-grabs", "unclaimed-solved"):
            sub.add_argument("--topic", help="match a topic, e.g. OEIS, Erdős or Wikipedia")
            sub.add_argument("--ams", type=int, help="filter to an AMS classification number")
            sub.add_argument("--status", choices=("all", "clear", "review", "collision", "unknown"),
                             default="all")
    readiness_sub = commands.add_parser(
        "readiness",
        help="Score Lean conjectures for 8 GB RAM / Palomar formalization readiness",
        description="Score Lean conjectures for 8 GB RAM / Palomar formalization readiness",
    )
    readiness_sub.add_argument("path", type=Path, metavar="PATH",
                               help="directory or .lean file to scan")
    readiness_sub.add_argument("--top", type=int, default=None, metavar="N",
                               help="keep only the top N ranked declarations")
    readiness_sub.add_argument("--format", choices=("table", "markdown", "json", "csv"),
                               default="table", help="output format (default: table)")
    readiness_sub.add_argument("--min-score", type=int, default=0, metavar="S",
                               help="minimum feasibility score (0-100, default: 0)")
    readiness_sub.add_argument("--exclude-registered", action="store_true",
                               help="filter out entries referencing palomar-registry.org")
    readiness_sub.add_argument("--github-summary", action="store_true",
                               help="append Markdown summary table to $GITHUB_STEP_SUMMARY")
    readiness_sub.add_argument("--out", type=Path, default=None,
                               help="output file (default: stdout)")
    return parser


def checkout(args, cache_dir):
    explicit = getattr(args, "path", None) or getattr(args, "repo_dir", None)
    requested = explicit or os.environ.get("FORMAL_CONJECTURES_DIR")
    if requested:
        root = Path(requested).expanduser().resolve()
        if not root.is_dir():
            raise ValueError("source directory does not exist: " + str(root))
        return root
    candidates = [Path.cwd()]
    try:
        saved = (cache_dir / "last-checkout").read_text(encoding="utf-8").strip()
        if saved:
            candidates.append(Path(saved))
    except (OSError, UnicodeError):
        pass
    candidates.extend([Path.cwd().parent / "formal-conjectures",
                       Path(__file__).resolve().parents[3] / "formal-conjectures"])
    for root in candidates:
        if (root / "FormalConjectures").is_dir():
            return root.resolve()
    raise ValueError("supply --repo-dir, set FORMAL_CONJECTURES_DIR, or run scan-repo first")


def outside_checkout(path, root):
    target = path.expanduser().resolve()
    if target == root or root in target.parents:
        raise ValueError("choose an output/cache path outside the read-only checkout: " + str(path))
    return target


def atomic_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix="." + path.name + ".", delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(content)
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def source_summary(feeds):
    return {
        key: {**{k: v for k, v in bucket.items() if k != "records"},
              "count": len(bucket["records"])}
        for key, bucket in feeds.items()
    }


def topic_key(name):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", str(name)).casefold() if c.isalnum())


def selected(rows, args):
    for row in rows:
        if args.status != "all" and row["status"] != args.status:
            continue
        if args.ams is not None and args.ams not in row.get("ams", []):
            continue
        if args.topic and topic_key(args.topic) not in topic_key(row.get("topic", "")):
            continue
        yield row


def cell(value):
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace(
        "|", "&#124;").replace("\r", " ").replace("\n", " ")


def markdown(command, data):
    lines = ["# Conjecture Radar · " + command, ""]
    if command == "scan-repo":
        stats = data["stats"]
        lines.extend(["| Metric | Count |", "|---|---:|"])
        for key, value in stats.items():
            if isinstance(value, int):
                lines.append(f"| {cell(key)} | {value:,} |")
        for key, counts in stats.items():
            if isinstance(counts, dict):
                lines.extend(["", f"### {cell(key)}", "", "| Group | Count |", "|---|---:|"])
                lines.extend(f"| {cell(k)} | {v} |" for k, v in counts.items())
        if "declarations" in data:
            lines.extend(["", "| Declaration | Module / line | Category | AMS | Proof link | Sorry | Lines |",
                          "|---|---|---|---|---|---|---:|"])
            for row in data["declarations"]:
                ams = ", ".join(map(str, row["ams"]))
                lines.append("| {} | {}:{} | {} | {} | {} | {} | {} |".format(
                    cell(row["full_name"]), cell(row["module"]), row["line"], cell(row["category"]),
                    ams, "yes" if row["formal_proof"] else "", "yes" if row["sorry"] else "",
                    row["lines"]))
    elif command == "check":
        lines.extend(["| Source | Status | Complete | Records | Detail |", "|---|---|---|---:|---|"])
        for name, bucket in data["sources"].items():
            lines.append("| {} | {} | {} | {} | {} |".format(
                cell(name), cell(bucket["status"]), "yes" if bucket["complete"] else "no",
                bucket["count"], cell(bucket.get("detail", ""))))
        res = data["result"]
        ident_text = ", ".join(f"{item['family']} {item['id']}" for item in res.get("identities", [])) or "none"
        lines.extend([
            "",
            f"- **Query:** {cell(' '.join(res.get('query', [])))}",
            f"- **Declaration:** {cell(res.get('full_name') or 'none')}",
            f"- **Status:** {cell(res['status'])}",
            f"- **Identities:** {cell(ident_text)}",
            "",
            f"## Evidence ({len(res.get('evidence', []))})",
            "",
            "| Source | Kind | Match | URL |",
            "|---|---|---|---|",
        ])
        for item in res.get("evidence", []):
            lines.append("| {} | {} | {} | {} |".format(
                cell(item["source"]), cell(item["kind"]), cell(item["text"]), cell(item.get("url", ""))))
    else:
        lines.extend(["| Source | Status | Complete | Records | Detail |", "|---|---|---|---:|---|"])
        for name, bucket in data["sources"].items():
            lines.append("| {} | {} | {} | {} | {} |".format(
                cell(name), cell(bucket["status"]), "yes" if bucket["complete"] else "no",
                bucket["count"], cell(bucket.get("detail", ""))))
        lines.extend(["", f"## Results ({len(data['results'])})", "",
                      "| Candidate | Topic | Status | Evidence |", "|---|---|---|---|"])
        for row in data["results"]:
            evidence = []
            for item in row.get("evidence", []):
                evidence.append("{}: {} {}".format(item["source"], item["text"], item.get("url", "")))
            lines.append("| {} | {} | {} | {} |".format(
                cell(row["title"]), cell(row.get("topic", "")), row["status"], cell(" / ".join(evidence))))
    return "\n".join(lines) + "\n"


def append_github_summary(summary_path, markdown_content):
    summary_file = Path(summary_path).expanduser().resolve()
    summary_file.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if summary_file.exists():
        existing = summary_file.read_text(encoding="utf-8")
        if existing and not existing.endswith("\n"):
            prefix = "\n"
    with summary_file.open("a", encoding="utf-8") as stream:
        stream.write(prefix + markdown_content)


def run_readiness(args):
    target = args.path.expanduser().resolve()
    if not target.exists():
        raise ValueError("source path does not exist: " + str(target))
    output = outside_checkout(args.out, target) if args.out else None
    data = assess_readiness(
        target,
        top=args.top,
        min_score=args.min_score,
        exclude_registered=args.exclude_registered,
    )
    if args.format == "json":
        content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    elif args.format == "markdown":
        content = format_readiness_markdown(data)
    elif args.format == "csv":
        content = format_readiness_csv(data)
    else:
        content = format_readiness_table(data)
    if output:
        atomic_text(output, content)
    else:
        sys.stdout.write(content)
    if args.github_summary:
        summary_env = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
        if summary_env:
            summary_target = outside_checkout(Path(summary_env), target)
            md_content = content if args.format == "markdown" else format_readiness_markdown(data)
            append_github_summary(summary_target, md_content)
        else:
            print("conjecture-radar: GITHUB_STEP_SUMMARY is not set; skipping summary append",
                  file=sys.stderr)
    return 0


def run(args):
    if args.command == "readiness":
        return run_readiness(args)
    cache = args.cache_dir.expanduser().resolve()
    root = checkout(args, cache)
    outside_checkout(cache, root)
    output = outside_checkout(args.out, root) if args.out else None
    if output and (output == cache or cache in output.parents):
        raise ValueError("choose a report path outside the source cache")
    if getattr(args, "ttl", 0) < 0:
        raise ValueError("--ttl must be nonnegative")
    scan = scan_repo(root)
    complete = True
    if args.command == "scan-repo":
        data = {"stats": scan["stats"]} if args.summary else scan
    else:
        issue_mode = args.command in ("up-for-grabs", "html")
        solved_mode = args.command in ("unclaimed-solved", "html")
        check_mode = args.command == "check"
        names = ["issues", "pulls"]
        if solved_mode or check_mode:
            names += ["palomar", *AGGREGATORS]
        feeds = collect(
            names, cache, offline=args.offline, refresh=args.refresh, ttl=args.ttl,
            fast_open_prs=getattr(args, "fast_open_prs", False),
        )
        sources = source_summary(feeds)
        complete = all(feeds.get(name, {}).get("complete", False) for name in names)
        if check_mode:
            result = check_target(args.terms, scan, feeds, full_name=args.name or "", number=args.issue)
            data = {"command": "check", "complete": complete, "sources": sources, "result": result}
        else:
            categories = tuple(args.category) if getattr(args, "category", None) else ("research solved",)
            issues = rank_issues(scan, feeds) if issue_mode else []
            solved = rank_solved(scan, feeds, categories=categories) if solved_mode else []
            if args.command == "html":
                data = {"scan": scan, "issues": issues, "solved": solved, "sources": sources,
                        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            else:
                results = list(selected(issues if issue_mode else solved, args))
                data = {"command": args.command, "complete": complete, "sources": sources,
                        "status_counts": dict(sorted(Counter(r["status"] for r in results).items())),
                        "results": results}
    if args.command == "html":
        content = render_html(data)
    elif args.format == "json":
        content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    else:
        content = markdown(args.command, data)
    if output:
        atomic_text(output, content)
    else:
        sys.stdout.write(content)
    if args.command == "scan-repo":
        try:
            atomic_text(cache / "last-checkout", str(root) + "\n")
        except OSError as exc:
            print(f"conjecture-radar: could not remember checkout: {exc}", file=sys.stderr)
    if not complete:
        print("conjecture-radar: source coverage is incomplete; see the source statuses.", file=sys.stderr)
    if args.command == "check" and args.fail_on_collision and data["result"]["status"] == "collision":
        return 1
    return 3 if getattr(args, "require_complete", False) and not complete else 0


def main(argv=None):
    args = make_parser().parse_args(argv)
    try:
        return run(args)
    except BrokenPipeError:
        return 0
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"conjecture-radar: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
