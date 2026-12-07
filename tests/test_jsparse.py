import unittest

from docmend import jsparse
from docmend.codeparse import parse_code
from docmend.models import DocMendError
from docmend.pipeline import analyze_files
from docmend.repair import patched_files

TS = """// client
export async function fetchUser(id: string, timeout = 30): Promise<User> {
  return get(id, timeout);
}
export const retry = (n, delay = 100) => n * delay;
export class Client extends Base {
  retries: number = 3;
  send(body: string) { return body; }
}
export const MAX_SIZE = 10;
function helper() {}
"""
DOC = "# API\n\nSignature: `fetchUser(id: string, timeout = 30)`.\n\n## Other\nUntouched.\n"


@unittest.skipUnless(jsparse.available(), "docmend[js] extra not installed")
class JsParseTests(unittest.TestCase):
    def test_units_and_facts(self):
        u = parse_code({"src/client.ts": TS})
        self.assertEqual(sorted(u), sorted(f"src/client.ts::{n}" for n in
                         ["fetchUser", "retry", "Client", "Client.send", "MAX_SIZE", "helper"]))
        f = u["src/client.ts::fetchUser"]
        self.assertEqual(f.facts["signature"], "fetchUser(id: string, timeout = 30)")
        self.assertEqual(f.facts["params"], {"id": None, "timeout": "30"})
        self.assertEqual((f.line, f.end_line), (2, 4))
        self.assertEqual(u["src/client.ts::retry"].facts["params"], {"n": None, "delay": "100"})
        self.assertEqual(u["src/client.ts::Client"].facts["fields"]["retries"], {"annotation": "number", "value": "3"})
        self.assertEqual(u["src/client.ts::MAX_SIZE"].facts["value"], "10")

    def test_comments_and_spacing_do_not_change_behaviour(self):
        a = parse_code({"a.js": "function f(x) { return x + 1 }\n"})["a.js::f"]
        b = parse_code({"a.js": "function f(x) {\n  // add one\n  return x+1\n}\n"})["a.js::f"]
        self.assertEqual((a.contract, a.semantic), (b.contract, b.semantic))

    def test_syntax_error_is_reported(self):
        with self.assertRaises(DocMendError):
            parse_code({"a.js": "function f( {"})

    def test_signature_change_gets_safe_repair(self):
        before = {"src/client.ts": TS, "docs/api.md": DOC}
        after = {**before, "src/client.ts": TS.replace("timeout = 30", "timeout = 60")}
        report, _ = analyze_files(before, after)
        self.assertEqual(report.findings[0].status, "stale")
        text = patched_files(after, report.edits)["docs/api.md"]
        self.assertIn("`fetchUser(id: string, timeout = 60)`", text)
        self.assertTrue(text.endswith("## Other\nUntouched.\n"))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(jsparse.available(), "docmend[js] extra not installed")
class JsDefaultTests(unittest.TestCase):
    def test_defaults_and_blind_signature(self):
        u = {x.name: x for x in jsparse.parse_js("a.ts", "export function f(url: string, t: number = 30, { r = 3, v = false, h } = {}) { return 1 }\nconst g = (x, y = -1, z = foo()) => x\n")}
        self.assertEqual(u["f"].facts["defaults"], {"t": "30", "r": "3", "v": "False"})
        self.assertEqual(u["g"].facts["defaults"], {"y": "-1"})
        a = jsparse.parse_js("a.js", "function f(a, b = 1) {}\n")[0].facts["blind"]
        b = jsparse.parse_js("a.js", "function f(a, b = 2) {}\n")[0].facts["blind"]
        c = jsparse.parse_js("a.js", "function f(a, c = 1) {}\n")[0].facts["blind"]
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


class JsDocRepairValidationTests(unittest.TestCase):
    def edit(self, before, after):
        from docmend.models import Edit
        return Edit("a.ts::f#docstring", "a.ts", 0, 3, before, after, "h", "safe", "r")
    def test_comment_only_change_is_allowed(self):
        from docmend.repair import validate_edit
        validate_edit(self.edit("/**\n * @param {number} [t=30]\n */\n", "/**\n * @param {number} [t=60]\n */\n"))
    def test_code_change_is_rejected(self):
        from docmend.models import DocMendError
        from docmend.repair import validate_edit
        for after in ("/**\n * @param {number} [t=60]\n */ x = 1\n", "/**\n */\n/** a */\n", "const t = 60;\n\n\n"):
            with self.assertRaises(DocMendError):
                validate_edit(self.edit("/**\n * @param {number} [t=30]\n */\n", after))


@unittest.skipUnless(jsparse.available(), "docmend[js] extra not installed")
class AccessorTests(unittest.TestCase):
    SRC = "export class O {{\n  get t(): number {{ return 1; }}\n  set t(v: number) {{ {} }}\n}}\n"
    def test_pair_is_one_property(self):
        from docmend.codeparse import parse_code
        u = parse_code({"a.ts": self.SRC.format("")})
        self.assertEqual(u["a.ts::O.t"].kind, "function")
        self.assertTrue(u["a.ts::O.t"].facts["accessor"])
    def test_real_repeat_stays_ambiguous(self):
        from docmend.codeparse import parse_code
        u = parse_code({"a.js": "class O {\n  run() { return 1; }\n  run() { return 2; }\n}\n"}, review_duplicates=True)
        self.assertEqual(u["a.js::O.run"].kind, "ambiguous")
    def test_setter_change_is_not_called_ambiguous(self):
        from docmend.pipeline import analyze_files
        doc = "# O\n\n`O.t` sets the timeout.\n"
        before = {"a.ts": self.SRC.format("this.x = v;"), "docs/o.md": doc}
        after = {"a.ts": self.SRC.format("this.x = v * 2;"), "docs/o.md": doc}
        report, _ = analyze_files(before, after)
        codes = [c for f in report.findings for c in f.codes]
        self.assertIn("behaviour-changed", codes)
        self.assertNotIn("ambiguous-definition", codes)
