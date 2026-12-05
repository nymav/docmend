"""Conservative, explainable drift checks; model judgments never auto-approve edits."""
from __future__ import annotations

import ast
import re
from typing import Any

from .models import Change, DocMendError, Edit, Finding, Section
from .provider import ModelProvider


def _inline_rst(text: str):
    # reST inline literals are ``double backticks``; literal blocks are skipped.
    from .docparse import literal_lines
    hidden = literal_lines(text)
    offset = 0
    for i, line in enumerate(text.splitlines(keepends=True)):
        if i not in hidden and not re.match(r"^\s*\.\.\s", line):
            for m in re.finditer(r"``([^`\r\n]+)``", line):
                yield offset + m.start(1), offset + m.end(1), m[1]
        offset += len(line)


def _inline(text: str, rst: bool = False):
    # Ignore fenced code blocks and code spans containing newlines.
    if rst:
        yield from _inline_rst(text)
        return
    fence = None
    offset = 0
    hidden = [(m.start(), m.end()) for m in re.finditer(r"<!--.*?(?:-->|$)", text, re.S)]
    for line in text.splitlines(keepends=True):
        f = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if f:
            if fence is None:
                fence = f[1]
            elif f[1][0] == fence[0] and len(f[1]) >= len(fence) and not line[f.end():].strip():
                # Same closing rule as docparse.headings: no trailing text.
                fence = None
        elif fence is None:
            for m in re.finditer(r"(?<!`)`([^`\r\n]+)`(?!`)", line):
                start, end = offset + m.start(1), offset + m.end(1)
                if not any(left < end and start < right for left, right in hidden):
                    yield start, end, m[1]
        offset += len(line)


def _declared_fact(text: str, offset: int, heading: str = "") -> bool:
    # An explicit argument in an example may intentionally override the default.
    # Automatic repair needs a declaration label, not just a matching old number.
    line = text[text.rfind("\n", 0, offset) + 1:offset].rstrip("`").strip()
    if re.search(r"\b(?:old|previous|former|formerly|historical|deprecated|obsolete|legacy|example|override)\b", line, re.I):
        return False
    if re.search(r"\b(?:history|changelog|archive|deprecated|migration)\b", heading, re.I):
        return False
    return bool(re.search(r"(?:signature|default(?: value)?|default configuration)\s*(?:is\s*)?:?\s*$", line, re.I))


_NOT_LITERAL = object()


def _literal_value(text: str):
    try:
        return ast.literal_eval(text.strip())
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return _NOT_LITERAL


def _same_value(doc: str, code: str) -> bool:
    """True when two literals mean the same value: 1e-6 == 1e-06, 'a' == "a"."""
    a, b = _literal_value(doc), _literal_value(code)
    if a is _NOT_LITERAL or b is _NOT_LITERAL:
        return doc.strip() == code.strip()
    if isinstance(a, bool) or isinstance(b, bool) or a is None or b is None:
        return type(a) is type(b) and a == b  # True must not equal 1
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def _in_doc_style(code: str, doc: str) -> str:
    """Write the new code literal the way the doc wrote the old one."""
    old, new = _literal_value(doc), _literal_value(code)
    written = doc.strip()
    if isinstance(new, str) and isinstance(old, str):
        raw = written[:1] in "rR" and written[1:2] in "'\""
        quote = written[1:2] if raw else written[:1]
        if quote in "'\"" and quote and quote not in new and "\n" not in new and "\r" not in new:
            if raw and not new.endswith("\\"):
                return written[0] + quote + new + quote
            if not raw and "\\" not in new:
                return quote + new + quote
    if isinstance(new, float) and isinstance(old, float) and "e" in doc.lower() and "e" in code.lower():
        return re.sub(r"e([+-]?)0+(\d)", r"e\1\2", code)  # 1e-09 -> 1e-9 like the doc
    return code


def _normal_signature(snippet: str) -> str | None:
    """Canonical `name(args)` for a documented signature, ignoring spacing/quotes."""
    m = re.fullmatch(r"\s*(\w+)\s*(\(.*\))\s*", snippet, re.S)
    if not m:
        return None
    try:
        fn = ast.parse(f"def {m[1]}{m[2]}: pass").body[0]
    except (SyntaxError, ValueError, RecursionError):
        return None
    return fn.name + "(" + ast.unparse(fn.args) + ")"


def _restyle_defaults(snippet: str, before: dict, after: dict) -> str | None:
    """Swap old default values written in a call/signature, keeping the doc's spelling."""
    try:
        call = ast.parse(snippet, mode="eval").body
    except SyntaxError:
        try:
            fn = ast.parse(f"def {snippet}: pass").body[0]
        except SyntaxError:
            return None
        args = fn.args.posonlyargs + fn.args.args
        pairs = list(zip([a.arg for a in args[len(args) - len(fn.args.defaults):]], fn.args.defaults))
        pairs += [(a.arg, d) for a, d in zip(fn.args.kwonlyargs, fn.args.kw_defaults) if d is not None]
        shift = len("def ")
    else:
        if not isinstance(call, ast.Call):
            return None
        pairs = [(k.arg, k.value) for k in call.keywords if k.arg]
        shift = 0
    if set(before) != set(after):
        return None  # A renamed/removed parameter is not a literal-default edit.
    spans = []
    for name, node in pairs:
        previous, current = before.get(name), after.get(name)
        if previous is None or current is None or _same_value(previous, current):
            continue
        a, b = node.col_offset - shift, node.end_col_offset - shift
        written = snippet[a:b]
        if _same_value(written, previous):
            spans.append((a, b, _in_doc_style(current, written)))
    result = snippet
    for a, b, text in sorted(spans, reverse=True):
        result = result[:a] + text + result[b:]
    return result if spans else None


_HISTORY = r"\b(?:old|previous|former|formerly|historical|deprecated|obsolete|legacy|example|examples|override|e\.g\.)\b"


def _fenced_facts(text: str, heading: str = ""):
    """Single-line statements inside a Python code block that the doc declares as defaults.

    The block must be ```python/```py and introduced by a line ending in
    "Signature:", "Default(s):" or "Default configuration:". Lines with a
    comment are skipped: comments usually say "override" or "example".
    """
    if re.search(r"\b(?:history|changelog|archive|deprecated|migration)\b", heading, re.I):
        return
    lines = text.splitlines(keepends=True)
    offset, fence, declared, prose = 0, None, False, ""
    for line in lines:
        f = re.match(r"^ {0,3}(`{3,}|~{3,})\s*([\w+-]*)", line)
        if fence is None and f:
            fence = f[1]
            declared = f[2].lower() in ("python", "py", "python3") and not re.search(_HISTORY, prose, re.I) \
                and bool(re.search(r"(?:signature|defaults?(?: values?)?|default configuration)\s*(?:are|is)?\s*:\s*$", prose, re.I))
        elif fence is not None and f and f[1][0] == fence[0] and len(f[1]) >= len(fence) and not line[f.end():].strip():
            fence, declared = None, False
        elif fence is not None:
            body = line.rstrip("\r\n")
            if declared and body.strip() and "#" not in body:
                lead = len(body) - len(body.lstrip())
                yield offset + lead, offset + len(body), body.strip()
        elif line.strip():
            prose = line.strip()
        offset += len(line)


def _facts(text: str, heading: str, rst: bool = False):
    """Every declared fact: labelled inline code plus labelled Python block lines."""
    found = [(a, b, v) for a, b, v in _inline(text, rst) if _declared_fact(text, a, heading)]
    if not rst:
        found += list(_fenced_facts(text, heading))
    return sorted(found)


_PHRASE = re.compile(
    r"`(?P<subject>[^`\n]{1,80})`(?P<gap>[^`\n.;]{0,40}?)\b(?:defaults?\s+to|default(?:\s+value)?\s+is|default(?:\s+value)?:|\(default:?)\s*`(?P<value>[^`\n]{1,120})`",
    re.I)


def _phrased_values(section: Section, change: Change):
    """`name` defaults to `value` sentences about this change, as (start, end, old, new).

    Provable only when the subject in code formatting is exactly one changed
    parameter of this function (or this config name), the sentence carries no
    history/example wording, and the stated value equals the old value.
    """
    old, new = change.before, change.after
    if change.kind != "contract" or not old or not new or old.kind != new.kind:
        return []
    if re.search(r"\b(?:history|changelog|archive|deprecated|migration)\b", section.heading, re.I):
        return []
    if old.kind == "function":
        b, a = _fn_defaults(old), _fn_defaults(new)
        if set(b) != set(a):
            return []
        subjects = {k: (b[k], a[k]) for k in b if b[k] is not None and a[k] is not None and not _same_value(b[k], a[k])}
    elif old.kind == "config":
        pv, cv = old.facts.get("value"), new.facts.get("value")
        if pv is None or cv is None or _same_value(str(pv), str(cv)):
            return []
        short = old.name.rsplit(".", 1)[-1]
        subjects = {old.name: (str(pv), str(cv))}
        if old.facts.get("owner") and re.search(r"(?<!\w)" + re.escape(old.facts["owner"]) + r"(?!\w)", section.text):
            subjects[short] = (str(pv), str(cv))
    else:
        return []
    found = []
    for m in _PHRASE.finditer(section.text):
        line = section.text[section.text.rfind("\n", 0, m.start()) + 1:section.text.find("\n", m.end()) if "\n" in section.text[m.end():] else len(section.text)]
        if re.search(_HISTORY, line, re.I) or re.search(r"\b(?:was|used to|previously|formerly|before)\b", m["gap"] + line, re.I):
            continue
        subject = m["subject"].strip().lstrip("-")
        if subject not in subjects:
            continue
        # The sentence must be about this unit: its line or the heading names it,
        # or the subject is the unit itself (a config name).
        owner_name = (old.facts.get("owner") or old.name).rsplit(".", 1)[-1]
        named = re.compile(r"(?<!\w)" + re.escape(owner_name) + r"(?!\w)")
        if subject != old.name and not (named.search(line) or named.search(section.heading)):
            continue
        previous, current = subjects[subject]
        written = m["value"]
        if _same_value(written, previous):
            found.append((m.start("value"), m.end("value"), previous, _in_doc_style(current, written)))
        elif (_unquote(previous) or None) == written:
            found.append((m.start("value"), m.end("value"), previous, _unquote(current) or current))
    return found


_NAME_HEADER = re.compile(r"^(?:option|options|parameter|parameters|param|name|setting|settings|variable|env(?:ironment)?(?: variable)?|field|flag|flags|argument|arg|key)$", re.I)
_DEFAULT_HEADER = re.compile(r"^default(?: value)?$", re.I)
# A help line starts with a --flag, after an optional -x, short flag and an
# optional Rich box border (│).
_HELP_FLAG = re.compile(r"^[ \t│┃|]*(?:-\w,?\s*)?(--[\w-]+)\b")
_HELP_DEFAULT = re.compile(r"[\[(]default:?\s*(?P<value>[^\])\n]{1,120}?)\s*[\])]", re.I)


def _cells(line: str):
    """Markdown table cells as (start, end, text) relative to the line."""
    body = line.rstrip("\r\n")
    if body.count("|") < 2:
        return None
    s = body.strip()
    lead = len(body) - len(body.lstrip())
    inner_start = lead + (1 if s.startswith("|") else 0)
    inner_end = lead + len(s) - (1 if s.endswith("|") else 0)
    cells, pos = [], inner_start
    for part in body[inner_start:inner_end].split("|"):
        a = pos + len(part) - len(part.lstrip())
        cells.append((a, a + len(part.strip()), part.strip()))
        pos += len(part) + 1
    return cells


_CONFIG_LANGS = {"yaml", "yml", "toml", "ini", "cfg", "json", "jsonc", "env", "dotenv", "sh", "bash", "shell", "zsh"}
_DATA_WORDS = {"true": "True", "false": "False", "null": "None", "~": "None", "none": "None"}


def _config_line(line: str, lang: str, path: list):
    """(key, start, end, written) for each key/value on one config-block line.

    Yields the dotted path (from YAML indentation or TOML/INI [tables]) and
    the bare key, so `timeout` and `tool.app.timeout` can both match. Lines
    with a comment that marks history or an example are skipped.
    """
    body = line.rstrip("\r\n")
    comment = re.search(r"\s#.*$", body) if lang not in ("json", "jsonc") else re.search(r"\s//.*$", body)
    if comment and re.search(_HISTORY, comment[0], re.I):
        return
    end_of_value = comment.start() if comment else len(body)
    if lang in ("yaml", "yml"):
        m = re.match(r"^(\s*)(?:-\s+)?([\w.-]+):(?:\s+(.*?))?\s*$", body[:end_of_value])
        if not m:
            return
        indent = len(m[1])
        while path and path[-1][0] >= indent:
            path.pop()
        if not m[3]:
            path.append((indent, m[2]))
            return
        if m[3][:1] in "|>&*{[":
            return
        keys = [p[1] for p in path] + [m[2]]
        a, b = m.start(3), m.end(3)
    elif lang in ("toml", "ini", "cfg"):
        table = re.match(r"^\s*\[+\s*([\w.\- ]+?)\s*\]+\s*$", body[:end_of_value])
        if table:
            path[:] = [(0, p.strip()) for p in table[1].split(".")]
            return
        m = re.match(r"^\s*([\w.-]+)\s*[=:]\s*(.*?)\s*$", body[:end_of_value])
        if not m or not m[2] or m[2][:1] in "[{":
            return
        keys = [p[1] for p in path] + m[1].split(".")
        a, b = m.start(2), m.end(2)
    elif lang in ("json", "jsonc"):
        m = re.match(r'^\s*"([\w.-]+)"\s*:\s*(.*?)\s*,?\s*$', body[:end_of_value])
        if not m or not m[2] or m[2][:1] in "[{":
            return
        keys = [m[1]]
        a, b = m.start(2), m.start(2) + len(m[2].rstrip(",").rstrip())
    else:
        m = re.match(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)=(\S.*?)\s*$", body[:end_of_value])
        if not m:
            return
        keys = [m[1]]
        a, b = m.start(2), m.end(2)
    written = body[a:b]
    yield ".".join(keys), a, b, written
    if len(keys) > 1:
        yield keys[-1], a, b, written


def _data_value(written: str, code: str) -> str | None:
    """A YAML/JSON/TOML word (true, null) read as the Python literal it means."""
    return _DATA_WORDS.get(written.strip().lower()) if written.strip() in ("true", "false", "null", "~", "True", "False", "None") and code in ("True", "False", "None") else None


def _table_and_help_rows(section: Section):
    """(subject, value_start, value_end, written, context_line) from option tables and help text.

    Tables need a name-like header (Option, Parameter, Name, Variable, Flag,
    Field, Key...) and a "Default" header. Help text is a line in a code block
    that starts with a --flag and ends in [default: x] or (default: x).
    History sections and rows that say "was"/"old"/"example" are skipped.
    """
    text = section.text
    if re.search(r"\b(?:history|changelog|archive|deprecated|migration)\b", section.heading, re.I):
        return
    lines = text.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    fence, i, prose, lang, declared, path, past = None, 0, "", "", False, [], False
    while i < len(lines):
        line = lines[i]
        f = re.match(r"^ {0,3}(`{3,}|~{3,})\s*([\w+-]*)", line)
        if f:
            if fence is None:
                fence, lang, path = f[1], f[2].lower(), []
                past = bool(re.search(_HISTORY, prose, re.I) or re.search(r"\b(?:before|previously|used to|older)\b", prose, re.I))
                declared = lang in _CONFIG_LANGS and not re.search(_HISTORY, prose, re.I) \
                    and bool(re.search(r"\bdefaults?\b[^:]*:\s*$|\bdefault (?:configuration|config|settings|values?)\b.*:\s*$", prose, re.I))
            elif f[1][0] == fence[0] and len(f[1]) >= len(fence) and not line[f.end():].strip():
                fence = None
            i += 1
            continue
        if fence is not None:
            m = _HELP_FLAG.match(line)
            d = _HELP_DEFAULT.search(line)
            at = i
            if m and not d:
                # Wrapped help: the [default: x] sits on an indented continuation line.
                k = i + 1
                while k < len(lines) and k <= i + 3 and lines[k].strip() and not _HELP_FLAG.match(lines[k]) \
                        and not re.match(r"^ {0,3}(`{3,}|~{3,})", lines[k]) and len(lines[k]) - len(lines[k].lstrip(" │┃|")) > m.start(1):
                    d = _HELP_DEFAULT.search(lines[k])
                    if d:
                        at = k
                        break
                    k += 1
            if m and d and not past and not re.search(_HISTORY, line + lines[at], re.I):
                yield m[1], starts[at] + d.start("value"), starts[at] + d.end("value"), d["value"], line
            elif declared:
                for key, a, b, written in _config_line(line, lang, path):
                    yield key, starts[i] + a, starts[i] + b, written, prose
            i += 1
            continue
        if line.strip():
            prose = line.strip()
        head = _cells(line)
        sep = _cells(lines[i + 1]) if i + 1 < len(lines) else None
        if head and sep and all(re.fullmatch(r":?-{3,}:?", c[2]) for c in sep):
            names = [k for k, c in enumerate(head) if _NAME_HEADER.match(c[2].strip("*_ "))]
            defaults = [k for k, c in enumerate(head) if _DEFAULT_HEADER.match(c[2].strip("*_ "))]
            j = i + 2
            while j < len(lines) and _cells(lines[j]):
                row = _cells(lines[j])
                if names and defaults and len(row) == len(head) and not re.search(_HISTORY, lines[j], re.I):
                    subject_cell, value_cell = row[names[0]], row[defaults[0]]
                    a, b, written = value_cell
                    q = re.fullmatch(r"`([^`]+)`", written)
                    if q:
                        a, b, written = a + 1, b - 1, q[1]
                    if written and written not in ("-", "—", "–", "None given", "required"):
                        for alias in re.split(r"\s*,\s*|\s*/\s*", subject_cell[2].replace("`", "")):
                            if alias:
                                yield alias.split("=")[0].split()[0], starts[j] + a, starts[j] + b, written, "".join(lines[max(0, i - 3):i + 1])
                j += 1
            i = j
            continue
        i += 1


def _tabular_values(section: Section, change: Change):
    """Option-table rows and --help defaults about this change, as (start, end, old, new).

    Same proof rule as prose defaults: the subject is exactly one changed
    parameter (whose function the heading or the lines above the table name),
    or this config name / CLI flag / environment variable, and the written
    value equals the old value by meaning.
    """
    old, new = change.before, change.after
    if change.kind != "contract" or not old or not new or old.kind != new.kind:
        return []
    if old.kind == "function":
        b, a = _fn_defaults(old), _fn_defaults(new)
        if set(b) != set(a):
            return []
        subjects = {k: (b[k], a[k]) for k in b if b[k] is not None and a[k] is not None and not _same_value(b[k], a[k])}
        owner = old.name.rsplit(".", 1)[-1]
    elif old.kind == "config":
        pv, cv = old.facts.get("value"), new.facts.get("value")
        if pv is None or cv is None or _same_value(str(pv), str(cv)):
            return []
        subjects = {old.name: (str(pv), str(cv))}
        owner = old.facts.get("owner")
        if owner and re.search(r"(?<!\w)" + re.escape(owner) + r"(?!\w)", section.text):
            subjects[old.name.rsplit(".", 1)[-1]] = (str(pv), str(cv))
        owner = None
    else:
        return []
    found = []
    for subject, start, end, written, context in _table_and_help_rows(section):
        if subject not in subjects:
            continue
        if owner:
            named = re.compile(r"(?<!\w)" + re.escape(owner) + r"(?!\w)")
            if not (named.search(section.heading) or named.search(context)):
                continue
        previous, current = subjects[subject]
        if any(start < b and a < end for a, b, _, _ in found):
            continue  # The dotted path and the bare key name the same value.
        if _same_value(written, previous):
            found.append((start, end, previous, _in_doc_style(current, written)))
        elif (_unquote(previous) or None) == written:
            found.append((start, end, previous, _unquote(current) or current))
        elif _data_value(written, previous) == previous and current in ("True", "False", "None"):
            # Keep the data format's own spelling: true/false/null.
            word = {"True": "true", "False": "false", "None": "null" if written.strip().lower() == "null" else "~" if written.strip() == "~" else "null"}[current]
            found.append((start, end, previous, word.capitalize() if written[:1].isupper() else word))
    return found


def _fn_defaults(unit) -> dict:
    """Parameter defaults: Python params, or a JS/TS function's literal defaults
    (destructured options included). JS functions whose other parameters
    changed are told apart by the defaults-blanked signature."""
    if unit.facts.get("language"):
        return unit.facts.get("defaults", {})
    return unit.facts.get("params", {})


def _unquote(value: str) -> str | None:
    try:
        parsed = ast.literal_eval(value)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None
    return parsed if isinstance(parsed, str) and re.fullmatch(r"[\w.:/-]+", parsed) else None


def _config_match(unit, value: str, snippet: str, text: str):
    """Match a documented `NAME=value`; returns (name, separator, unquoted) or None.

    CLI flags also match `--flag value`. A dataclass field also matches by its
    short name when the section names its class. A quoted string default also
    matches without quotes (`--mode=fast` for default 'fast').
    """
    names = [unit.name]
    owner = unit.facts.get("owner")
    if owner and re.search(r"(?<!\w)" + re.escape(owner) + r"(?!\w)", text):
        names.append(unit.name.rsplit(".", 1)[-1])
    forms = [(value, False)]
    bare = _unquote(value)
    if bare is not None:
        forms.append((bare, True))
    for name in names:
        separators = r"(\s*=\s*|\s+)" if name.startswith("-") else r"(\s*=\s*)"
        m = re.fullmatch(re.escape(name) + separators + r"(.+?)\s*", snippet, re.S)
        if not m:
            continue
        written = m[2]
        for form, unquoted in forms:
            if (written == form) if unquoted else _same_value(written, form):
                return name, m[1], unquoted, written
    return None


def _static_rewrite(section: Section, change: Change) -> tuple[str, str] | None:
    old, new = change.before, change.after
    if change.kind not in ("contract", "renamed") or old is None or new is None or old.kind != new.kind:
        return None
    replacements = []
    reasons = []
    for start, end, snippet in _facts(section.text, section.heading, section.path.endswith('.rst')):
        result = snippet
        if old.kind == "function":
            # Only rewrite exact documented signatures, or literal old defaults in
            # a call to this specific function. Narrative paraphrases stay review-only.
            is_signature = snippet == old.facts["signature"] or _normal_signature(snippet) == _normal_signature(old.facts["signature"])
            if change.kind == "renamed" and not is_signature:
                continue  # Renames only rewrite an exact documented signature.
            styled = None
            if change.kind != "renamed" and not old.facts.get("language") and "\n" not in snippet \
                    and re.match(r"^" + re.escape(old.name.rsplit(".", 1)[-1]) + r"\(", snippet):
                styled = _restyle_defaults(snippet, old.facts["params"], new.facts["params"])
            if is_signature:
                # Prefer the doc's own spelling when only default values moved;
                # otherwise (params added/removed/renamed) write the new signature.
                same_shape = styled is not None and _normal_signature(styled) == _normal_signature(new.facts["signature"])
                result = styled if same_shape else new.facts["signature"]
            elif styled is not None:
                result = styled
            if result != snippet:
                reasons.append("Documented call/default differs from the new AST contract")
        elif old.kind == "config":
            previous, current = old.facts.get("value"), new.facts.get("value")
            if previous is not None and current is not None:
                match = _config_match(old, previous, snippet, section.text)
                replacement = None
                if match:
                    replacement = _unquote(current) if match[2] else _in_doc_style(current, match[3])
                if match and replacement is not None and not _same_value(previous, current):
                    name, separator = match[0], match[1]
                    result = name + separator + replacement
                    reasons.append("Explicit documented config literal differs from the new value")
        if result != snippet:
            replacements.append((start, end, result))
    for start, end, _, text in _phrased_values(section, change):
        if not any(a < end and start < b for a, b, _ in replacements):
            replacements.append((start, end, text))
            reasons.append("Documented default stated in prose differs from the new value")
    for start, end, _, text in _tabular_values(section, change):
        if not any(a < end and start < b for a, b, _ in replacements):
            replacements.append((start, end, text))
            reasons.append("Documented default in an option table or help text differs from the new value")
    replacements.sort()
    if not replacements:
        return None
    updated = section.text
    for start, end, replacement in reversed(replacements):
        updated = updated[:start] + replacement + updated[end:]
    return updated, "; ".join(sorted(set(reasons)))


def _verify_rewrite(section: Section, updated: str, change: Change) -> bool:
    """Re-read the repaired text and confirm it now states the new contract."""
    from dataclasses import replace
    after = replace(section, text=updated)
    if _static_rewrite(after, change) is not None:
        return False  # Old facts remain after one pass; refuse a partial repair.
    old, new = change.before, change.after
    from dataclasses import replace as _replace
    before_phrases = _phrased_values(section, change) + _tabular_values(section, change)
    if before_phrases:
        # No phrased, tabled or help-text old value may remain after the rewrite.
        changed = _replace(section, text=updated)
        if _phrased_values(changed, change) or _tabular_values(changed, change):
            return False
    snippets = [v for _, _, v in _facts(updated, section.heading, section.path.endswith('.rst'))]
    if before_phrases:
        # No old declared fact or phrased default remains (checked above), and
        # each rewritten value was computed from the new contract.
        return True
    if old.kind == "function":
        for snippet in snippets:
            if snippet == new.facts["signature"] or _normal_signature(snippet) == _normal_signature(new.facts["signature"]):
                return True
            if re.match(r"^" + re.escape(new.name.rsplit(".", 1)[-1]) + r"\(", snippet):
                try:
                    call = ast.parse(snippet, mode="eval").body
                except SyntaxError:
                    return False
                values = {k.arg: ast.unparse(k.value) for k in getattr(call, "keywords", []) if k.arg}
                changed = {k for k, v in new.facts["params"].items() if v is not None and old.facts["params"].get(k) is not None and not _same_value(old.facts["params"][k], v) and k in values}
                if changed and all(_same_value(values[k], new.facts["params"][k]) for k in changed):
                    return True
        return False
    if old.kind == "config":
        return any(_config_match(new, str(new.facts.get("value")), v, updated) for v in snippets)
    return False

def _draft_problem(section: Section, changes: list[Change], after: str) -> str | None:
    """Deterministic checks a model draft must pass before any critic sees it."""
    import builtins
    import keyword
    before_snippets = [v for _, _, v in _inline(section.text, section.path.endswith('.rst'))]
    after_snippets = [v for _, _, v in _inline(after, section.path.endswith('.rst'))]
    names = {c.unit.name.rsplit(".", 1)[-1] for c in changes}
    # Inline code unrelated to the changed units must survive unchanged.
    for snippet in before_snippets:
        if not any(re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", snippet) for n in names) and snippet not in after_snippets:
            return f"draft altered unrelated inline code `{snippet}`"
    # New inline code may only use identifiers present in the section or the changed code.
    known = section.text + "\n" + "\n".join(u.source for c in changes for u in (c.before, c.after) if u)
    allowed = set(keyword.kwlist) | set(dir(builtins))
    for snippet in after_snippets:
        if snippet in before_snippets:
            continue
        for token in re.findall(r"[A-Za-z_]\w*", snippet):
            if token not in allowed and not re.search(r"(?<!\w)" + re.escape(token) + r"(?!\w)", known):
                return f"draft introduced unsupported identifier `{token}`"
    return None


def context(section: Section, changes: list[Change]) -> dict[str, Any]:
    return {"documentation": section.text, "changes": [{"kind": c.kind, "unit": c.unit.id, "before": c.before.source if c.before else None, "after": c.after.source if c.after else None} for c in changes]}


def _valid_diagnosis(answer: dict) -> bool:
    return set(answer) == {"status", "reason", "confidence"} and answer["status"] in ("stale", "accurate", "uncertain") and isinstance(answer["reason"], str) and len(answer["reason"]) <= 4000 and type(answer["confidence"]) in (int, float) and 0 <= answer["confidence"] <= 1


def _old_values(change: Change) -> list[str]:
    old, new = change.before, change.after
    if not old or not new or old.kind != new.kind:
        return []
    if old.kind == "config":
        return [str(old.facts.get("value"))] if old.facts.get("value") != new.facts.get("value") else []
    if old.kind == "function":
        b, a = old.facts.get("params", {}), new.facts.get("params", {})
        return [v for k, v in b.items() if v is not None and k in a and a[k] is not None and not _same_value(v, a[k])]
    return []


def reason_codes(section: Section, changes: list[Change], outcome: str, *, ambiguous: bool = False) -> list[str]:
    codes = [outcome]
    kinds = {"contract": "contract-changed", "behaviour": "behaviour-changed", "renamed": "renamed", "added": "added", "removed": "removed"}
    codes += sorted({kinds[c.kind] for c in changes if c.kind in kinds})
    if len(changes) > 1:
        codes.append("multiple-changes")
    if ambiguous:
        codes.append("ambiguous-name")
    if section.id.endswith("#docstring"):
        codes.append("docstring")
    if outcome not in ("fixed-declared-fact", "verified-current"):
        facts = _facts(section.text, section.heading, section.path.endswith(".rst"))
        covered = [(a, b) for a, b, _ in facts]
        for c in changes:
            for value in _old_values(c):
                bare = _unquote(value) or value
                for m in re.finditer(r"(?<![\w.])" + re.escape(bare) + r"(?![\w])", section.text):
                    if not any(a <= m.start() < b for a, b in covered):
                        codes.append("old-value-in-prose")
                        break
        if not facts:
            codes.append("no-declared-fact")
    return list(dict.fromkeys(codes))


def diagnose(section: Section, changes: list[Change], *, ambiguous: bool = False, provider: ModelProvider | None = None, min_confidence: float = 0.0, require_agreement: bool = False) -> tuple[Finding, Edit | None]:
    finding, edit = _diagnose(section, changes, ambiguous=ambiguous, provider=provider, min_confidence=min_confidence, require_agreement=require_agreement)
    finding.codes = reason_codes(section, changes, _outcome(finding, edit), ambiguous=ambiguous)
    finding.card = evidence_card(section, changes, edit)
    return finding, edit


def _unit_side(unit) -> dict | None:
    if unit is None:
        return None
    shown = unit.facts.get("signature") if unit.kind == "function" else unit.facts.get("value") if unit.kind == "config" else None
    return {"path": unit.path, "lines": [unit.line, unit.end_line], "kind": unit.kind,
            "states": f"{unit.name} = {shown}" if unit.kind == "config" and shown is not None else shown or unit.name}


def evidence_card(section: Section, changes: list[Change], edit: Edit | None) -> dict:
    """Everything needed to verify the finding by hand, with line numbers."""
    def doc_line(offset: int) -> int:
        return section.start + section.text.count("\n", 0, offset) + 1
    facts = [{"line": doc_line(a), "text": v} for a, b, v in _facts(section.text, section.heading, section.path.endswith(".rst"))]
    card = {
        "doc": {"path": section.path, "lines": [section.start + 1, section.end]},
        "declared_facts": facts[:20],
        "changes": [{"unit": c.unit.id, "change": c.kind, "before": _unit_side(c.before), "after": _unit_side(c.after)} for c in changes],
    }
    if edit is not None:
        before = [l for l in edit.before.splitlines() if l not in edit.after.splitlines()]
        after = [l for l in edit.after.splitlines() if l not in edit.before.splitlines()]
        card["edit"] = {"mode": edit.mode, "removed": before[:10], "added": after[:10]}
    return card


def _outcome(finding: Finding, edit: Edit | None) -> str:
    r = finding.reason
    if finding.evidence == "static":
        if finding.status == "stale" and edit:
            return "fixed-declared-fact"
        if finding.status == "accurate":
            return "verified-current"
        if "did not re-verify" in r:
            return "reverify-failed"
        if "Repeated definition" in r:
            return "ambiguous-definition"
        return "needs-review"
    if "below the configured minimum" in r:
        return "low-confidence"
    if "second diagnosis disagreed" in r:
        return "models-disagree"
    if finding.status == "review" and ("rejected" in r or "draft " in r):
        return "draft-rejected"
    return {"stale": "model-stale", "accurate": "model-accurate"}.get(finding.status, "model-uncertain")


def _diagnose(section: Section, changes: list[Change], *, ambiguous: bool = False, provider: ModelProvider | None = None, min_confidence: float = 0.0, require_agreement: bool = False) -> tuple[Finding, Edit | None]:
    ids = sorted(c.unit.id for c in changes)
    if any(u and u.kind == "ambiguous" for c in changes for u in (c.before, c.after)):
        return Finding(section.id, section.path, section.heading, "review",
            "Repeated definition or member of a repeated class; active binding requires human review and no repair is generated",
            ids), None
    # Multiple changes are evaluated jointly by a model or human, never chained
    # into a misleadingly high-confidence deterministic repair.
    if len(changes) == 1 and not ambiguous and not (changes[0].before and changes[0].after and changes[0].before.kind == "function" and changes[0].before.semantic != changes[0].after.semantic):
        rewrite = _static_rewrite(section, changes[0])
        if rewrite:
            after, reason = rewrite
            if not _verify_rewrite(section, after, changes[0]):
                return Finding(section.id, section.path, section.heading, "review", reason + "; repaired text did not re-verify against the new contract, so no repair is offered", ids), None
            return Finding(section.id, section.path, section.heading, "stale", reason, ids, 1.0), Edit(section.id, section.path, section.start, section.end, section.text, after, section.file_hash, "safe", reason)
        old, new = changes[0].before, changes[0].after
        if old and new and old.kind == new.kind:
            snippets = [value for _, _, value in _facts(section.text, section.heading, section.path.endswith('.rst'))]
            current = False
            if old.kind == "function" and old.facts["signature"] != new.facts["signature"]:
                current = new.facts["signature"] in snippets
            elif old.kind == "config" and old.facts.get("value") != new.facts.get("value"):
                current = any(_config_match(new, str(new.facts["value"]), value, section.text) for value in snippets)
            if not current and changes[0].kind == "contract":
                # A table row or --help line already states the new value (and
                # none states the old one, or the rewrite above would have run).
                from dataclasses import replace as _swap
                current = bool(_tabular_values(section, _swap(changes[0], before=new, after=old)))
            if current:
                return Finding(section.id, section.path, section.heading, "accurate", "Explicit documented signature/config literal matches the new contract; surrounding prose is not semantically certified", ids, 1.0), None
    if provider:
        prompt = 'Return {"status":"stale"|"accurate"|"uncertain","reason":string,"confidence":number}. Confidence is a self-rating, not a calibrated probability.'
        answer = provider.json(prompt, context(section, changes))
        if not _valid_diagnosis(answer):
            raise DocMendError("Model diagnosis does not match the response contract")
        status = "review" if answer["status"] == "uncertain" else answer["status"]
        finding = Finding(section.id, section.path, section.heading, status, answer["reason"], ids, float(answer["confidence"]), "model")
        if status == "stale" and answer["confidence"] < min_confidence:
            finding.status = "review"
            finding.reason += f"; self-rated confidence {answer['confidence']:.2f} is below the configured minimum {min_confidence:.2f}"
            return finding, None
        if status == "stale" and require_agreement:
            second = provider.json(prompt, context(section, changes))
            if not _valid_diagnosis(second):
                raise DocMendError("Model diagnosis does not match the response contract")
            if second["status"] != "stale":
                finding.status = "review"
                finding.reason += f"; a second diagnosis disagreed ({second['status']})"
                return finding, None
            finding.confidence = min(float(answer["confidence"]), float(second["confidence"]))
        if status != "stale":
            return finding, None
        draft = provider.json('Return {"after":string,"reason":string}. Rewrite only the supplied documentation section, preserving heading lines, code fences, links and accurate material. Do not invent APIs or features. Include TODO(DocMend) only if a substantive ambiguity needs author review.', {**context(section, changes), "diagnosis": answer["reason"]})
        if set(draft) != {"after", "reason"} or not all(isinstance(draft[k], str) for k in draft) or not draft["after"] or len(draft["after"]) > max(1000, len(section.text)*2):
            raise DocMendError("Model repair does not match the response contract")
        problem = _draft_problem(section, changes, draft["after"])
        if problem:
            finding.status = "review"
            finding.reason += "; " + problem
            return finding, None
        critic = provider.json('Return {"accurate":boolean,"preserves_unaffected":boolean,"reason":string}. Audit the proposed correction against supplied code and original documentation. Reject unsupported claims or unrelated rewrites.', {**context(section, changes), "proposed_documentation": draft["after"]})
        if set(critic) != {"accurate", "preserves_unaffected", "reason"} or type(critic["accurate"]) is not bool or type(critic["preserves_unaffected"]) is not bool or not isinstance(critic["reason"], str):
            raise DocMendError("Repair validation does not match the response contract")
        if not critic["accurate"] or not critic["preserves_unaffected"]:
            finding.status = "review"
            finding.reason += "; repair validator rejected the draft"
            return finding, None
        return finding, Edit(section.id, section.path, section.start, section.end, section.text, draft["after"], section.file_hash, "draft", draft["reason"], "model")
    reason = "Changed code is linked to this section; semantic accuracy requires review"
    if ambiguous:
        reason += "; the short symbol name is ambiguous across source units"
    for c in changes:
        if c.kind == "renamed":
            reason += f"; {c.before.name} appears to be renamed to {c.after.name} (identical body)"
    if any(c.kind in ("added", "removed") for c in changes):
        reason += "; feature addition/removal is not auto-rewritten"
    return Finding(section.id, section.path, section.heading, "review", reason, ids), None


def _blank_defaults(signature: str) -> str | None:
    """The signature with every default value blanked, or None if unparsable."""
    try:
        node = ast.parse("def " + signature + ": pass").body[0]
    except (SyntaxError, ValueError, RecursionError):
        return None
    args = node.args
    args.defaults = [ast.Name("_") for _ in args.defaults]
    args.kw_defaults = [ast.Name("_") if d is not None else None for d in args.kw_defaults]
    return ast.unparse(node)


# The default a parameter's docstring entry declares, in Google, NumPy and
# Sphinx styles: "Defaults to 30.", "default 30", "default: 30", "(default: 30)",
# "default is 30", "default=30". The value may be in backticks.
_DOC_DEFAULT = re.compile(r"\b(?:defaults?\s+to|defaults?\s+is|default\s*[:=]|default)\s+`{0,2}(?P<value>[^\s`,;()]+?)`{0,2}(?=[\s.,;)]|$)", re.I)


def _param_entries(text: str, param: str):
    """(start, end) spans of the docstring entry that documents one parameter."""
    lines = text.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    head = re.compile(r"^(\s*)(?::param\s+(?:[\w\[\], .|]+\s+)?" + re.escape(param) + r"\s*:|\**" + re.escape(param)
                      + r"\**\s*(?:\([^)]*\))?\s*:(?!:))")
    for i, line in enumerate(lines):
        m = head.match(line)
        if not m:
            continue
        indent = len(m[1])
        j = i + 1
        # The entry runs over its more-indented continuation lines.
        while j < len(lines) and lines[j].strip() and len(lines[j]) - len(lines[j].lstrip()) > indent \
                and not lines[j].lstrip().startswith(":param"):
            j += 1
        yield starts[i], starts[j]


def docstring_default_fix(section: Section, changes: list[Change]) -> tuple[str, str] | None:
    """Rewrite stale parameter defaults in a function's own docstring.

    Only when every change is a default-only change to this function (the
    signature with defaults blanked is unchanged), each changed parameter has
    exactly one docstring entry declaring exactly one default, that value
    equals the old default by meaning, and the old value appears nowhere else
    in the docstring. Anything less stays a report. Returns (text, "current")
    when every changed default is already written as its new value.
    """
    if not changes or not section.id.endswith("#docstring"):
        return None
    text = section.text
    spans, current_spans = [], []
    for change in changes:
        old, new = change.before, change.after
        if change.kind != "contract" or not old or not new or old.kind != new.kind or old.kind != "function" \
                or f"{old.path}::{old.name}#docstring" != section.id:
            return None
        if old.facts.get("decorators") != new.facts.get("decorators") or old.semantic != new.semantic:
            return None
        js = bool(old.facts.get("language"))
        if js:
            before_sig, after_sig = old.facts.get("blind"), new.facts.get("blind")
        else:
            before_sig, after_sig = _blank_defaults(old.facts["signature"]), _blank_defaults(new.facts["signature"])
        if before_sig is None or before_sig != after_sig:
            return None
        b, a = _fn_defaults(old), _fn_defaults(new)
        moved = {k: (b[k], a[k]) for k in b if b.get(k) != a.get(k)}
        if not moved or any(v is None for pair in moved.values() for v in pair):
            return None
        for param, (previous, current) in moved.items():
            if js:
                # JSDoc: @param {number} [timeout=30]; the default sits in the brackets.
                tags = list(re.finditer(r"@param\s+(?:\{[^}]*\}\s*)?\[\s*" + re.escape(param) + r"\s*=\s*(?P<value>[^\]\s]+)\s*\]", text))
                if len(tags) != 1:
                    return None
                line_end = text.find("\n", tags[0].end())
                entry = text[tags[0].start():line_end if line_end >= 0 else len(text)]
                if re.search(_HISTORY, entry, re.I) or re.search(r"\b(?:was|previously|used to|formerly)\b", entry, re.I):
                    return None
                written, a0 = tags[0]["value"], tags[0].start("value")
                b0 = a0 + len(written)
                as_js = {"True": "true", "False": "false", "None": "null"}
                if _same_value(written, current) or written == as_js.get(current):
                    current_spans.append((a0, b0))
                elif _same_value(written, previous) or written == as_js.get(previous):
                    spans.append((a0, b0, as_js.get(current) or _in_doc_style(current, written)))
                else:
                    return None
                bare = _unquote(previous) or as_js.get(previous, previous)
                if [m for m in re.finditer(r"(?<![\w.])" + re.escape(bare) + r"(?![\w])", text) if not a0 <= m.start() < b0]:
                    return None
                continue
            entries = list(_param_entries(text, param))
            if len(entries) != 1:
                return None
            start, end = entries[0]
            entry = text[start:end]
            if re.search(_HISTORY, entry, re.I) or re.search(r"\b(?:was|previously|used to|formerly)\b", entry, re.I):
                return None
            found = list(_DOC_DEFAULT.finditer(entry))
            if len(found) != 1:
                return None
            written = found[0]["value"].rstrip(".")
            a0 = start + found[0].start("value")
            b0 = a0 + len(written)
            if _same_value(written, current) or (_unquote(current) or None) == written:
                current_spans.append((a0, b0))
                continue
            if _same_value(written, previous):
                spans.append((a0, b0, _in_doc_style(current, written)))
            elif (_unquote(previous) or None) == written:
                spans.append((a0, b0, _unquote(current) or current))
            else:
                return None
            bare = _unquote(previous) or previous
            others = [m for m in re.finditer(r"(?<![\w.])" + re.escape(bare) + r"(?![\w])", text) if not a0 <= m.start() < b0]
            if others:
                return None  # The old value is also written elsewhere: a person decides.
    if current_spans and not spans:
        return text, "current"  # Every changed default is already documented as the new value.
    if not spans or current_spans or len({(a, b) for a, b, _ in spans}) != len(spans):
        return None
    after = text
    for a0, b0, value in sorted(spans, reverse=True):
        after = after[:a0] + value + after[b0:]
    return after, "Docstring default differs from the new signature default"
