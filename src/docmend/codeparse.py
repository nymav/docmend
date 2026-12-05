"""Python AST, TOML and (optional) JavaScript/TypeScript semantic contracts. Analysis does not execute source files."""
from __future__ import annotations

import ast
import json
import re
import tomllib

from .models import CodeUnit, DocMendError, digest
from .adapters import parse_json
from . import jsparse


def _literal(node: ast.AST | None) -> str | None:
    return ast.unparse(node) if node is not None else None


# Wrappers whose call holds the real default: pydantic/dataclasses/attrs
# fields and FastAPI/typer parameter helpers.
_DEFAULT_WRAPPERS = {"Field", "field", "ib", "attrib", "Query", "Path", "Body", "Header", "Cookie", "Form", "File", "Option", "Argument"}


def _default(node: ast.AST | None) -> str | None:
    """The literal default a value declares.

    `Field(default=5, ge=0)`, `Field(5)`, `field(default=3)` and
    `typer.Option(8000, help=...)` declare 5, 5, 3 and 8000. A wrapper with
    only default_factory, or `...` (required), declares no literal default.
    Anything else is its own source text, as before.
    """
    if isinstance(node, ast.Call):
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
        if name in _DEFAULT_WRAPPERS:
            value = next((k.value for k in node.keywords if k.arg == "default"), None)
            if value is None and node.args:
                value = node.args[0]
            if value is None or (isinstance(value, ast.Constant) and value.value is Ellipsis):
                return None
            return ast.unparse(value)
    return _literal(node)


def _body(nodes: list[ast.stmt], params: set[str] | frozenset = frozenset()) -> str:
    import copy
    nodes = copy.deepcopy(list(nodes))
    if nodes and isinstance(nodes[0], ast.Expr) and isinstance(nodes[0].value, ast.Constant) and isinstance(nodes[0].value.value, str):
        nodes = nodes[1:]
    module = ast.Module(body=nodes, type_ignores=[])
    # Renaming a local variable is not a behaviour change. Assigned names that
    # are not parameters or global/nonlocal get canonical names in order of
    # first appearance, so pure local renames hash identically.
    declared = {n for node in ast.walk(module) if isinstance(node, (ast.Global, ast.Nonlocal)) for n in node.names}
    local = {n.id for n in ast.walk(module) if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))} - set(params) - declared
    canonical: dict[str, str] = {}
    for node in ast.walk(module):
        if isinstance(node, ast.Name) and node.id in local:
            node.id = canonical.setdefault(node.id, f"_local{len(canonical)}")
    return ast.dump(module, include_attributes=False)


def _typer_options(node) -> dict:
    """{param: (flag, Option call)} for a typer command's Option() parameters.

    Only functions decorated with .command()/.callback() count. The flag is
    the first explicit "--name" in the Option call, else --param-name.
    """
    if not any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ("command", "callback") for d in node.decorator_list):
        return {}
    args = node.args
    positional = args.posonlyargs + args.args
    pairs = list(zip(positional[len(positional) - len(args.defaults):], args.defaults)) + list(zip(args.kwonlyargs, args.kw_defaults))
    found = {}
    for a, value in pairs:
        if isinstance(value, ast.Call) and (value.func.attr if isinstance(value.func, ast.Attribute) else getattr(value.func, "id", None)) == "Option":
            named = [x.value for x in value.args if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.startswith("--")]
            found[a.arg] = (named[0] if named else "--" + a.arg.replace("_", "-"), value)
    return found


def _option_blind(node) -> str:
    """The signature with typer Option defaults blanked: what else changed."""
    import copy
    args = copy.deepcopy(node.args)
    for call in [v for v in [*args.defaults, *args.kw_defaults] if isinstance(v, ast.Call)]:
        if (call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", None)) == "Option":
            call.keywords = [k for k in call.keywords if k.arg != "default"]
            call.args = [x for x in call.args if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.startswith("-")]
    return node.name + "(" + ast.unparse(args) + ")"


def parse_python(path: str, text: str) -> list[CodeUnit]:
    try:
        tree = ast.parse(text, filename=path)
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise DocMendError(f"Cannot parse Python source: {path}") from exc
    lines = text.splitlines(keepends=True)
    units: list[CodeUnit] = []

    def visit(node: ast.AST, prefix: str = "") -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = prefix + node.name
            args = node.args
            positional = args.posonlyargs + args.args
            defaults: dict[str, str | None] = {a.arg: None for a in positional}
            for a, value in zip(positional[len(positional) - len(args.defaults):], args.defaults):
                defaults[a.arg] = _default(value)
            defaults.update({a.arg: _default(v) for a, v in zip(args.kwonlyargs, args.kw_defaults)})
            signature = node.name + "(" + ast.unparse(args) + ")"
            decorators = [ast.unparse(d) for d in node.decorator_list]
            cli_names = []
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute) and decorator.func.attr in ("command", "group", "option", "argument"):
                    cli_names += [a.value for a in decorator.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                    cli_names += [k.value.value for k in decorator.keywords if k.arg == "name" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str)]
            contract = json.dumps({"signature": signature, "return": _literal(node.returns), "decorators": decorators, "async": isinstance(node, ast.AsyncFunctionDef)}, sort_keys=True)
            start = min([node.lineno, *[d.lineno for d in node.decorator_list]])
            units.append(CodeUnit(f"{path}::{name}", path, name, "function", start, node.end_lineno or node.lineno, "".join(lines[start-1:node.end_lineno]), contract, digest(_body(node.body, {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg] if a})), {"signature": signature, "params": defaults, "decorators": decorators, "cli_names": cli_names, "option_blind": _option_blind(node)}))
            # typer: each Option() parameter is also a --flag config unit, like click.
            for flag, call in _typer_options(node).values():
                value = _default(call)
                default = next((k.value for k in call.keywords if k.arg == "default"), call.args[0] if call.args else None)
                if value is not None and isinstance(default, (ast.Constant, ast.UnaryOp)) and not (isinstance(default, ast.Constant) and isinstance(default.value, str) and default.value.startswith("-")) \
                        and not any(u.id == f"{path}::{flag}" for u in units):
                    units.append(CodeUnit(f"{path}::{flag}", path, flag, "config", call.lineno, call.end_lineno or call.lineno, "".join(lines[call.lineno-1:call.end_lineno]), json.dumps({"value": value}), digest(json.dumps({"value": value})), {"value": value, "cli_flag": True}))
        elif isinstance(node, ast.ClassDef):
            name = prefix + node.name
            fields = {n.target.id: {"annotation": _literal(n.annotation), "value": _default(n.value)} for n in node.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}
            # Field default values are their own config units (below), so a
            # changed default is one precise change, not a whole-class change.
            shape = {k: v["annotation"] for k, v in fields.items()}
            contract = json.dumps({"bases": [ast.unparse(b) for b in node.bases], "fields": shape, "decorators": [ast.unparse(d) for d in node.decorator_list]}, sort_keys=True)
            start = min([node.lineno, *[d.lineno for d in node.decorator_list]])
            units.append(CodeUnit(f"{path}::{name}", path, name, "class", start, node.end_lineno or node.lineno, "".join(lines[start-1:node.end_lineno]), contract, digest(contract), {"fields": fields}))
            for child in node.body:
                if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name) and child.value is not None:
                    value = _default(child.value)
                    declared = _literal(child.value)
                    # The contract keeps the whole declaration, so a changed
                    # constraint (ge=0 -> ge=1) is still a reported change;
                    # repairs use only the extracted default.
                    contract = json.dumps({"value": value} if declared == value else {"value": value, "declared": declared}, sort_keys=True)
                    units.append(CodeUnit(f"{path}::{name}.{child.target.id}", path, f"{name}.{child.target.id}", "config", child.lineno, child.end_lineno or child.lineno, "".join(lines[child.lineno-1:child.end_lineno]), contract, digest(contract), {"value": value, "owner": name}))
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    visit(child, name + ".")
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    value = _literal(node.value)
                    contract = json.dumps({"value": value}, sort_keys=True)
                    units.append(CodeUnit(f"{path}::{target.id}", path, target.id, "config", node.lineno, node.end_lineno or node.lineno, "".join(lines[node.lineno-1:node.end_lineno]), contract, digest(contract), {"value": value}))
    for node in tree.body:
        visit(node)
    # Environment variables read with a literal fallback:
    # os.environ.get("NAME", <literal>) / os.getenv("NAME", <literal>).
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("get", "getenv") \
                and len(node.args) == 2 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str) \
                and re.fullmatch(r"[A-Z][A-Z0-9_]*", node.args[0].value) and isinstance(node.args[1], (ast.Constant, ast.UnaryOp)) \
                and ast.unparse(node.func.value) in ("os.environ", "environ", "os") and (node.func.attr == "get") == (ast.unparse(node.func.value) != "os"):
            name, value = node.args[0].value, _literal(node.args[1])
            units.append(CodeUnit(f"{path}::env:{name}", path, name, "config", node.lineno, node.end_lineno or node.lineno, "".join(lines[node.lineno-1:node.end_lineno]), json.dumps({"value": value}), digest(json.dumps({"value": value})), {"value": value, "env": True}))
    # CLI options: parser.add_argument("--flag", ..., default=<literal>) and
    # click/typer-style @click.option("--flag", default=<literal>) anywhere.
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("add_argument", "option"):
            flags = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("--")]
            default = next((k.value for k in node.keywords if k.arg == "default"), None)
            if flags and default is not None and isinstance(default, (ast.Constant, ast.UnaryOp)):
                value = _literal(default)
                units.append(CodeUnit(f"{path}::{flags[0]}", path, flags[0], "config", node.lineno, node.end_lineno or node.lineno, "".join(lines[node.lineno-1:node.end_lineno]), json.dumps({"value": value}), digest(json.dumps({"value": value})), {"value": value, "cli_flag": True}))
    return units


def parse_toml(path: str, text: str) -> list[CodeUnit]:
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise DocMendError(f"Cannot parse TOML: {path}") from exc
    units = []
    lines = text.splitlines()

    def locate(parts: list[str]) -> tuple[int, int]:
        # Best-effort one-based line of a leaf key; whole file if not found.
        begin = 0
        if len(parts) > 1:
            table = re.compile(r"^\s*\[\s*" + r"\s*\.\s*".join(re.escape(p) for p in parts[:-1]) + r"\s*\]\s*(#.*)?$")
            begin = next((i + 1 for i, line in enumerate(lines) if table.match(line)), None)
            if begin is None:
                return 1, len(lines)
        key = re.compile(r"^\s*[\"']?" + re.escape(parts[-1]) + r"[\"']?\s*=")
        for i in range(begin, len(lines)):
            if i > begin and re.match(r"^\s*\[", lines[i]):
                break
            if key.match(lines[i]):
                return i + 1, i + 1
        return 1, len(lines)

    def walk(values: dict, prefix: str = "") -> None:
        for key, value in values.items():
            name = prefix + key
            if isinstance(value, dict):
                walk(value, name + ".")
            else:
                val = json.dumps(value, sort_keys=True, default=str)
                start, end = locate(name.split("."))
                units.append(CodeUnit(f"{path}::{name}", path, name, "config", start, end, f"{name} = {val}", val, digest(val), {"value": val}))
    walk(document)
    return units


def parse_code(files: dict[str, str], *, review_duplicates: bool = False) -> dict[str, CodeUnit]:
    units = []
    for path, text in sorted(files.items()):
        if path.endswith(".py"):
            units.extend(parse_python(path, text))
        elif path.endswith(".json") and not path.endswith(".docmend-baseline.json"):
            units.extend(parse_json(path, text))
        elif path.endswith(".toml") and not path.endswith(".docmend.toml"):
            units.extend(parse_toml(path, text))
        elif path.endswith(jsparse.JS_SUFFIXES) and jsparse.available():
            # Without the optional extra these files are reported as coverage gaps.
            units.extend(jsparse.parse_js(path, text))
    groups: dict[str, list[CodeUnit]] = {}
    for unit in units:
        groups.setdefault(unit.id, []).append(unit)
    duplicates = {key for key, group in groups.items() if len(group) > 1}
    if duplicates and not review_duplicates:
        raise DocMendError("Duplicate code-unit definitions are ambiguous; disambiguate before analysis")
    # Never select a presumed runtime binding. Keep every definition as evidence
    # under one ambiguous unit, including methods of repeated class definitions.
    repeated_classes = {u.id for u in units if u.id in duplicates and u.kind == "class"}
    result = {}
    for key, group in groups.items():
        if key in duplicates or any(key.startswith(parent + ".") for parent in repeated_classes):
            first = group[0]
            contract = json.dumps([u.contract for u in group])
            semantic = digest(json.dumps([u.semantic for u in group]))
            result[key] = CodeUnit(key, first.path, first.name, "ambiguous", first.line,
                max(u.end_line for u in group), "\n\n".join(u.source for u in group),
                contract, semantic, {"definition_lines": [u.line for u in group],
                "reason": "Repeated definition or member of a repeated class; active binding is not inferred"})
        else:
            result[key] = group[0]
    return result
