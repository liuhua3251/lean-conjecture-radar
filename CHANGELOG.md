# Changelog

## 0.2.0 (2026-12-14)

- `check TERMS...` CLI subcommand: check a specific problem identifier, issue number (`--issue`),
  declaration (`--name`), or keyword query against local files, open issues, all PRs, Palomar
  records, and aggregator trees in one step, with JSON/Markdown output and `--fail-on-collision`.
- `unclaimed-solved --category ...`: repeatable category filter (`research solved`, `research open`,
  `textbook`, `test`, `API`, `undergraduate`, `graduate`, `all`; default remains `research solved`).
- `--fast-open-prs`: fetch only open pull requests via GitHub GraphQL (`_gh_graphql` /
  `_open_pulls_graphql`) into a dedicated cache scope, explicitly marking `pulls` coverage as
  incomplete (`live-open-only` / `cached-open-only`) so partial checks are never reported as `clear`.
- Transport resilience: `_http` and `_gh` retry transient TLS/socket/5xx errors and timeouts with
  exponential backoff while preserving immediate propagation of HTTP 404/409, rate limits, and
  client errors.

## 0.1.0 (2026-12-02)

- First release: `scan-repo`, `up-for-grabs`, `unclaimed-solved`, `html`, read-only caching, and
  single-file HTML dashboard.
