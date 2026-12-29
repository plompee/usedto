"""Finds which functions differ between two versions of a file."""

from __future__ import annotations

import ast
import difflib
from dataclasses import dataclass, field, replace

from .runner import Target

FILES = 200  # project files to read for one compared file


@dataclass
class Param:
    name: str
    annotation: ast.expr | None = None
    default: ast.expr | None = None
    kind: str = "normal"  # positional, normal, keyword, args, kwargs

    @property
    def required(self):
        return self.default is None and self.kind not in ("args", "kwargs")


@dataclass
class Class:
    name: str
    params: list[Param] = field(default_factory=list)
    members: list[str] = field(default_factory=list)  # for enums
    abstract: bool = False
    home: str = ""  # the import name of its file, if that is not the file being compared
    shape: tuple = ()  # what an abstract class promises: (name, is a method, type hint)
    bases: list[str] = field(default_factory=list)
    init: ast.AST | None = None  # the __init__ method, which shows what its parameters are used for
    has: set[str] = field(default_factory=set)  # names of its methods and attributes


@dataclass
class Function:
    name: str
    kind: str
    params: list[Param]
    node: ast.AST
    print: str  # the code without comments, layout or docstring

    @property
    def target(self):
        return Target(
            self.name, self.kind,
            tuple(p.name for p in self.params if p.kind in ("args", "kwargs")),
            tuple(p.name for p in self.params if p.kind in ("positional", "normal")),
        )  # fmt: skip


@dataclass
class Change:
    """One thing to compare. `why` says what made it worth comparing."""

    name: str
    old: Function
    new: Function
    why: str
    old_lines: frozenset  # changed line numbers in the old file, inside this function
    new_lines: frozenset


class Module:
    """One file. With a path, it also knows the classes and constants of the project files it imports."""

    def __init__(self, source: str, path=None, top=None, loaded=None):
        self.source, self.path, self.top = source, path, top
        self.loaded = {} if loaded is None else loaded
        self.tree = ast.parse(source)
        self.functions: dict[str, Function] = {}
        self.classes: dict[str, Class] = {}
        self.constants: dict[str, str] = {}
        self.aliases: dict[str, ast.expr] = {}
        self.executable = _executable(compile(source, "<module>", "exec"))
        if path is not None:
            self.loaded[path] = self
            self._imports()
        self._walk(self.tree.body, "")
        for node in self.tree.body:
            targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
            for target in targets:
                if isinstance(target, ast.Name) and getattr(node, "value", None) is not None:
                    self.constants[target.id] = ast.dump(node.value)
                    self.aliases[target.id] = node.value

    def _walk(self, body, prefix):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._function(node, prefix)
            elif isinstance(node, ast.ClassDef):
                self._class(node, prefix)
                self._walk(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, (ast.If, ast.Try)) and not prefix:
                self._walk(node.body, prefix)

    def _imports(self):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom):
                base = self.path.parent
                for _ in range(node.level - 1):
                    base = base.parent
                names = [node.module] if node.module else []
                # `from . import cart` names a file, and `from .cart import Item` something in a file.
                names += [".".join(filter(None, [node.module, a.name])) for a in node.names]
            elif isinstance(node, ast.Import):
                base, names = None, [a.name for a in node.names]
            else:
                continue
            for name in names:
                place = (base if base and getattr(node, "level", 0) else self.top).joinpath(*name.split("."))
                for file in (place.with_suffix(".py"), place / "__init__.py"):
                    if file.is_file():
                        self._borrow(file)

    def _borrow(self, file):
        other = self.loaded.get(file)
        if other is None:
            if len(self.loaded) > FILES:
                return
            try:
                other = Module(file.read_text("utf-8"), file, self.top, self.loaded)
            except (SyntaxError, UnicodeDecodeError, OSError):
                return
        home = import_name(file, self.top)
        for name, info in other.classes.items():
            self.classes.setdefault(name, info if info.home else replace(info, home=home))
        for name, value in other.aliases.items():
            self.aliases.setdefault(name, value)

    def _tuple_fields(self, node):
        """The field names in namedtuple("X", "a b c"), which may have been given a name first."""
        if isinstance(node, ast.Name):
            node = next((n.value for n in self.tree.body if isinstance(n, ast.Assign)
                         and getattr(n.targets[0], "id", "") == node.id), None)
        if not isinstance(node, ast.Call) or _last_name(node) != "namedtuple" or len(node.args) < 2:
            return None
        try:
            names = ast.literal_eval(node.args[1])
        except ValueError:
            return None
        return names.replace(",", " ").split() if isinstance(names, str) else list(names)

    def concrete(self, name):
        """The class itself and everything in this file that inherits from it."""
        out = [name]
        for other in self.classes.values():
            if other.name != name and any(b in out for b in other.bases):
                out.append(other.name)
        return [n for n in out if not self.classes[n].abstract] or out

    def callers(self, name):
        """Functions in this file that use this name, the closest first."""
        found, wave = [], [name]
        for _ in range(3):
            short = {n.rpartition(".")[2] if not n.endswith(".__init__") else n.split(".")[-2] for n in wave}
            wave = [n for n, f in self.functions.items() if n != name and n not in found and f.kind != "class" and any(
                getattr(x, "attr", getattr(x, "id", None)) in short for x in ast.walk(f.node)
                if isinstance(x, (ast.Attribute, ast.Name)))]
            # Public functions are usually easier to call than private ones.
            found += sorted(wave, key=lambda n: n.rpartition(".")[2].startswith("_"))
        return found

    def _function(self, node, prefix):
        marks = [_last_name(d) for d in node.decorator_list]
        if any(m in ("overload", "setter", "deleter", "fixture", "abstractmethod") for m in marks):
            return
        params = params_of(node.args)
        kind = "function"
        if prefix:
            kind = "method"
            if "staticmethod" in marks:
                kind = "staticmethod"
            elif "classmethod" in marks or node.name == "__new__":
                kind, params = "classmethod", params[1:]
            elif "property" in marks or "cached_property" in marks:
                kind = "property"
            if kind in ("method", "property"):
                params = params[1:]
        if prefix and node.name == "__init__":
            kind, name = "class", prefix[:-1]
        else:
            name = prefix + node.name
        self.functions[name] = Function(name, kind, params, node, _print(node))

    def _class(self, node, prefix):
        info = Class(prefix + node.name)
        bases = [_last_name(b) for b in node.bases]
        marks = [_last_name(d) for d in node.decorator_list]
        info.abstract = "Protocol" in bases or any(
            "abstractmethod" in [_last_name(d) for d in getattr(n, "decorator_list", [])] for n in node.body)
        info.bases = bases
        info.shape = tuple(
            (n.name, not {"property", "cached_property"} & {_last_name(d) for d in n.decorator_list}, n.returns)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) else (n.target.id, False, n.annotation)
            for n in node.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("__")
            or isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name))
        info.has = {getattr(n, "name", "") for n in node.body} | {
            n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute) and getattr(n.value, "id", "") == "self"}
        for base in bases:
            info.has |= self.classes[base].has if base in self.classes else set()
        fields = [n for n in node.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)]
        if any(b in ("Enum", "IntEnum", "StrEnum", "Flag", "IntFlag") for b in bases):
            info.members = [t.id for n in node.body if isinstance(n, ast.Assign)
                            for t in n.targets if isinstance(t, ast.Name) and not t.id.startswith("_")]
        elif "dataclass" in marks or "NamedTuple" in bases or "BaseModel" in bases or "define" in marks:
            for base in bases:
                info.params += [p for p in self.classes.get(base, Class("")).params]
            for n in fields:
                if _last_name(n.annotation) == "ClassVar" or "init=False" in (n.value and ast.unparse(n.value) or ""):
                    continue
                info.params.append(Param(n.target.id, n.annotation, n.value, "keyword"))
        else:
            made = {getattr(n, "name", ""): n for n in node.body}
            init = made.get("__init__") or made.get("__new__")
            fields = next(filter(None, (self._tuple_fields(b) for b in node.bases)), None)
            if init and init.args.args:
                info.params, info.init = params_of(init.args)[1:], init
            elif fields:
                info.params = [Param(f) for f in fields]
            else:
                parent = next((self.classes[b] for b in bases if b in self.classes), Class(""))
                info.params, info.init = parent.params, parent.init
        self.classes[info.name] = info
        # The part of a class outside its methods, such as field defaults, is compared by building one.
        rest = [n for n in node.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        if rest and not info.members and not info.abstract:
            shell = ast.Module(body=rest + [ast.Expr(d) for d in node.decorator_list], type_ignores=[])
            self.functions[info.name] = Function(info.name, "class", info.params, node, _print(shell))


def import_root(root, file):
    """The first folder above a file that is not a package. Its files are imported by their path below it."""
    top = file.parent
    while (top / "__init__.py").exists() and top != root:
        top = top.parent
    return top


def import_name(file, top):
    parts = list(file.relative_to(top).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def params_of(args: ast.arguments) -> list[Param]:
    plain = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(plain) - len(args.defaults)) + list(args.defaults)
    out = [Param(a.arg, a.annotation, d, "positional" if a in args.posonlyargs else "normal")
           for a, d in zip(plain, defaults)]
    if args.vararg:
        out.append(Param(args.vararg.arg, args.vararg.annotation, None, "args"))
    out += [Param(a.arg, a.annotation, d, "keyword") for a, d in zip(args.kwonlyargs, args.kw_defaults)]
    if args.kwarg:
        out.append(Param(args.kwarg.arg, args.kwarg.annotation, None, "kwargs"))
    return out


def _last_name(node):
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Subscript):
        node = node.value
    return getattr(node, "attr", getattr(node, "id", ""))


class _Strip(ast.NodeTransformer):
    """Removes docstrings, which are not behaviour."""

    def visit(self, node):
        self.generic_visit(node)
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                node.body = body[1:] or [ast.Pass()]
        return node


def _print(node):
    return ast.dump(_Strip().visit(ast.parse(ast.unparse(node))))


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def compare(old: Module, new: Module) -> tuple[list[Change], list[str], list[str]]:
    """The functions to compare, plus the names that were added and removed."""
    moved_constants = {k for k in old.constants.keys() & new.constants.keys()
                       if old.constants[k] != new.constants[k]}
    old_text, new_text = old.source.splitlines(), new.source.splitlines()
    old_lines, new_lines = set(), set()
    matcher = difflib.SequenceMatcher(None, old_text, new_text, autojunk=False)
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag != "equal":
            old_lines.update(range(a + 1, b + 1))
            new_lines.update(range(c + 1, d + 1))

    changes = []
    for name in new.functions:
        a, b = old.functions.get(name), new.functions[name]
        if a is None or a.kind != b.kind:
            continue
        used = sorted(moved_constants & _names(b.node))
        if a.print != b.print:
            why = "its code changed"
        elif used:
            why = f"it uses {', '.join(used)}, which changed"
        else:
            continue
        changes.append(Change(name, a, b, why, _inside(old_lines & old.executable, a.node),
                              _inside(new_lines & new.executable, b.node)))
    added = [n for n in new.functions if n not in old.functions]
    removed = [n for n in old.functions if n not in new.functions]
    return changes, added, removed


def _executable(code):
    """Line numbers that can run, inside functions. Docstrings, comments and signatures are not among them."""
    lines = set()
    for inner in code.co_consts:
        if hasattr(inner, "co_lines"):
            lines |= {n for _, _, n in inner.co_lines() if n and n != inner.co_firstlineno} | _executable(inner)
    return lines


def _inside(lines, node):
    return frozenset(n for n in lines if node.lineno <= n <= node.end_lineno)
