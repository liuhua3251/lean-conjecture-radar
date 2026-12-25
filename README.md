# Lean Conjecture Radar

Find a conjecture to contribute to [formal-conjectures](https://github.com/google-deepmind/formal-conjectures), inspect the local Lean statement, and check what other contributors have already started. Radar indexes a checkout, looks for prior work across GitHub and the Palomar Registry, and builds a searchable HTML dashboard you can open from disk. Its sister project [palomar-lean-kit](https://github.com/liuhua3251/palomar-lean-kit) handles proof preparation and verification after you choose a target.

面向 formal-conjectures 与 Palomar 贡献者的选题工具。它读取本地源码，筛出明确开放认领的 Issue，以及文献已解、在本地仍留有证明占位符的命题。每个候选都带有查重结论和证据来源。项目使用 Python 3.9+ 标准库；本地扫描、离线查重和 HTML 浏览均无需 Lean、Lake 或 Mathlib 构建。

## Quick start · 快速开始

Run the launcher directly from this project. Set `FC` to a local formal-conjectures checkout. A local scan remembers that path for subsequent commands using the same cache. You can also supply `--repo-dir` or set `FORMAL_CONJECTURES_DIR`.

在本项目目录中执行以下命令，把 `FC` 换成已有仓库路径。只想查看本机数据，可直接执行第一、第二条扫描命令和最后的离线看板命令。输出文件应放在被扫描仓库之外。

```sh
FC=../formal-conjectures
bin/conjecture-radar scan-repo "$FC" --summary --format markdown
bin/conjecture-radar scan-repo "$FC" --out inventory.json
bin/conjecture-radar readiness "$FC" --top 20 --exclude-registered

bin/conjecture-radar up-for-grabs --format markdown --out issues.md
bin/conjecture-radar unclaimed-solved --topic OEIS --ams 11 --status clear --out oeis.json
bin/conjecture-radar unclaimed-solved --category textbook --format markdown
bin/conjecture-radar check "Erdős 859" --name Erdos859.erdos_859.variants.positive_density --format markdown
bin/conjecture-radar html --out radar.html
bin/conjecture-radar html --offline --out radar-offline.html
```

Open the generated HTML in a browser. Search declaration names, topics, paths and evidence; filter by topic, category, AMS code or status. Expand a row for its source coordinates or prior-work links. All data, styles and scripts are in the file. Following an external evidence link needs connectivity.

用浏览器直接打开生成的 HTML，即可在 Issue、已解候选、声明和 Lean 文件之间切换。展开行可查看命中原因、链接或源文件行号。看板支持搜索、筛选和分页；来源面板展示每个远端数据源的覆盖状态。通过 `python3 -m pip install .` 可另行安装同名终端命令。直接运行 `bin/conjecture-radar` 无需安装任何 Python 包。

## Commands · 命令

| Command | Inputs and results / 输入与结果 |
|---|---|
| `scan-repo DIR` | Records the module, namespace, declared and qualified names, declaration kind, first/last lines, line span, category, AMS codes, proof links and literal `sorry`. JSON includes the Lean file list, all project filenames and declaration records. Markdown provides statistics and a declaration table. 加 `--summary` 只输出总数和分类统计。 |
| `up-for-grabs` | Starts with open, unassigned GitHub issues. Requires a checked availability option in the actual Markdown list. Unchecked template text, quoted examples, code blocks and checked author claims do not qualify. Compares candidates with project filenames and the titles and bodies of PRs in all states. 即使 PR 省略 `Fixes #…`，也会检索带系列名的题号和相关关键词。 |
| `unclaimed-solved` | Starts with local declarations that contain a `sorry` token and have no attached `formal_proof` link. Defaults to `research solved`, or filter with repeatable `--category` (`research open`, `textbook`, `test`, `API`, `undergraduate`, `graduate`, `all`). Checks open issues, all PRs, Palomar records and three aggregator trees. `--topic` and `--ams` restrict the results. 候选池只表示值得查重，已有条件证明链接的条目也会排除。 |
| `check TERMS…` | Checks a single problem ID, keyword query, `--name DECL`, or `--issue N` across local files, issues, PRs, Palomar, and aggregator trees in one report. Supports `--format markdown` and `--fail-on-collision` (exits 1 on `collision`). 按单题或声明名快速核对撞车证据。 |
| `readiness PATH` | Scores `.lean` conjectures (0–100) for 8 GB RAM / Palomar formalization readiness without running Lean. Supports `--top N`, `--format table\|markdown\|json\|csv`, `--min-score S`, `--exclude-registered`, and `--github-summary`. 离线评估命题在 8 GB 内存环境下的可形式化优先级。 |
| `html --out FILE` | Builds all four views and the source-coverage panel using the same ranking functions as the CLI. 实时来源不可用时仍能浏览真实的本地扫描结果。 |

The CLI defaults to JSON for text reports. Use `--format markdown` for Markdown, `--out` to save, and `--status clear|review|collision|unknown|all` to filter a queue. Topic filters include `Erdős` (or `Erdos`), `Green`, `OEIS` and `Wikipedia`.

### Palomar Readiness (`readiness`) · 可形式化准备度评分

`readiness <dir-or-file>` scans `.lean` files using a comment- and string-safe lexer (skipping `.git`, `.lake`, and `__pycache__`) and scores each `theorem`/`lemma` from `0` to `100` into four 8 GB RAM tiers: `tier-1-fast` (`>= 70`), `tier-2-medium` (`40–69`), `tier-3-heavy` (`< 40`), and `excluded` (already proved with 0 `sorry`, `@[formal_proof]` / `palomar-registry.org`, or `test`/`API`).

```sh
bin/conjecture-radar readiness "$FC" --top 20 --min-score 70 --exclude-registered --format markdown
```

Use `--github-summary` to append the Markdown table to `$GITHUB_STEP_SUMMARY`, or use the repository's composite `action.yml` in GitHub Actions:

```yaml
- uses: liuhua3251/lean-conjecture-radar@v0.3.0
  with:
    path: FormalConjectures
    top: "20"
    exclude-registered: "true"
    github-summary: "true"
```

### Reading a verdict · 如何阅读查重结论

| Status | Meaning / 含义 |
|---|---|
| `clear` | All required inventories were read successfully or supplied by a fresh complete cache, and the matcher found no actionable overlap. 本轮在可检索范围内未发现撞车，证据的有效时间见来源面板。 |
| `review` | There is a related item to inspect, such as a reduction file, a closed unmerged attempt, a different variant or a keyword match. 需要查看证据，再判断是否与目标相同。 |
| `collision` | Strong evidence identifies a competing contribution or existing target, such as an exact registered theorem, an already present statement for a new-conjecture request, or a matching active proof PR. 命中项会保留来源及原因。 |
| `unknown` | Required coverage is incomplete and the available evidence is insufficient for a positive match. 来源缺失、失效或分页失败时，未命中的候选进入这一类。 |

An exact family/number pair such as `A080795` carries more information than an unqualified number. Matching also uses theorem names and descriptive keywords. A merged PR that only introduced a statement may provide context for a subsequent proof. A file in an aggregator's tree can be a partial reduction. The dashboard links to the evidence so that contributors can inspect it. Different mathematical formulations, unpublished work and matches expressed entirely inside file contents can escape a metadata search.

带有明确系列的题号、精确声明名及 PR 状态会参与判断。关键词相同只提示复核。历史上用于添加原命题的 PR 与后来用于补证明的 PR 分开处理。静态扫描识别显式源码声明，包括多行或组合属性、嵌套注释和带引号的标识符；匿名声明使用源码坐标。行数从声明关键字算至其最后一个代码行。工具不展开宏、不检查公理，也不能把 `sorry` 词法标记当作内核验真。

## Sources and caching · 数据源与缓存

GitHub reads use the installed `gh` CLI with `gh api --method GET` (or `gh api graphql` when `--fast-open-prs` is passed, which only reads open PRs and marks `pulls` coverage incomplete so merged/closed PRs are not silently treated as clear). Transient transport and 5xx errors in `gh` and Palomar HTTP reads are retried with exponential backoff, while HTTP 404/409 and rate limits propagate immediately. Configure `gh` for GitHub.com if necessary. Palomar uses Python's HTTPS client. Large initial fetches walk all PR pages and read the aggregators' default-branch trees at pinned commits. Incomplete recursive trees are expanded by subtree. A failed read retains available positive evidence; a missing or stale inventory prevents a clear verdict.

在线模式需要可用的 GitHub CLI 和网络。HTTP 与 `gh` 请求会对瞬时传输错误及 5xx 响应自动指数退避重试，HTTP 404/409 与限流立即透传。加 `--fast-open-prs` 可通过 GraphQL 仅拉取开放 PR（单独缓存，并将覆盖度标为不完整）。Palomar 按游标分页，处理注册表版本变化，并在摘要缩略时读取完整版本记录。缓存按来源和查询范围隔离，默认有效期为 86,400 秒。Linux、macOS 默认缓存路径为 `${XDG_CACHE_HOME:-$HOME/.cache}/conjecture-radar`。用 `--cache-dir DIR` 指定自己的位置，`--refresh` 强制更新，`--offline` 只读缓存。需要把缺失覆盖视为失败时，加 `--require-complete`，程序先输出报告，再返回退出码 3。无网且没有缓存时，Issue 队列可为空；请看 `sources` 的记录。

| Inventory | Public source |
|---|---|
| Issue templates, open issues and all PRs | [google-deepmind/formal-conjectures](https://github.com/google-deepmind/formal-conjectures) |
| Palomar registry | [Public API contract](https://palomar-registry.org/llms.txt) · [Results endpoint](https://data.palomar-registry.org/api/v1/results) |
| Aggregator trees | [open-math-agents](https://github.com/lefttosolve2/open-math-agents) · [lean-proofs](https://github.com/plby/lean-proofs) · [lean-genius](https://github.com/rjwalters/lean-genius) |

## Measured on a real checkout · 实测

The following figures were produced on 2026-12-02, on a Mac running Python 3.9.6, by scanning the working tree at commit `8e11876c1c0c06db5e91d2dbb6e62c09bbb9a75e`. The checkout had no uncommitted changes. Counts cover the entire project, including utility and test modules. Generated dependencies, build directories and VCS metadata are excluded. These figures describe this checkout; the upstream main branch changes over time.

以下为本机实际静态扫描结果。最后一项是远端查重前的本地筛选数量，不能直接理解为可认领数量。

| Metric · 指标 | Count |
|---|---:|
| Project files indexed by name · 参与文件名检索的常规文件 | 2,297 |
| Lean source files · Lean 源文件 | 2,209 |
| Explicit declarations · 显式声明 | 14,602 |
| `theorem` / `lemma` | 9,113 / 1,003 |
| `research open` / `research solved` | 1,926 / 3,233 |
| Declarations with a literal `sorry` · 含证明占位符 | 5,432 |
| Declarations with a proof link · 含形式证明链接 | 1,283 |
| Solved declarations with `sorry` and no proof link · 本地待查候选 | 1,821 |

The local network could not reach the remote services during this run. The real-checkout dashboard records incomplete source coverage. Pagination, matching, source failure and cache behavior are separately exercised with offline fixtures. 本次实测没有给出实时零撞车数量。

## Tests · 测试

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
bin/conjecture-radar --version
```

Fixtures simulate GitHub and Palomar without credentials or network access. The CI matrix targets Ubuntu 24.04 on Python 3.9 and 3.12, and macOS on Python 3.12. If Node is available, the suite also exercises the JavaScript filter and pagination model. 测试使用临时仓库和模拟响应，不需要准备 formal-conjectures 副本或 Lean 工具链。

[Apache License 2.0](LICENSE)
