import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from docmend.cli import main
from docmend.config import Config
from docmend.init import init


def tree(root, files):
    for rel, text in files.items():
        p = Path(root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


class InitTests(unittest.TestCase):
    def test_writes_valid_config_and_workflow(self):
        with tempfile.TemporaryDirectory() as d:
            tree(d, {"pkg/a.py": "x = 1\n", "README.md": "# A\n", "docs/b.rst": "B\n=\n"})
            out = init(Path(d))
            self.assertEqual(out["written"], [".docmend.toml", ".github/workflows/docmend.yml"])
            cfg = Config.from_text(Path(d, ".docmend.toml").read_text())
            self.assertIn("*.rst", cfg.include)
            self.assertFalse(any(p.endswith(".ts") for p in cfg.include))
            wf = Path(d, ".github/workflows/docmend.yml").read_text()
            self.assertIn("fail-on: never", wf)
            self.assertIn("${{ github.event.pull_request.base.sha }}", wf)

    def test_detects_javascript_and_monorepo_scopes(self):
        with tempfile.TemporaryDirectory() as d:
            tree(d, {"packages/api/pyproject.toml": "", "packages/api/a.py": "", "packages/web/package.json": "{}",
                     "packages/web/node_modules/dep/package.json": "{}",
                     **{f"packages/web/src/m{i}.ts": "" for i in range(5)}})
            out = init(Path(d))
            cfg = Config.from_text(Path(d, ".docmend.toml").read_text())
            self.assertEqual(cfg.scopes, ("packages/api", "packages/web"))
            self.assertIn("*.ts", cfg.include)
            self.assertTrue(out["javascript"])

    def test_docs_theme_javascript_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            tree(d, {"a.py": "", **{f"docs/js/t{i}.js": "" for i in range(9)}, "webpack.config.js": ""})
            out = init(Path(d))
            self.assertFalse(out["javascript"])

    def test_single_package_has_no_scopes(self):
        with tempfile.TemporaryDirectory() as d:
            tree(d, {"pyproject.toml": "", "src/a.py": ""})
            init(Path(d))
            self.assertEqual(Config.from_text(Path(d, ".docmend.toml").read_text()).scopes, ())

    def test_keeps_existing_files_unless_forced(self):
        with tempfile.TemporaryDirectory() as d:
            tree(d, {".docmend.toml": "max_sections = 5\n"})
            out = init(Path(d), workflow=False)
            self.assertEqual((out["written"], out["kept_existing"]), ([], [".docmend.toml"]))
            self.assertEqual(Path(d, ".docmend.toml").read_text(), "max_sections = 5\n")
            out = init(Path(d), workflow=False, force=True)
            self.assertEqual(out["written"], [".docmend.toml"])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            buf = StringIO()
            with redirect_stdout(buf):
                code = main(["init", "--repo", d, "--fail-on", "stale"])
            self.assertEqual(code, 0)
            self.assertIn(".docmend.toml", json.loads(buf.getvalue())["written"])
            self.assertIn("fail-on: stale", Path(d, ".github/workflows/docmend.yml").read_text())

    def test_missing_folder_is_an_error(self):
        self.assertEqual(main(["init", "--repo", "/nonexistent/docmend-init"]), 3)


if __name__ == "__main__":
    unittest.main()
