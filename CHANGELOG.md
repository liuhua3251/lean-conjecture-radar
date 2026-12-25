# Changelog

## 0.3.0 (2026-12-25)

- `readiness <dir-or-file>` CLI subcommand (`Palomar Readiness Scorer`): comment/string-safe `.lean`
  scanner (skipping `.git`, `.lake`, `__pycache__`) extracting module/theorem names,
  `@[category ...]`, `@[AMS ...]`, `@[formal_proof ...]`, `palomar-registry.org` registration,
  `FormalConjecturesUtil` usage, custom `def`/`abbrev`/`structure` count, statement length,
  `sorry` count, and domain signals (lightweight `ℝ`/`ℕ`/`Finset`/`SimpleGraph` vs heavy
  `MeasureTheory`/`AlgebraicGeometry`/`Hardy`).
- Deterministic `0–100` feasibility score, explanatory `reasons` list, and 8 GB RAM tiers
  (`tier-1-fast`, `tier-2-medium`, `tier-3-heavy`, `excluded`).
- `--top N`, `--format table|markdown|json|csv`, `--min-score S`, `--exclude-registered`, and
  `--github-summary` (appends Markdown table to `$GITHUB_STEP_SUMMARY`).
- Root composite GitHub Action `action.yml` wrapping `bin/conjecture-radar readiness`.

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
