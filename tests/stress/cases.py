"""Labelled stress cases. Each case is one code change and one doc.

truth  : "stale" if the doc is now wrong, "ok" if it is still right.
expect : what DocMend should do today: "fixed" (safe edit equal to gold),
         "review" (flagged for a person), or "quiet" (no stale/review finding).
gold   : for "fixed", the exact doc text after the correct repair.

Hard guarantees (never relaxed): an "ok" doc is never edited or called stale;
a "stale" doc is never quiet; every edit equals gold. "expect" is a regression
pin: improving DocMend means updating it here on purpose.
"""
CASES = []


def case(name, truth, expect, before, after, doc, gold=None, *, code_path="m.py", doc_path="docs/x.md", extra=None):
    files_before = {code_path: before, doc_path: doc, **(extra or {})}
    files_after = {**files_before, code_path: after}
    CASES.append(dict(name=name, truth=truth, expect=expect, before=files_before, after=files_after, doc_path=doc_path, gold=gold))


def fn(sig, body="    return None\n"):
    return f"def {sig}:\n{body}"


def H(text, title="X"):
    return f"# {title}\n\n{text}\n"


# A. Declared defaults in a signature: every literal type, fixed in the doc's style.
for name, old, new, doc_old, doc_new in [
    ("int", "30", "60", "30", "60"),
    ("float", "0.5", "0.75", "0.5", "0.75"),
    ("float-short", "0.5", "0.25", ".5", "0.25"),
    ("exp", "1e-6", "1e-9", "1e-6", "1e-9"),
    ("negative", "-1", "0", "-1", "0"),
    ("bool", "True", "False", "True", "False"),
    ("none", "None", "100", "None", "100"),
    ("str-single", "'utf-8'", "'latin-1'", "'utf-8'", "'latin-1'"),
    ("str-double-doc", "'utf-8'", "'latin-1'", '"utf-8"', '"latin-1"'),
    ("tuple", "(1, 2)", "(1, 3)", "(1, 2)", "(1, 3)"),
    ("unicode", "'€'", "'£'", "'€'", "'£'"),
]:
    case(f"sig-default-{name}", "stale", "fixed", fn(f"f(a, b={old})"), fn(f"f(a, b={new})"),
         H(f"Signature: `f(a, b={doc_old})`."), H(f"Signature: `f(a, b={doc_new})`."))
case("sig-default-spaced", "stale", "fixed", fn("f(a, b=1)"), fn("f(a, b=2)"),
     H("Signature: `f(a, b = 1)`."), H("Signature: `f(a, b = 2)`."))
case("call-default", "stale", "fixed", fn("f(a, b=1)"), fn("f(a, b=2)"),
     H("Default: `f(x, b=1)`."), H("Default: `f(x, b=2)`."))
case("two-defaults-one-changed", "stale", "fixed", fn("f(a=1, b=2)"), fn("f(a=1, b=3)"),
     H("Signature: `f(a=1, b=2)`."), H("Signature: `f(a=1, b=3)`."))

# B. Signature shape changes (declared) rewrite the whole signature.
for name, old, new in [("add-param", "f(a)", "f(a, b=1)"), ("drop-param", "f(a, b=1)", "f(a)"),
                       ("rename-param", "f(user)", "f(account)"), ("kwonly", "f(a, b=1)", "f(a, *, b=1)"),
                       ("type-hint", "f(a: str)", "f(a: int)"), ("varargs", "f(a)", "f(a, *rest)")]:
    case(f"sig-{name}", "stale", "fixed", fn(old), fn(new), H(f"Signature: `{old}`."), H(f"Signature: `{new}`."))

# C. Config constants and keys, declared.
for name, old, new, doc_old, doc_new in [
    ("int", "100", "250", "100", "250"),
    ("str", "'us'", "'eu'", "'us'", "'eu'"),
    ("str-double-doc", "'us'", "'eu'", '"us"', '"eu"'),
    ("symbol", "'::'", "'->'", "'::'", "'->'"),
    ("raw-regex", r"r'^\d{4}$'", r"r'^\d{6}$'", r"r'^\d{4}$'", r"r'^\d{6}$'"),
    ("float", "0.15", "0.2", "0.15", "0.2"),
    ("bool", "False", "True", "False", "True"),
]:
    case(f"config-{name}", "stale", "fixed", f"LIMIT = {old}\n", f"LIMIT = {new}\n",
         H(f"Default configuration: `LIMIT = {doc_old}`."), H(f"Default configuration: `LIMIT = {doc_new}`."))
case("config-compact", "stale", "fixed", "LIMIT = 1\n", "LIMIT = 2\n",
     H("Default configuration: `LIMIT=1`."), H("Default configuration: `LIMIT=2`."))
case("toml-key", "stale", "fixed", "[server]\nport = 8080\n", "[server]\nport = 9090\n",
     H("Default configuration: `server.port = 8080`."), H("Default configuration: `server.port = 9090`."), code_path="app.toml")
case("toml-bool", "stale", "fixed", "[features]\nbeta = false\n", "[features]\nbeta = true\n",
     H("Default configuration: `features.beta = false`."), H("Default configuration: `features.beta = true`."), code_path="app.toml")
case("dataclass-field", "stale", "fixed",
     "from dataclasses import dataclass\n\n@dataclass\nclass Policy:\n    attempts: int = 3\n",
     "from dataclasses import dataclass\n\n@dataclass\nclass Policy:\n    attempts: int = 5\n",
     H("The Policy class.\n\nDefault: `attempts=3`."), H("The Policy class.\n\nDefault: `attempts=5`."))
case("argparse-flag", "stale", "fixed",
     'import argparse\np = argparse.ArgumentParser()\np.add_argument("--port", type=int, default=8000)\n',
     'import argparse\np = argparse.ArgumentParser()\np.add_argument("--port", type=int, default=9000)\n',
     H("Default: `--port 8000`."), H("Default: `--port 9000`."), code_path="cli.py")

# D. Python code blocks.
case("block-labelled", "stale", "fixed", fn("compress(d, level=6)"), fn("compress(d, level=9)"),
     H("Defaults:\n\n```python\ncompress(d, level=6)\n```"), H("Defaults:\n\n```python\ncompress(d, level=9)\n```"))
case("block-config", "stale", "fixed", "MAX = 1\nMIN = 0\n", "MAX = 2\nMIN = 0\n",
     H("Default configuration:\n\n```python\nMAX = 1\nMIN = 0\n```"), H("Default configuration:\n\n```python\nMAX = 2\nMIN = 0\n```"))
case("block-unlabelled", "stale", "review", fn("compress(d, level=6)"), fn("compress(d, level=9)"),
     H("```python\ncompress(d, level=6)\n```"))
case("block-example-override", "ok", "review", fn("compress(d, level=6)"), fn("compress(d, level=9)"),
     H("Example:\n\n```python\ncompress(d, level=6)\n```"))
case("block-bash", "ok", "review", fn("compress(d, level=6)"), fn("compress(d, level=9)"),
     H("Defaults:\n\n```bash\ncompress --level 9\n```"))

# E. reStructuredText.
case("rst-signature", "stale", "fixed", fn("f(a, b=1)"), fn("f(a, b=2)"),
     "API\n===\n\nSignature: ``f(a, b=1)``.\n", "API\n===\n\nSignature: ``f(a, b=2)``.\n", doc_path="docs/x.rst")
case("rst-literal-block-untouched", "stale", "fixed", fn("f(a, b=1)"), fn("f(a, b=2)"),
     "API\n===\n\nSignature: ``f(a, b=1)``.\n\nExample::\n\n    f(a, b=1)\n",
     "API\n===\n\nSignature: ``f(a, b=2)``.\n\nExample::\n\n    f(a, b=1)\n", doc_path="docs/x.rst")

# F. Must stay review: true drift DocMend cannot prove a fix for.
for name, before, after, doc in [
    ("prose-number", fn("poll(job, interval=10)"), fn("poll(job, interval=2)"), "`poll` checks every 10 seconds."),
    ("prose-word", fn("poll(job, interval=10)"), fn("poll(job, interval=2)"), "`poll` checks every ten seconds."),
    ("behaviour", fn("send(m)", "    for _ in range(3):\n        pass\n"), fn("send(m)", "    for _ in range(5):\n        pass\n"), "`send` retries three times."),
    ("return-type", fn("total(c) -> int"), fn("total(c) -> float"), "`total` returns an `int`."),
    ("made-async", fn("load(k)"), "async " + fn("load(k)"), "`load` is a blocking call."),
    ("removed", fn("legacy_export(r)") + "\n" + fn("keep()"), fn("keep()"), "Use `legacy_export(rows)` for CSV."),
    ("renamed-prose", fn("ship_order(o)", "    return o\n"), fn("dispatch_order(o)", "    return o\n"), "Call `ship_order` to ship."),
    ("base-class", "class Cart(list):\n    pass\n", "class Cart(dict):\n    pass\n", "`Cart` is a list."),
    ("route", "@app.get('/orders')\ndef list_orders():\n    return []\n", "@app.get('/v2/orders')\ndef list_orders():\n    return []\n", "Use `GET /orders`."),
    ("cli-name", "@cli.command('sync-stock')\ndef sync_stock():\n    pass\n", "@cli.command('stock-sync')\ndef sync_stock():\n    pass\n", "Run `shop sync-stock`."),
    ("toml-prose", "[server]\nport = 8080\n", "[server]\nport = 9090\n", "The server listens on `server.port`, 8080 by default."),
]:
    case(f"review-{name}", "stale", "review", before, after, H(doc), code_path="app.toml" if name.startswith("toml") else "m.py")

# G. Doc is still right but linked code changed: review is allowed, editing is not.
for name, before, after, doc in [
    ("history", fn("backoff(n, base=2)"), fn("backoff(n, base=3)"), "History: the previous default was `backoff(n, base=2)`."),
    ("example", fn("resize(img, width=800)"), fn("resize(img, width=1024)"), "Example: call `resize(img, width=800)` to override the width."),
    ("refactor", fn("double(x)", "    return x + x\n"), fn("double(x)", "    return 2 * x\n"), "`double(x)` returns twice its input."),
    ("migration-heading", fn("f(a, b=1)"), fn("f(a, b=2)"), "Signature: `f(a, b=1)`."),
]:
    case(f"ok-{name}", "ok", "review", before, after, H(doc, "Migration notes" if name == "migration-heading" else "X"))

# H. Quiet: the doc is already right or the change cannot affect it.
case("quiet-already-updated", "ok", "quiet", fn("f(a, b=1)"), fn("f(a, b=2)"), H("Signature: `f(a, b=2)`."))
case("quiet-comment-only", "ok", "quiet", fn("f(a)", "    # one\n    return a\n"), fn("f(a)", "    # two\n    return a\n"), H("`f(a)` returns `a`."))
case("quiet-docstring-only", "ok", "quiet", fn("f(a)", '    """Old."""\n    return a\n'), fn("f(a)", '    """New."""\n    return a\n'), H("`f(a)` returns `a`."))
case("quiet-whitespace", "ok", "quiet", fn("f(a)", "    return a\n"), fn("f(a)", "    return  a\n"), H("`f(a)` returns `a`."))
case("quiet-unrelated-code", "ok", "quiet", fn("g(a, b=1)") + "\n" + fn("f(a)"), fn("g(a, b=2)") + "\n" + fn("f(a)"), H("Signature: `f(a)`."))
case("quiet-common-word", "ok", "quiet", fn("run(a=1)"), fn("run(a=2)"), H("Run the tests before you ship."))
for i, word in enumerate(["format_price", "slugify", "is_vip", "parse_date", "hash_password", "chunk", "clamp",
                          "pluralize", "mask_card", "weight_kg", "checksum", "rate_limit", "barcode", "audit_line",
                          "greet_user", "tax_for", "round_cents", "to_cents", "from_cents", "sku_ok"]):
    case(f"quiet-control-{word}", "ok", "quiet", fn(f"{word}(v, k=1)") + "\n" + fn("other(x=1)"),
         fn(f"{word}(v, k=1)") + "\n" + fn("other(x=2)"), H(f"Signature: `{word}(v, k=1)`."))

# I. Safety: never guess across ambiguity or several changes at once.
case("ambiguous-duplicate", "stale", "review", fn("f(a, b=1)") + "\n" + fn("f(a, b=1)"), fn("f(a, b=2)") + "\n" + fn("f(a, b=1)"),
     H("Signature: `f(a, b=1)`."))
case("two-units-one-section", "stale", "review", fn("f(a, b=1)") + "\n" + fn("g(c=1)"), fn("f(a, b=2)") + "\n" + fn("g(c=2)"),
     H("Signature: `f(a, b=1)` and `g(c=1)`."))
case("bool-not-number", "ok", "review", "FLAG = True\n", "FLAG = False\n", H("Default configuration: `FLAG = 1` means on."))
case("pipes-and-html-in-doc", "stale", "fixed", fn("f(a, b='x|y')"), fn("f(a, b='x|z')"),
     H("Signature: `f(a, b='x|y')` <b>bold</b>.", "Weird | heading <i>"), H("Signature: `f(a, b='x|z')` <b>bold</b>.", "Weird | heading <i>"))

# J. Real-world phrasing: "`name` defaults to `value`" (mined from click/typer/httpx/requests docs).
FETCH = "fetch(url, timeout={})"
case("phrase-defaults-to", "stale", "fixed", fn(FETCH.format(30)), fn(FETCH.format(60)),
     H("`fetch` sends a request. `timeout` defaults to `30`.", "fetch"), H("`fetch` sends a request. `timeout` defaults to `60`.", "fetch"))
case("phrase-default-is", "stale", "fixed", fn(FETCH.format(30)), fn(FETCH.format(60)),
     H("For `fetch`, the default value is: `timeout` default is `30` seconds."), H("For `fetch`, the default value is: `timeout` default is `60` seconds."))
case("phrase-paren-default", "stale", "fixed", fn(FETCH.format(30)), fn(FETCH.format(60)),
     H("- `timeout` (default: `30`) for `fetch` calls."), H("- `timeout` (default: `60`) for `fetch` calls."))
case("phrase-quoted-value", "stale", "fixed", fn("read(path, encoding='utf-8')"), fn("read(path, encoding='latin-1')"),
     H("`read` opens a file; `encoding` defaults to `\"utf-8\"`."), H("`read` opens a file; `encoding` defaults to `\"latin-1\"`."))
case("phrase-unquoted-value", "stale", "fixed", fn("read(path, encoding='utf-8')"), fn("read(path, encoding='latin-1')"),
     H("`read` opens a file; `encoding` defaults to `utf-8`."), H("`read` opens a file; `encoding` defaults to `latin-1`."))
case("phrase-config", "stale", "fixed", "MAX_ITEMS = 100\n", "MAX_ITEMS = 250\n",
     H("`MAX_ITEMS` defaults to `100`."), H("`MAX_ITEMS` defaults to `250`."))
case("phrase-flag", "stale", "fixed", fn("fetch(url, retries=3)"), fn("fetch(url, retries=5)"),
     H("`fetch`: `--retries` defaults to `3`."), H("`fetch`: `--retries` defaults to `5`."))
# ...and the cases it must leave alone.
case("phrase-other-function", "ok", "review", fn(FETCH.format(30)) + "\n" + fn("poll(job, timeout=30)"), fn(FETCH.format(60)) + "\n" + fn("poll(job, timeout=30)"),
     H("Use `fetch` for pages.\n\nFor `poll`, `timeout` defaults to `30`.", "Client"))
case("phrase-was", "ok", "review", fn(FETCH.format(30)), fn(FETCH.format(60)),
     H("`fetch` changed: `timeout` previously defaulted to `30`.", "fetch"))
case("phrase-history-line", "ok", "review", fn(FETCH.format(30)), fn(FETCH.format(60)),
     H("In the old release, for `fetch`, `timeout` defaults to `30`.", "fetch"))
case("phrase-value-differs", "stale", "review", fn(FETCH.format(30)), fn(FETCH.format(60)),
     H("`fetch`: `timeout` defaults to `45`.", "fetch"))
case("phrase-no-backticks", "stale", "review", fn(FETCH.format(30)), fn(FETCH.format(60)),
     H("For fetch, timeout defaults to 30.", "fetch"))
case("phrase-cli-help-output", "stale", "review", fn("hello(name='World')"), fn("hello(name='Earth')"),
     H("`hello` prints:\n\n```\n--name TEXT  [default: World]\n```", "hello"))

# K. Option tables, captured --help text and environment variables.
TABLE = "| Parameter | Default |\n|---|---|\n| `timeout` | `{}` |\n| `retries` | `3` |"
case("table-param", "stale", "fixed", fn("fetch(url, timeout=30, retries=3)"), fn("fetch(url, timeout=60, retries=3)"),
     H(TABLE.format(30), "fetch"), H(TABLE.format(60), "fetch"))
case("table-param-string", "stale", "fixed", fn("read(path, encoding='utf-8')"), fn("read(path, encoding='latin-1')"),
     H("Options for `read`:\n\n| Option | Default |\n|---|---|\n| `encoding` | `utf-8` |", "Reading"), H("Options for `read`:\n\n| Option | Default |\n|---|---|\n| `encoding` | `latin-1` |", "Reading"))
case("table-current", "ok", "quiet", fn("fetch(url, timeout=30, retries=3)"), fn("fetch(url, timeout=60, retries=3)"),
     H(TABLE.format(60), "fetch"))
case("table-unrelated-param", "ok", "review", fn("fetch(url, timeout=30, retries=3)"), fn("fetch(url, timeout=60, retries=3)"),
     H("| Parameter | Default |\n|---|---|\n| `retries` | `3` |", "fetch"))
case("table-example-column", "ok", "review", fn("fetch(url, timeout=30)"), fn("fetch(url, timeout=60)"),
     H("| Parameter | Example |\n|---|---|\n| `timeout` | `30` |", "fetch"))
case("table-no-owner", "stale", "review", fn("fetch(url, timeout=30)"), fn("fetch(url, timeout=60)"),
     H("Calls `fetch`.\n\nTune these for slow networks.\n\nLower values fail faster.\n\n" + "| Parameter | Default |\n|---|---|\n| `timeout` | `30` |", "Tuning"))
case("table-old-row", "ok", "review", fn("fetch(url, timeout=30)"), fn("fetch(url, timeout=60)"),
     H("| Parameter | Default |\n|---|---|\n| `timeout` (previous) | `30` |", "fetch"))
case("table-config", "stale", "fixed", "MAX_ITEMS = 100\n", "MAX_ITEMS = 250\n",
     H("| Setting | Default |\n|---|---|\n| `MAX_ITEMS` | `100` |"), H("| Setting | Default |\n|---|---|\n| `MAX_ITEMS` | `250` |"))
CLICK = 'import click\n\n@click.command()\n@click.option("--port", default={})\ndef serve(port):\n    pass\n'
HELP = "```text\nOptions:\n  -p, --port INTEGER  Port.  [default: {}]\n```"
case("help-click", "stale", "fixed", CLICK.format(8000), CLICK.format(9000), H(HELP.format(8000), "serve"), H(HELP.format(9000), "serve"), code_path="cli.py")
case("help-click-current", "ok", "quiet", CLICK.format(8000), CLICK.format(9000), H(HELP.format(9000), "serve"), code_path="cli.py")
case("help-click-example", "ok", "review", CLICK.format(8000), CLICK.format(9000),
     H("```text\n$ serve --port 8000   # example\n```", "serve"), code_path="cli.py")
AP = 'import argparse\np = argparse.ArgumentParser()\np.add_argument("--workers", default={})\n'
case("help-argparse", "stale", "fixed", AP.format(4), AP.format(8),
     H("```\n  --workers N  workers (default: 4)\n```", "CLI"), H("```\n  --workers N  workers (default: 8)\n```", "CLI"), code_path="tool.py")
ENV = 'import os\nT = os.environ.get("APP_TIMEOUT", "{}")\n'
case("env-table", "stale", "fixed", ENV.format(30), ENV.format(60),
     H("| Variable | Default |\n|---|---|\n| `APP_TIMEOUT` | `30` |"), H("| Variable | Default |\n|---|---|\n| `APP_TIMEOUT` | `60` |"), code_path="cfg.py")
case("env-phrase", "stale", "fixed", ENV.format(30), ENV.format(60),
     H("`APP_TIMEOUT` defaults to `30`."), H("`APP_TIMEOUT` defaults to `60`."), code_path="cfg.py")
case("env-other-value", "stale", "review", ENV.format(30), ENV.format(60),
     H("| Variable | Default |\n|---|---|\n| `APP_TIMEOUT` | `45` |"), code_path="cfg.py")
case("env-current", "ok", "quiet", ENV.format(30), ENV.format(60),
     H("| Variable | Default |\n|---|---|\n| `APP_TIMEOUT` | `60` |"), code_path="cfg.py")

# L. Defaults declared through Field()/field()/typer.Option()/Query() wrappers.
PYD = "from pydantic import BaseModel, Field\n\nclass Settings(BaseModel):\n    pool_size: int = {}\n"
case("field-pydantic-kw", "stale", "fixed", PYD.format("Field(default=10, ge=1)"), PYD.format("Field(default=20, ge=1)"),
     H("`Settings`: `pool_size` defaults to `10`.", "Settings"), H("`Settings`: `pool_size` defaults to `20`.", "Settings"))
case("field-pydantic-positional-table", "stale", "fixed", PYD.format("Field(10)"), PYD.format("Field(20)"),
     H("| Field | Default |\n|---|---|\n| `pool_size` | `10` |", "Settings"), H("| Field | Default |\n|---|---|\n| `pool_size` | `20` |", "Settings"))
case("field-constraint-only", "ok", "review", PYD.format("Field(default=10, ge=1)"), PYD.format("Field(default=10, ge=5)"),
     H("`Settings`: `pool_size` defaults to `10`.", "Settings"))
case("field-dataclass", "stale", "fixed", "from dataclasses import dataclass, field\n\n@dataclass\nclass Job:\n    retries: int = field(default=3)\n",
     "from dataclasses import dataclass, field\n\n@dataclass\nclass Job:\n    retries: int = field(default=5)\n",
     H("`Job`: `retries` defaults to `3`.", "Job"), H("`Job`: `retries` defaults to `5`.", "Job"))
TY = "import typer\n\ndef hello(name: str = typer.Option({}, help='Who')):\n    print(name)\n"
case("param-typer-option", "stale", "fixed", TY.format("'World'"), TY.format("'Earth'"),
     H("`hello`: `name` defaults to `\"World\"`.", "hello"), H("`hello`: `name` defaults to `\"Earth\"`.", "hello"))
FA = "from fastapi import Query\n\ndef search(limit: int = Query({}, le=100)):\n    return limit\n"
case("param-fastapi-query-table", "stale", "fixed", FA.format(10), FA.format(25),
     H("| Parameter | Default |\n|---|---|\n| `limit` | `10` |", "search"), H("| Parameter | Default |\n|---|---|\n| `limit` | `25` |", "search"))
case("param-fastapi-required", "ok", "review", FA.format(10), FA.format("..."),
     H("`search`: `limit` is optional.", "search"))
# M. Config examples introduced as defaults: YAML, TOML, JSON and env blocks.
SET = "from dataclasses import dataclass\n\n@dataclass\nclass Settings:\n    timeout: int = {}\n    debug: bool = {}\n"
def cfgdoc(lang, body, intro="Default configuration:"):
    return H(f"`Settings` fields.\n\n{intro}\n\n```{lang}\n{body}\n```", "Settings")
case("block-yaml", "stale", "fixed", SET.format(30, "False"), SET.format(60, "False"),
     cfgdoc("yaml", "settings:\n  timeout: 30\n  debug: false"), cfgdoc("yaml", "settings:\n  timeout: 60\n  debug: false"))
case("block-yaml-bool", "stale", "fixed", SET.format(30, "False"), SET.format(30, "True"),
     cfgdoc("yaml", "timeout: 30\ndebug: false"), cfgdoc("yaml", "timeout: 30\ndebug: true"))
case("block-toml", "stale", "fixed", SET.format(30, "False"), SET.format(60, "False"),
     cfgdoc("toml", "[settings]\ntimeout = 30"), cfgdoc("toml", "[settings]\ntimeout = 60"))
case("block-json", "stale", "fixed", SET.format(30, "False"), SET.format(60, "False"),
     cfgdoc("json", '{\n  "timeout": 30,\n  "debug": false\n}'), cfgdoc("json", '{\n  "timeout": 60,\n  "debug": false\n}'))
case("block-env", "stale", "fixed", 'import os\nT = os.environ.get("APP_TIMEOUT", "30")\n', 'import os\nT = os.environ.get("APP_TIMEOUT", "60")\n',
     H("Defaults:\n\n```bash\nexport APP_TIMEOUT=30\n```"), H("Defaults:\n\n```bash\nexport APP_TIMEOUT=60\n```"), code_path="cfg.py")
case("block-current", "ok", "quiet", SET.format(30, "False"), SET.format(60, "False"),
     cfgdoc("yaml", "timeout: 60"))
case("block-not-declared", "ok", "review", SET.format(30, "False"), SET.format(60, "False"),
     cfgdoc("yaml", "timeout: 30", "For a slow network, use:"))
case("block-example-intro", "ok", "review", SET.format(30, "False"), SET.format(60, "False"),
     cfgdoc("yaml", "timeout: 30", "Example default configuration:"))
case("block-old-comment", "ok", "review", SET.format(30, "False"), SET.format(60, "False"),
     cfgdoc("yaml", "timeout: 30  # old default"))
case("block-no-owner", "stale", "review", SET.format(30, "False"), SET.format(60, "False"),
     H("Default configuration:\n\n```yaml\ntimeout: 30\n```\n\nSee `timeout`.", "Tuning"))
case("block-other-key", "ok", "quiet", SET.format(30, "False"), SET.format(60, "False"),
     cfgdoc("yaml", "retries: 30\ntimeout_ms: 30"))
# N. Pasted --help output for typer commands, Rich boxes and wrapped lines.
TY = 'import typer\n\napp = typer.Typer()\n\n@app.command()\ndef serve(port: int = typer.Option({}), max_retries: int = typer.Option(3)):\n    pass\n'
def tyhelp(body, intro="Run `serve --help`:"):
    return H(f"{intro}\n\n```console\n{body}\n```", "serve")
case("help-typer-param", "stale", "fixed", TY.format(8000), TY.format(9000),
     tyhelp("  --port INTEGER  [default: 8000]"), tyhelp("  --port INTEGER  [default: 9000]"), code_path="cli.py")
case("help-typer-dashed", "stale", "fixed", TY.replace("Option(3)", "Option({})").format(8000, 3), TY.replace("Option(3)", "Option({})").format(8000, 5),
     tyhelp("  --max-retries INTEGER  [default: 3]"), tyhelp("  --max-retries INTEGER  [default: 5]"), code_path="cli.py")
case("help-typer-rich-box", "stale", "fixed", TY.format(8000), TY.format(9000),
     tyhelp("╭─ Options ───────────────────────────╮\n│ --port        INTEGER  [default: 8000] │\n╰─────────────────────────────────────╯"),
     tyhelp("╭─ Options ───────────────────────────╮\n│ --port        INTEGER  [default: 9000] │\n╰─────────────────────────────────────╯"), code_path="cli.py")
case("help-wrapped", "stale", "fixed", CLICK.format(8000), CLICK.format(9000),
     H("```text\nOptions:\n  -p, --port INTEGER  Port the server listens on when\n                      started.  [default: 8000]\n```", "serve"),
     H("```text\nOptions:\n  -p, --port INTEGER  Port the server listens on when\n                      started.  [default: 9000]\n```", "serve"), code_path="cli.py")
case("help-typer-current", "ok", "quiet", TY.format(8000), TY.format(9000),
     tyhelp("  --port INTEGER  [default: 9000]"), code_path="cli.py")
case("help-old-output", "ok", "review", TY.format(8000), TY.format(9000),
     tyhelp("  --port INTEGER  [default: 8000]", "Before 2.0 the help read:"), code_path="cli.py")
case("help-other-flag", "ok", "quiet", TY.format(8000), TY.format(9000),
     tyhelp("  --portal INTEGER  [default: 8000]"), code_path="cli.py")
case("help-flag-only", "stale", "fixed", TY.format(8000), TY.format(9000),
     H("```console\n  --port INTEGER  [default: 8000]\n```", "Usage"), H("```console\n  --port INTEGER  [default: 9000]\n```", "Usage"), code_path="cli.py")
# O. Stale defaults in a function's own docstring (docstrings = true). Gold is the code file.
def dcase(name, truth, expect, before, after, gold=None):
    CASES.append(dict(name=name, truth=truth, expect=expect, before={"m.py": before}, after={"m.py": after},
                      doc_path="m.py", gold=gold, docstrings=True))
def dfn(default, doc, body="    return url\n", extra=""):
    return f'def fetch(url, timeout={default}{extra}):\n    """Fetch a URL.\n\n{doc}\n    """\n{body}'
GOOG = "    Args:\n        url: The address.\n        timeout (int): Seconds to wait. Defaults to {}."
dcase("doc-google", "stale", "fixed", dfn(30, GOOG.format(30)), dfn(60, GOOG.format(30)), dfn(60, GOOG.format(60)))
NUMPY = "    Parameters\n    ----------\n    url : str\n        The address.\n    timeout : int, default {}\n        Seconds to wait."
dcase("doc-numpy", "stale", "fixed", dfn(30, NUMPY.format(30)), dfn(60, NUMPY.format(30)), dfn(60, NUMPY.format(60)))
SPHINX = "    :param url: The address.\n    :param int timeout: Seconds to wait (default: {})."
dcase("doc-sphinx", "stale", "fixed", dfn(30, SPHINX.format(30)), dfn(60, SPHINX.format(30)), dfn(60, SPHINX.format(60)))
WRAP = "    Args:\n        timeout: Seconds to wait before the request\n            gives up. Defaults to ``{}``."
dcase("doc-wrapped-backticks", "stale", "fixed", dfn(30, WRAP.format(30)), dfn(60, WRAP.format(30)), dfn(60, WRAP.format(60)))
STR = "    Args:\n        mode: How to fetch. Defaults to '{}'."
dcase("doc-string-default", "stale", "fixed", dfn(30, STR.format("fast"), extra=", mode='fast'"), dfn(30, STR.format("fast"), extra=", mode='safe'"),
      dfn(30, STR.format("safe"), extra=", mode='safe'"))
dcase("doc-current", "ok", "quiet", dfn(30, GOOG.format(60)), dfn(60, GOOG.format(60)))
dcase("doc-previously", "ok", "review", dfn(30, "    Args:\n        timeout: Previously defaulted to 30; now 60."), dfn(60, "    Args:\n        timeout: Previously defaulted to 30; now 60."))
dcase("doc-old-value-elsewhere", "stale", "review", dfn(30, GOOG.format(30) + "\n\n    Use 30 for slow links."), dfn(60, GOOG.format(30) + "\n\n    Use 30 for slow links."))
dcase("doc-shape-change", "stale", "review", dfn(30, GOOG.format(30)), dfn(60, GOOG.format(30), extra=", retries=3"))
dcase("doc-no-default-written", "ok", "review", dfn(30, "    Args:\n        timeout (int): Seconds to wait."), dfn(60, "    Args:\n        timeout (int): Seconds to wait."))
dcase("doc-body-also-changed", "stale", "review", dfn(30, GOOG.format(30)), dfn(60, GOOG.format(30), body="    return url.strip()\n"))
# P. JavaScript/TypeScript defaults: plain, destructured and arrow functions; JSDoc tags.
def jcase(name, truth, expect, before, after, doc, gold=None, path="src/client.ts", docstrings=False):
    case(name, truth, expect, before, after, doc, gold, code_path=path)
    CASES[-1]["js"] = True
    CASES[-1]["docstrings"] = docstrings
JSF = "export function request(url: string, timeout: number = {}) {{\n  return url;\n}}\n"
JTABLE = "| Option | Default |\n|---|---|\n| `timeout` | `{}` |"
jcase("js-table", "stale", "fixed", JSF.format(30), JSF.format(60), H(JTABLE.format(30), "request"), H(JTABLE.format(60), "request"))
jcase("js-prose", "stale", "fixed", JSF.format(30), JSF.format(60), H("`request`: `timeout` defaults to `30`."), H("`request`: `timeout` defaults to `60`."))
JDES = "export function connect({{ host = 'localhost', retries = {} }} = {{}}) {{\n  return host;\n}}\n"
jcase("js-destructured", "stale", "fixed", JDES.format(3), JDES.format(5), H("| Option | Default |\n|---|---|\n| `retries` | `3` |", "connect"),
      H("| Option | Default |\n|---|---|\n| `retries` | `5` |", "connect"))
JARROW = "export const postEvent = (body, keepAlive = {}) => body;\n"
jcase("js-arrow-bool", "stale", "fixed", JARROW.format("false"), JARROW.format("true"), H("| Option | Default |\n|---|---|\n| `keepAlive` | `false` |", "postEvent"),
      H("| Option | Default |\n|---|---|\n| `keepAlive` | `true` |", "postEvent"), path="src/send.js")
jcase("js-current", "ok", "quiet", JSF.format(30), JSF.format(60), H(JTABLE.format(60), "request"))
jcase("js-other-param", "ok", "review", JSF.format(30), JSF.format(60), H("| Option | Default |\n|---|---|\n| `retries` | `30` |", "request"))
jcase("js-old-row", "ok", "review", JSF.format(30), JSF.format(60), H("| Option | Default |\n|---|---|\n| `timeout` (previous) | `30` |", "request"))
def jsdoc(default, tag_default, extra=""):
    return f"/**\n * Send a request.\n * @param {{string}} url - The address.\n * @param {{number}} [timeout={tag_default}] - Seconds to wait.{extra}\n */\n" + JSF.format(default)
def jdcase(name, truth, expect, before, after, gold=None):
    CASES.append(dict(name=name, truth=truth, expect=expect, before={"src/client.ts": before}, after={"src/client.ts": after},
                      doc_path="src/client.ts", gold=gold, docstrings=True, js=True))
jdcase("jsdoc-fixed", "stale", "fixed", jsdoc(30, 30), jsdoc(60, 30), jsdoc(60, 60))
jdcase("jsdoc-current", "ok", "quiet", jsdoc(30, 60), jsdoc(60, 60))
jdcase("jsdoc-old-note", "ok", "review", jsdoc(30, 30, " Previously 30."), jsdoc(60, 30, " Previously 30."))
jdcase("jsdoc-shape-change", "stale", "review", jsdoc(30, 30), jsdoc(30, 30).replace("timeout: number = 30)", "timeout: number = 60, retries = 2)"))
# Q. TypeScript get/set accessor pairs are one property, not a repeated definition.
ACC = "export class Options {{\n  private _t = 30;\n  get timeout(): number {{ return this._t; }}\n  set timeout(value: number) {{ {} }}\n}}\n"
jcase("accessor-setter-body", "stale", "review", ACC.format("this._t = value;"), ACC.format("this._t = Math.max(value, 1);"),
      H("`Options.timeout` accepts any number of seconds.", "Options"))
jcase("accessor-unrelated-doc", "ok", "quiet", ACC.format("this._t = value;"), ACC.format("this._t = Math.max(value, 1);"),
      H("Set `retries` to retry failed requests.", "Retries"))
