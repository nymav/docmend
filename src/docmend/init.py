"""`docmend init`: write a starting config and CI workflow tuned to the repository."""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

from . import __version__
from .models import DocMendError
from .repair import atomic_write, safe_path

CONFIG_PATH = ".docmend.toml"
WORKFLOW_PATH = ".github/workflows/docmend.yml"
SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "vendor", "dist", "build", "site-packages", "__pycache__", ".tox", ".mypy_cache", ".docmend"}
JS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")
PACKAGE_MARKERS = ("pyproject.toml", "setup.py", "package.json")
MAX_SCAN = 20000
# JS/TS here is site theme code, not product source.
ASSET_DIRS = {"docs", "doc", "site", "static", "assets", "public", "_static", "theme", "themes", "overrides"}
MIN_JS_FILES = 5


def scan(root: Path) -> dict:
    """What the repository contains: file suffixes and package folders."""
    suffixes: set[str] = set()
    js_files = 0
    packages: list[str] = []
    seen = 0
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        rel = PurePosixPath(Path(current).relative_to(root).as_posix())
        in_assets = any(part.lower() in ASSET_DIRS for part in rel.parts)
        for name in files:
            suffix = Path(name).suffix.lower()
            if suffix in JS:
                if not in_assets and not name.endswith((".min.js", ".config.js", ".config.ts")):
                    js_files += 1
            else:
                suffixes.add(suffix)
            seen += 1
        if str(rel) != "." and any(m in files for m in PACKAGE_MARKERS) and len(rel.parts) <= 2:
            packages.append(str(rel))
        if seen >= MAX_SCAN:
            break
    # Folders that are packages of their own, not nested in another one.
    top = [p for p in packages if not any(p != q and p.startswith(q + "/") for q in packages)]
    if js_files >= MIN_JS_FILES:
        suffixes |= {".js", ".jsx", ".ts", ".tsx"}
    return {"suffixes": suffixes, "packages": sorted(top)}


def render_config(found: dict) -> str:
    s = found["suffixes"]
    include = ["*.py", "*.md"]
    include += [p for p, ok in (("*.mdx", ".mdx" in s), ("*.rst", ".rst" in s), ("*.toml", True)) if ok]
    js = sorted({"*" + x for x in JS if x in s})
    include += js
    scopes = found["packages"] if len(found["packages"]) >= 2 else []
    lines = [
        "# DocMend configuration, written by `docmend init`. Commit it to your",
        "# default branch: config is always read from the base commit of a check.",
        "",
        "include = [" + ", ".join(f'"{p}"' for p in include) + "]",
        'exclude = ["tests/*", "*/tests/*", "*/test_*", ".venv/*", "node_modules/*", "vendor/*", "dist/*", "build/*"]',
        "",
        "# Docs inside one of these folders link only to code in the same folder.",
        "scopes = [" + ", ".join(f'"{p}"' for p in scopes) + "]",
        "",
        "# Never check changelogs and release notes: they record history.",
        "skip_history_docs = true",
        "# Skip body-only changes linked only through a short name several units share.",
        "skip_ambiguous_behaviour = true",
        "# Also check docstrings when a signature changes; stale parameter defaults in them are fixed.",
        "docstrings = false",
        "",
        "# Offline by default. To let a model review flagged sections, set an exact",
        "# HTTPS endpoint and model, and put the key in the DOCMEND_API_KEY secret.",
        '# endpoint = "https://your-provider.example/v1"',
        '# model = "your-configured-model"',
        'api_key_env = "DOCMEND_API_KEY"',
        "",
        "max_sections = 100",
        "analysis_timeout_seconds = 120",
    ]
    if js:
        lines += ["", "# JavaScript/TypeScript parsing needs the optional extra: pip install 'docmend[js]'."]
    return "\n".join(lines) + "\n"


def render_workflow(fail_on: str) -> str:
    paths = "['**.py', '**.md', '**.mdx', '**.rst', '**.toml', '**.js', '**.ts', '**.tsx']"
    return f"""name: DocMend documentation check
on:
  pull_request:
    paths: {paths}
concurrency:
  group: docmend-${{{{ github.event.pull_request.number || github.ref }}}}
  cancel-in-progress: true
permissions:
  contents: read
jobs:
  docmend:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{{{ github.event.pull_request.head.sha }}}}
          fetch-depth: 0
          persist-credentials: false
      - name: Check documentation
        # For production, pin this to an audited full commit SHA.
        uses: nymav/docmend@v{__version__}
        with:
          base: ${{{{ github.event.pull_request.base.sha }}}}
          head: ${{{{ github.event.pull_request.head.sha }}}}
          output: docmend-report
          fail-on: {fail_on}
          llm: 'false'
          semantic: 'false'
          publish: 'false'
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: docmend-report
          path: docmend-report/
          if-no-files-found: warn
          retention-days: 7
"""


def init(root: Path, *, force: bool = False, workflow: bool = True, fail_on: str = "never") -> dict:
    root = root.resolve()
    if not root.is_dir():
        raise DocMendError("Repository folder does not exist")
    if fail_on not in ("review", "stale", "never"):
        raise DocMendError("fail-on must be review, stale or never")
    found = scan(root)
    planned = [(CONFIG_PATH, render_config(found))]
    if workflow:
        planned.append((WORKFLOW_PATH, render_workflow(fail_on)))
    written, kept = [], []
    for relative, text in planned:
        target = safe_path(root, relative)
        if target.exists() and not force:
            kept.append(relative)
            continue
        atomic_write(target, text)
        written.append(relative)
    scopes = found["packages"] if len(found["packages"]) >= 2 else []
    return {
        "written": written,
        "kept_existing": kept,
        "scopes": scopes,
        "javascript": any(x in found["suffixes"] for x in JS),
        "next": [
            "Review the files, then commit them to your default branch.",
            "Open a pull request: DocMend reports on it (report-only until you change fail-on).",
            "Locally: docmend check --base main",
        ],
    }
