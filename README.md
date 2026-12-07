# DocMend

Evidence-bound documentation maintenance for Python repositories. DocMend compares two immutable Git commits, maps changed code to Markdown sections, diagnoses drift and proposes narrowly scoped repairs. A Docker GitHub Action and an installable Python CLI expose the same modules.

**Version 0.3.0 is a prerelease pilot, not a production certification.** See [validation and remaining release gates](docs/VALIDATION.md). The runtime has no third-party Python dependencies. Python 3.11+ and Git are required; local validation uses Python 3.12.

## What happens when a default changes?

```python
# Before                    # After
# def fetch(url, timeout=30) # def fetch(url, timeout=60)
```

Documentation written as **Signature:** followed by the code span `fetch(url, timeout=30)` receives a targeted correction. An example that explicitly chooses `timeout=30` may remain valid; DocMend does **not** automatically change it. Ambiguous, behavioural and model-generated changes require review.

## Run it now, without keys

From this directory:

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
PYTHONPATH=src python scripts/demo.py --output artifacts/demo
```

Open `artifacts/demo/before-repair/summary.md`, `safe.patch` and `report.json`, then compare the report under `after-repair/`. The demo creates an isolated temporary Git repository and never modifies your source repository.

Install the CLI:

```sh
python -m pip install .
docmend --version
docmend init --repo /path/to/repository
docmend check --repo /path/to/repository --base BASE_COMMIT --head HEAD
```

`docmend init` looks at the repository and writes two files: `.docmend.toml`, with include patterns for the file types it finds (Markdown, MDX, reStructuredText, JavaScript/TypeScript) and one scope per package folder in a monorepo, and `.github/workflows/docmend.yml`, which reports on every pull request without failing it. Use `--fail-on stale` or `--fail-on review` to make the workflow block merges, `--no-workflow` for the config only, and `--force` to replace existing files. Review both files and commit them to the default branch.

The base and head commits must exist locally. The analysis uses Git blobs, not uncommitted working-tree code. Config is read from `.docmend.toml` at the **base** commit; untrusted PR config cannot redirect provider traffic. Start with `.docmend.example.toml`, edit it and commit it before using it as a trusted base.

## Commands

| Command | Purpose |
|---|---|
| `init` | Write a `.docmend.toml` tuned to the repository (file types, monorepo scopes) and a report-only GitHub workflow; never overwrites without `--force` |
| `index --base SHA --head SHA` | Persist code units, document sections, graph links and changed-line evidence |
| `check --base SHA --head SHA` | Diagnose drift and write JSON, Markdown and patch artifacts |
| `apply --report path/report.json` | Recompute static evidence, verify HEAD/file hashes, then apply safe edits locally |
| `apply --report ... --include-drafts` | Explicitly apply reviewed model drafts; retains structural and file-hash checks |
| `publish --base SHA --head SHA --repository owner/repo --pr N` | Recompute analysis, create/reuse a draft repair PR and post/update a summary |

Use `--repo` on every command when analyzing another checkout. `--output` is repository-relative, default `.docmend/report`. Paths escaping the repository and symlink outputs are refused. Exit codes: **0** = no blocking finding, **2** = drift/review/coverage finding, **3** = operational error. `check --fail-on stale` blocks only confirmed staleness; `--fail-on never` writes a report without gating CI. Neither option turns an operational failure into success.

`apply` refuses stale reports, modified documentation and forged “safe” edits that cannot be reproduced from code facts. Repairs now persist a private `.docmend-recovery.json` journal before writing. If interrupted, stop all writers and run `docmend recover --repo REPO --confirm-no-active-writer`. Recovery refuses conflicting user edits and preserves the journal. Writes are atomic per file, with rollback; this is not an atomic multi-file transaction.

## Modules

See [module contracts and data flow](docs/MODULES.md). Parsers, graph mapping, diff classification, diagnosis, repair validation, reporting, provider integration, GitHub publishing and CLI orchestration are separate importable modules.

## Optional model/embedding support

Commit an explicit HTTPS endpoint and provider-supported model IDs in trusted base config. Set the referenced environment key, then opt in:

```sh
docmend check --repo /path/to/repository --base BASE_COMMIT --llm
# Add --semantic only when a real embedding model is configured.
```

The adapter supports chat-completion-compatible JSON endpoints and embedding endpoints. It enforces bounded requests, timeouts, response shapes and rate-limit retries. A model diagnosis is followed by a separate correction request and a second validation pass. Even a passed second model review yields a **draft**, never an automatically approved repair. Live paid-provider compatibility has not been exercised in this build; contract tests use explicit fake transports.

Explicit symbol mapping works offline. Semantic mapping requires real vectors; the tool never substitutes hash vectors and calls them embeddings. The graph is JSON rather than a vector database because this bounded per-commit workload does not need a separate storage service. It is rebuilt from the analyzed commits, avoiding reuse of a stale mapping.

## GitHub integration

[Action metadata](action.yml), [Dockerfile](Dockerfile) and [consumer workflow template](examples/workflows/doc-check.yml) are included. The consumer template uses `nymav/docmend@v0.3.0`; pin an audited full commit SHA for production. The template uses read-only PR analysis and uploads the report.

Publishing is **off by default**. It requires an explicitly supplied write token and an open, same-repository PR whose base/head SHAs still match. It creates a separate draft PR **into the source feature branch**, avoiding inclusion of unrelated feature changes in a docs PR against main. Reruns verify the existing branch tree and parent rather than force-pushing. Summary comments are updated when a bot-owned marker is found. PAT-authored comments are not treated as bot comments; use a GitHub App/Actions token for stable comment upserts.

Forks are read-only. `pull_request_target` is refused. Do not run PR-controlled local action code with secrets. Auto-merge is intentionally unsupported in this release; a high model confidence score is not proof that merging a change is safe. See [operations](docs/OPERATIONS.md).

## Evidence and scope

- `artifacts/demo/fixture-evaluation.json`: 12 constructed development cases. Review is tracked separately from confirmed staleness; these are not a held-out human-reviewed accuracy benchmark.
- `artifacts/docatlas-integration/`: real DocAtlas source snapshot, a controlled numeric-default change, an added declaration fixture, guarded repair and original-base recheck. Existing review findings remain visible.
- [Requirements matrix](docs/REQUIREMENTS.md): all 18 guide steps mapped to implementation, deliberate changes and pending release work.

Supported semantic inputs: Python AST, module-level uppercase config assignments and TOML keys. Python function signatures, class schemas, endpoint decorators and common CLI decorators are inspected statically. Markdown/MDX section boundaries are fence-aware. JavaScript and TypeScript (`.js`, `.mjs`, `.cjs`, `.jsx`, `.ts`, `.mts`, `.cts`, `.tsx`) are parsed with tree-sitter when the optional `docmend[js]` extra is installed (the Docker action includes it): top-level and exported functions, arrow functions, classes with fields and methods, and uppercase constants. Add the extensions to `include` to analyse them; without the extra they are reported as coverage gaps. reStructuredText (`.rst`) sections use underline/overline headings, skip literal blocks and directives, and read inline literals written as double backticks. Complex dynamic configuration, runtime-discovered APIs, arbitrary languages, semantic entailment of all prose and undocumented features are outside automatic-repair guarantees.

Repeated Python definitions and reassigned uppercase names are retained as ambiguous
evidence rather than aborting a repository scan. Members of repeated classes are
also ambiguous. Reports explicitly mark this coverage gap; affected documentation
requires human review and receives no automatic or model-generated repair. Unrelated
symbols remain analyzable. Strict review gates still fail on these coverage gaps;
report-only workflows can finish and upload the evidence. Invalid source syntax
remains an operational error.


### Reason codes

Every finding carries `codes`: exactly one outcome code, plus codes for what changed and hints for the reviewer. They appear in `report.json`, `summary.md`, SARIF `properties.codes` and the dashboard.

| Code | Meaning |
|---|---|
| `fixed-declared-fact` | A declared signature/default/config value was rewritten exactly from the new code |
| `detected-stale` | A declared value is provably out of date, but no edit is generated for this kind of section |
| `edit-rejected` | A computed edit failed the structural safety checks |
| `verified-current` | The declared value in the doc already matches the new code |
| `reverify-failed` | A rewrite was computed but did not re-check, so none is offered |
| `ambiguous-definition` | The code defines this name more than once; the active one is not inferred |
| `model-stale` | The model judged the section out of date |
| `model-accurate` | The model judged the section still correct |
| `model-uncertain` | The model could not decide |
| `low-confidence` | The model's stale verdict was below min_stale_confidence |
| `models-disagree` | Two model answers disagreed |
| `draft-rejected` | A model draft failed mechanical checks or the critic |
| `needs-review` | Linked code changed and no rule can prove the doc right or wrong |
| `contract-changed` | Signature, default, type or config value changed |
| `behaviour-changed` | Only the body changed; the interface is the same |
| `renamed` | The unit was renamed with an identical body |
| `added` | The unit is new |
| `removed` | The unit was deleted |
| `multiple-changes` | More than one linked unit changed; judged together |
| `ambiguous-name` | The short name matches several units |
| `docstring` | The section is a code docstring; only stale parameter defaults in it are ever edited |
| `old-value-in-prose` | The old value still appears in the section outside any declared fact |
| `no-declared-fact` | The section never states the value as Signature/Default, so it cannot be fixed automatically |

## Evidence (current)

Three independent checks, from strongest guarantee to most realistic.

**1. Stress suite: hard guarantees, enforced in CI** (`tests/stress/`, 163 labelled cases). Every literal type, signature shape changes, config/TOML/dataclass/argparse values, pydantic/typer/FastAPI field and parameter defaults, option tables, pasted `--help` output (click, argparse, typer, Rich boxes, wrapped lines), environment variables, YAML/TOML/JSON/env config blocks, Google/NumPy/Sphinx docstring defaults, JavaScript/TypeScript parameter and destructured-option defaults, JSDoc `[name=value]` tags, TypeScript get/set accessor pairs, Python code blocks, reStructuredText, prose defaults, history/example/migration docs, ambiguity and untouched controls. CI fails if DocMend ever:

| Guarantee | Result |
|---|---|
| edits, or calls stale, a doc that is still correct | 0 |
| misses (stays silent on) a doc that is stale | 0 |
| writes a fix that differs from the hand-written correct text | 0 |

Each case also pins its expected outcome (fixed / review / quiet), so any behaviour change has to be made on purpose.

**2. Frozen evaluation splits** (constructed, labelled before scoring):

| Split | Stale confirmed + fixed | Stale left for review | Correct docs left unchanged | Wrong fixes |
|---|---|---|---|---|
| development | 12 / 16 | 4 | 12 / 12 | 0 |
| challenge | 9 / 14 | 5 | 10 / 10 | 0 |
| source-backed | 3 / 6 | 3 | 6 / 6 | 0 |
| facts | 7 / 9 | 2 | 6 / 6 | 0 |

The `facts` split covers option tables, captured `--help` text (click and argparse) and environment-variable defaults. Before these sources were added DocMend fixed 0 / 9 of its stale docs; the 2 left for review are a table that never names its function and a doc stating neither the old nor the new value. Its cases were written alongside the feature, so treat it as a regression check, not an independent test.

**3. Real history** (`scripts/mine_history.py`). 300 first-parent commits each of click, requests, httpx and typer were replayed as pull requests with each repository's own config. A flagged section counts as *confirmed* if a human rewrote it within the next 30 commits; the *baseline* is the same rate for sections DocMend did not flag. These labels are inferred from history (silver), not human-verified.

| Repository | Flags | Confirmed later | Baseline | Lift |
|---|---|---|---|---|
| click | 822 | 25.5% | 17.3% | 1.5× |
| requests | 470 | 11.3% | 8.6% | 1.3× |
| httpx | 875 | 6.1% | 5.0% | 1.2× |
| typer | 538 | 30.9% | 11.0% | 2.8× |
| axios (JS) | 1,442 | 10.1% | 5.3% | 1.9× |
| got (TS) | 2,649 | 9.7% | 4.2% | 2.3× |

The JavaScript/TypeScript rows use `--js`, which mines `.js`/`.ts` source as well, excluding tests, type declarations and bundles. got's volume comes mostly from one large `Options` class whose getters and setters link to most of its option docs. Three cuts were tested and rejected because the flags they removed were confirmed at or above chance:
- ignoring names that appear only inside URLs: the removed flags were confirmed 11% of the time, against a 4.2% baseline;
- skipping body-only changes to weakly named methods: confirmed 83% of the time on typer;
- skipping big commits: still confirmed 9–10% of the time.

The volume on these repositories is signal, not noise to cut blindly.

**Automatic fixes on real history: 0.** Not because the rules refused: in these 1,200 commits, default and config values rarely changed (requests: 6, all private regexes or `setup.py`; httpx: 39, almost all one `verify=True` → `None` change), and no linked doc stated an old value as a checkable fact. Automatic fixes matter where docs state defaults explicitly (API references, internal tools, config-heavy apps); on mature libraries DocMend's value is the review flags.

`behaviour_scope = "subject"` (opt-in) cut flags 27% (3,357 → 2,436) and raised precision from 16.6% to 18.4%, but lost 109 confirmed flags (557 → 448), and the stress suite shows it can miss real drift, so it is not the default.

`skip_ambiguous_behaviour` (default) stops flagging body-only changes linked only through a short name several units share (`invoke`, `__init__`) when the section never names the class. On click, those flags were confirmed less often than chance (13.3% vs 17.4%); skipping them cut click's flags 36% (1,279 → 822) and raised its confirmation rate from 20.8% to 25.5%. The table above is measured with it on, on fresh clones (the window moved, so requests and typer differ slightly from the earlier run).

`docstrings = true` also checks a changed function's own docstring. When only parameter defaults moved, it fixes `Defaults to 30.` (Google), `timeout : int, default 30` (NumPy) and `(default: 30)` (Sphinx) in place, if the old value is written exactly once. Before applying, DocMend checks that the edit changes nothing but the docstring's text. Anything else in a docstring stays a report. In JavaScript/TypeScript the same applies to a function's JSDoc `@param {number} [timeout=30]` tag, and the edit may change nothing outside that `/** */` comment.

What this shows honestly: flags carry signal on every repository, but most review flags on real projects are not followed by a doc edit, so review is a prompt to look, not a verdict. Skipping changelogs (now the default) removed 7% of flags with no loss of confirmed ones.

Reproduce:

```bash
PYTHONPATH=src:tests python -m unittest test_stress
git clone https://github.com/pallets/click /tmp/click
python scripts/mine_history.py /tmp/click --commits 300 --window 30 --output artifacts/history/click
pip install 'docmend[js]' && git clone https://github.com/axios/axios /tmp/axios
python scripts/mine_history.py /tmp/axios --js --commits 300 --window 30 --output artifacts/history/axios
```

## Expanded evaluation (0.1.1)

[Full evaluation report](docs/EVALUATION.md): 73 passing tests, about 90.8% executable-line coverage, 28 development + 24 reserved challenge + 12 source-backed mutation cases. The expanded development set exposed three wrong automatic repairs; these were fixed before challenge scoring. On the challenge split, 8/14 stale sections were automatically confirmed and repaired, six were deferred, and all ten accurate sections were unchanged. Eleven sections in total needed review. These are constructed cases, not a human-reviewed real-world accuracy estimate.

```sh
PYTHONPATH=src python scripts/evaluate.py --split challenge --output artifacts/evaluation/challenge-v0.1.1
PYTHONPATH=src python scripts/coverage_report.py
```

## Validation

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
PYTHONPATH=src python scripts/demo.py --output artifacts/demo
python -m pip wheel --no-deps --no-build-isolation --wheel-dir artifacts/dist .
```

CI includes Python 3.11/3.12/3.13 and a Docker build. Those remote jobs are configured, not asserted to have run locally. The pinned-base Docker image built successfully and the full suite passed inside it with networking disabled; the actual Action entrypoint was also smoke-tested locally. No external GitHub writes, model requests or Marketplace publication were performed.

Source requirement: BASWE, *15 AI Engineering Projects That Actually Land Jobs*, Project 4, pages 11–13. The guide itself is not bundled or relicensed in this code repository.

## 0.2.0 release improvements

Every analysis now writes `report.sarif` alongside existing artifacts. The Action exposes its path as `outputs.sarif`. Confirmed stale sections are errors; unresolved reviews are warnings, and analysis limits remain visible. Uploading to code scanning is optional and requires separate `security-events: write` permission. SARIF does not imply security vulnerability detection.

See [the seven enhancement modules and remaining gates](docs/ENHANCEMENT-MODULES.md). Action inputs reject invalid gate values and multiline output paths before analysis. Live-provider and independently annotated real-world evaluation remain pending.

## 0.3.0 — seven-module implementation

Opt-in JSON configuration analysis, real source regions in SARIF, independent-review dataset preparation/scoring, durable crash recovery, PR lifecycle/race guards, App-owned comment matching, runtime/request budgets and explicit live compatibility probes are implemented. See [module contracts, commands and deferred external evidence](docs/ENHANCEMENT-MODULES.md). Python/TOML remain default inputs; JSON requires trusted include patterns. Unsupported changed source is reported as incomplete coverage.

`index.json.operations` records elapsed analysis time and provider attempts. Live API credentials and human-reviewed cases are not available, so those external validation gates remain unrun.

## License

Copyright (c) 2026 Teyrin. All rights reserved. DocMend is proprietary software; viewing this repository does not grant any right to use, copy or distribute it. See [LICENSE](LICENSE). Versions released before this change remain under the MIT terms they shipped with.
