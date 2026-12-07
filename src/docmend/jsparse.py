"""JavaScript and TypeScript contracts from tree-sitter syntax trees.

Optional: install ``docmend[js]``. Source is parsed, never executed.
"""
from __future__ import annotations

import json
import re

from .models import CodeUnit, DocMendError, digest

JS_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")

try:
    import tree_sitter
    import tree_sitter_javascript
    import tree_sitter_typescript
except ImportError:  # pragma: no cover - exercised when the extra is absent
    tree_sitter = None

_parsers: dict[str, object] = {}


def available() -> bool:
    return tree_sitter is not None


def _parser(path: str):
    kind = "tsx" if path.endswith(".tsx") else "ts" if path.endswith((".ts", ".mts", ".cts")) else "js"
    if kind not in _parsers:
        lang = {"js": tree_sitter_javascript.language, "ts": tree_sitter_typescript.language_typescript,
                "tsx": tree_sitter_typescript.language_tsx}[kind]()
        _parsers[kind] = tree_sitter.Parser(tree_sitter.Language(lang))
    return _parsers[kind]


def _text(node) -> str:
    return node.text.decode("utf-8") if node is not None else None


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("( ", "(").replace(" )", ")").strip()


def _tokens(node) -> str:
    # Whitespace and comments do not change behaviour.
    out = []
    def walk(n):
        if n.type == "comment":
            return
        if n.child_count == 0:
            out.append(n.type + ":" + _text(n))
        for c in n.children:
            walk(c)
    if node is not None:
        walk(node)
    return " ".join(out)


def _params(node) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for p in node.named_children if node is not None else []:
        if p.type == "comment":
            continue
        pattern, value = p.child_by_field_name("pattern"), p.child_by_field_name("value")
        if p.type == "assignment_pattern":
            pattern, value = p.child_by_field_name("left"), p.child_by_field_name("right")
        elif p.type in ("identifier", "rest_pattern", "object_pattern", "array_pattern"):
            pattern = p
        result[_squash(_text(pattern or p))] = _squash(_text(value)) if value is not None else None
    return result


_JS_LITERALS = ("number", "string", "true", "false", "null")


def _js_literal(node) -> str | None:
    """A literal default in Python spelling (true -> True), or None if not a literal."""
    if node is None:
        return None
    if node.type == "unary_expression" and node.named_child_count == 1 and node.named_children[0].type == "number" and _text(node).startswith("-"):
        return _squash(_text(node))
    if node.type not in _JS_LITERALS:
        return None
    return {"true": "True", "false": "False", "null": "None"}.get(node.type, _text(node))


def _defaults(node) -> tuple[dict[str, str], str]:
    """Literal parameter defaults, including destructured options, and the
    parameter text with every literal default blanked to `_`.

    `(url, timeout = 30)` and `({ timeout = 30, retries } = {})` both give
    {"timeout": "30"}; the blanked text tells a default-only change apart
    from any other signature change.
    """
    found, spans = {}, []

    def take(name_node, value):
        literal = _js_literal(value)
        if name_node is not None and name_node.type in ("identifier", "shorthand_property_identifier_pattern") and literal is not None:
            found[_text(name_node)] = literal
            spans.append((value.start_byte, value.end_byte))

    def walk(n):
        if n.type == "assignment_pattern":
            take(n.child_by_field_name("left"), n.child_by_field_name("right"))
        elif n.type == "object_assignment_pattern":
            take(n.child_by_field_name("left"), n.child_by_field_name("right"))
        elif n.type in ("required_parameter", "optional_parameter"):
            take(n.child_by_field_name("pattern"), n.child_by_field_name("value"))
        for c in n.named_children:
            walk(c)
    if node is None:
        return {}, "()"
    walk(node)
    raw = node.text
    for a, b in sorted(spans, reverse=True):
        raw = raw[:a - node.start_byte] + b"_" + raw[b - node.start_byte:]
    return found, _squash(raw.decode("utf-8", "replace"))


def _accessor_kind(method) -> str | None:
    """"get" or "set" for an accessor method_definition, else None."""
    for c in method.children:
        if c.type in ("get", "set"):
            return c.type
        if c.type == "property_identifier" or c.is_named and c.type not in ("accessibility_modifier", "override_modifier"):
            break
    return None


def parse_js(path: str, text: str) -> list[CodeUnit]:
    if not available():
        raise DocMendError("JavaScript/TypeScript support needs the optional docmend[js] extra")
    source = text.encode("utf-8")
    tree = _parser(path).parse(source)
    if tree.root_node.has_error:
        raise DocMendError(f"Cannot parse JavaScript/TypeScript source: {path}")
    lines = text.splitlines(keepends=True)
    units: list[CodeUnit] = []

    def span(node):
        return node.start_point[0] + 1, node.end_point[0] + 1

    def function(name, node, outer, exported):
        params = node.child_by_field_name("parameters")
        if params is None and node.child_by_field_name("parameter") is not None:
            single = node.child_by_field_name("parameter")
            plist = {_text(single): None}
            defaults, blind = {}, "(" + _text(single) + ")"
            ptext = "(" + _text(single) + ")"
        else:
            plist, ptext = _params(params), _squash(_text(params)) if params is not None else "()"
        defaults, blind = _defaults(params) if params is not None else ({}, ptext)
        short = name.rsplit(".", 1)[-1]
        signature = short + ptext
        ret = node.child_by_field_name("return_type")
        is_async = any(c.type == "async" for c in node.children)
        contract = json.dumps({"signature": signature, "return": _squash(_text(ret)).lstrip(": ") if ret is not None else None,
                               "async": is_async, "exported": exported}, sort_keys=True)
        start, end = span(outer)
        units.append(CodeUnit(f"{path}::{name}", path, name, "function", start, end, "".join(lines[start-1:end]),
                              contract, digest(_tokens(node.child_by_field_name("body"))),
                              {"signature": signature, "params": plist, "decorators": [], "cli_names": [], "language": "javascript",
                               "defaults": defaults, "blind": short + blind}))

    def accessor(name, pair, exported):
        """One property unit for a `get x()` / `set x(v)` pair: one name, not two definitions."""
        pair = sorted(pair, key=lambda m: m.start_byte)
        short = name.rsplit(".", 1)[-1]
        parts = []
        for m in pair:
            params = m.child_by_field_name("parameters")
            ret = m.child_by_field_name("return_type")
            parts.append(f"{_accessor_kind(m)} {short}" + (_squash(_text(params)) if params is not None else "()")
                         + (_squash(_text(ret)) if ret is not None else ""))
        signature = " / ".join(parts)
        contract = json.dumps({"signature": signature, "accessor": True, "exported": exported}, sort_keys=True)
        start, end = span(pair[0])[0], span(pair[-1])[1]
        units.append(CodeUnit(f"{path}::{name}", path, name, "function", start, end, "".join(lines[start-1:end]),
                              contract, digest(" ".join(_tokens(m.child_by_field_name("body")) for m in pair)),
                              {"signature": signature, "params": {}, "decorators": [], "cli_names": [], "language": "javascript",
                               "defaults": {}, "blind": signature, "accessor": True}))

    def klass(node, outer, exported, prefix=""):
        name = prefix + _text(node.child_by_field_name("name"))
        heritage = [_squash(_text(c)) for c in node.named_children if c.type == "class_heritage"]
        fields, members = {}, []
        for m in node.child_by_field_name("body").named_children:
            if m.type in ("public_field_definition", "field_definition"):
                key = m.child_by_field_name("name") or m.child_by_field_name("property")
                ann, val = m.child_by_field_name("type"), m.child_by_field_name("value")
                fields[_text(key)] = {"annotation": _squash(_text(ann)).lstrip(": ") if ann is not None else None,
                                      "value": _squash(_text(val)) if val is not None else None}
            elif m.type == "method_definition":
                members.append(m)
        contract = json.dumps({"bases": heritage, "fields": fields, "exported": exported}, sort_keys=True)
        start, end = span(outer)
        units.append(CodeUnit(f"{path}::{name}", path, name, "class", start, end, "".join(lines[start-1:end]),
                              contract, digest(contract), {"fields": fields, "language": "javascript"}))
        by_name: dict[str, list] = {}
        for m in members:
            by_name.setdefault(_text(m.child_by_field_name("name")), []).append(m)
        for member, group in by_name.items():
            kinds = sorted(_accessor_kind(m) or "" for m in group)
            if len(group) == 2 and kinds == ["get", "set"]:
                accessor(name + "." + member, group, exported)
            else:
                for m in group:  # A real repeat stays a repeat (reported as ambiguous).
                    function(name + "." + member, m, m, exported)

    def declaration(node, outer, exported):
        if node.type in ("function_declaration", "generator_function_declaration"):
            function(_text(node.child_by_field_name("name")), node, outer, exported)
        elif node.type in ("class_declaration", "abstract_class_declaration"):
            klass(node, outer, exported)
        elif node.type in ("lexical_declaration", "variable_declaration"):
            for d in node.named_children:
                if d.type != "variable_declarator":
                    continue
                name, value = d.child_by_field_name("name"), d.child_by_field_name("value")
                if name is None or name.type != "identifier" or value is None:
                    continue
                if value.type in ("arrow_function", "function_expression", "function"):
                    function(_text(name), value, outer, exported)
                elif _text(name).isupper() and value.type in ("number", "string", "true", "false", "null", "template_string"):
                    val = _squash(_text(value))
                    contract = json.dumps({"value": val}, sort_keys=True)
                    start, end = span(outer)
                    units.append(CodeUnit(f"{path}::{_text(name)}", path, _text(name), "config", start, end,
                                          "".join(lines[start-1:end]), contract, digest(contract),
                                          {"value": val, "language": "javascript"}))

    for node in tree.root_node.named_children:
        if node.type == "export_statement":
            inner = node.child_by_field_name("declaration")
            if inner is not None:
                declaration(inner, node, True)
        else:
            declaration(node, node, False)
    return units
