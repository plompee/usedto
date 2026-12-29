"""Makes up inputs: from type hints when there are any, otherwise from how the code uses each value."""

from __future__ import annotations

import ast
import random
import re

from .source import Module, Param
from .values import Make, Member, Recorded

INTS = [0, 1, -1, 2, 3, 5, 7, 10, 12, 60, 99, 100, 101, 255, 1000, 1024, 10**6, -7]
FLOATS = [0.0, 1.0, -1.0, 0.5, 0.1, 1.5, 2.5, 9.99, 19.99, 100.0, 1e-9, 1e9, -2.75]
STRINGS = ["", "a", "b", "ab", "A", "abc", "hello", "Hello World", " ", "  a ", "a b", "a,b", "a-b", "a_b", "0",
           "1", "-1", "3.5", "007", "a\nb", "é", "ß", "日本", "x" * 20, "a.b", "a/b", "a@b.com", "None", "true"]  # fmt: skip
STRING_METHODS = {"split", "strip", "lower", "upper", "replace", "startswith", "endswith", "encode", "join",
                  "format", "lstrip", "rstrip", "title", "isdigit", "isalpha", "splitlines", "casefold",
                  "partition", "zfill", "removeprefix", "removesuffix", "translate"}  # fmt: skip
SIMPLE = {"int": "int", "float": "float", "str": "str", "bool": "bool", "bytes": "bytes", "None": "none",
          "Decimal": "any", "object": "any", "Any": "any", "Number": "float", "Real": "float",
          "SupportsFloat": "float", "AnyStr": "str", "Text": "str"}  # fmt: skip
LISTS = {"list", "List", "Sequence", "Iterable", "Collection", "Iterator", "MutableSequence", "Generator"}
SETS = {"set", "Set", "frozenset", "FrozenSet", "AbstractSet"}
DICTS = {"dict", "Dict", "Mapping", "MutableMapping", "defaultdict", "OrderedDict", "Counter"}
ANY = ("any",)
# What people usually mean by these names.
NAMES = {
    "str": "s text string name path url pat pattern msg message line key prefix suffix title word sep char label "
           "filename email code html query slug token lang unit content body",
    "int": "n i j k count size width height length limit index start stop end step depth level year month day "
           "hours minutes seconds page port base num number offset max_length qty quantity age",
    "float": "price amount total rate ratio weight score temperature percent tax discount balance",
    "list": "items values xs seq sequence lst data rows lines words numbers nums args elements tokens iterable",
    "bool": "strict verbose reverse force recursive",
}  # fmt: skip
NAMES = {word: (kind, ANY) if kind == "list" else (kind,) for kind, words in NAMES.items() for word in words.split()}


class Pool:
    """Numbers and strings written in the code. Limits and special cases are usually among them."""

    def __init__(self, *nodes):
        ints, floats, strings = [], [], []
        for node in (n for root in nodes for n in ast.walk(root)):
            if not isinstance(node, ast.Constant):
                continue
            value = node.value
            if type(value) is int and abs(value) < 10**12:
                ints += [value, value - 1, value + 1, -value]
            elif type(value) is float:
                floats += [value, value * 1.01, value * 0.99, -value]
            elif type(value) is str and len(value) < 200:
                strings += [value, value.lower(), value.upper()]
                strings += [w for w in re.split(r"[^\w]+", value) if w][:12]
                strings += [c for c in sorted(set(value)) if not c.isalnum()]
        self.ints = _unique(ints)
        self.floats = _unique(floats + [float(i) for i in ints])
        self.strings = _unique(s for s in strings if s)


class Guesser:
    def __init__(self, module: Module, pool: Pool, rng: random.Random):
        self.module, self.pool, self.rng = module, pool, rng

    # ---------- types ----------

    def type_of(self, param: Param, body=None):
        if param.annotation is not None:
            return self.read(param.annotation)
        if param.default is not None and not (isinstance(param.default, ast.Constant) and param.default.value is None):
            return self._from_default(param.default)
        guess = self._from_use(param.name, body) if body is not None else ANY
        return ("union", guess, ("none",)) if param.default is not None else guess

    def read(self, node, depth=0):
        """Turn a type hint into a small tuple, such as ("list", ("int",))."""
        if depth > 6:
            return ANY
        if isinstance(node, ast.Constant):
            if node.value is None:
                return ("none",)
            if isinstance(node.value, str):
                try:
                    return self.read(ast.parse(node.value, mode="eval").body, depth + 1)
                except SyntaxError:
                    return ANY
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return ("union", self.read(node.left, depth + 1), self.read(node.right, depth + 1))
        if isinstance(node, ast.Subscript):
            name = getattr(node.value, "attr", getattr(node.value, "id", ""))
            parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if name == "Literal":
                return ("pick", [p.value for p in parts if isinstance(p, ast.Constant)])
            inner = [ANY if isinstance(p, ast.Constant) and p.value is ... else self.read(p, depth + 1) for p in parts]
            if name == "Optional":
                return ("union", inner[0], ("none",))
            if name == "Union":
                return ("union", *inner)
            if name in ("Annotated", "Final", "Required", "NotRequired", "Awaitable"):
                return inner[0]
            if name in LISTS:
                return ("list", inner[0])
            if name in SETS:
                return ("set", inner[0])
            if name in DICTS:
                return ("dict", inner[0], inner[1] if len(inner) > 1 else ("int",))
            if name in ("tuple", "Tuple"):
                if len(parts) == 2 and isinstance(parts[1], ast.Constant) and parts[1].value is ...:
                    return ("tuple*", inner[0])
                return ("tuple", *inner)
            return ANY
        name = getattr(node, "attr", getattr(node, "id", ""))
        if name in SIMPLE:
            return (SIMPLE[name],)
        if name in self.module.classes:
            return ("class", name)
        if name in LISTS:
            return ("list", ANY)
        if name in SETS:
            return ("set", ("str",))
        if name in DICTS:
            return ("dict", ("str",), ANY)
        if name in ("tuple", "Tuple"):
            return ("tuple*", ANY)
        if name in self.module.aliases:
            return self.read(self.module.aliases[name], depth + 1)
        return ANY

    def _from_default(self, node):
        try:
            value = ast.literal_eval(node)
        except (ValueError, TypeError, SyntaxError):
            return ANY
        name = type(value).__name__
        if name in ("list", "set"):
            return (name, ANY)
        if name == "dict":
            return ("dict", ("str",), ANY)
        if name == "tuple":
            return ("tuple*", ANY)
        return (name,) if name in ("int", "float", "str", "bool", "bytes") else ANY

    def _from_use(self, name, body):
        """Look at what the code does with a value that has no type hint."""
        votes = {}

        def vote(kind, weight=1):
            votes[kind] = votes.get(kind, 0) + weight

        if name.strip("_") in NAMES:
            vote(NAMES[name.strip("_")], 1.6)

        def is_it(node):
            return isinstance(node, ast.Name) and node.id == name

        for node in ast.walk(body):
            if isinstance(node, ast.Attribute) and is_it(node.value):
                if node.attr in STRING_METHODS:
                    vote(("str",), 3)
                elif node.attr in ("items", "keys", "values", "get", "setdefault"):
                    vote(("dict", ("str",), ANY), 3)
                elif node.attr in ("append", "extend", "sort", "pop", "insert"):
                    vote(("list", ANY), 3)
            elif isinstance(node, ast.Subscript) and is_it(node.value):
                if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                    vote(("dict", ("str",), ANY), 3)
                else:
                    vote(("list", ANY))
            elif isinstance(node, (ast.For, ast.comprehension)) and is_it(node.iter):
                vote(("list", ANY))
                vote(("str",), 0.5)
            elif isinstance(node, ast.Compare) and any(map(is_it, [node.left, *node.comparators])):
                for other in (node.left, *node.comparators):
                    if isinstance(other, ast.Constant) and type(other.value) in (int, float, str):
                        vote((type(other.value).__name__,), 2)
            elif isinstance(node, ast.BinOp) and (is_it(node.left) or is_it(node.right)):
                other = node.right if is_it(node.left) else node.left
                if isinstance(node.op, ast.Mod) and is_it(node.left) or not isinstance(node.op, (ast.Add, ast.Mult)):
                    vote(("float",))
                    vote(("int",), 1.5)
                elif isinstance(other, ast.Constant) and type(other.value) in (int, float, str):
                    vote((type(other.value).__name__,), 2)
                else:
                    vote(("int",), 0.7)
            elif isinstance(node, ast.Call) and any(map(is_it, node.args)):
                called = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if called in ("int", "float", "abs", "round", "range", "sqrt", "floor", "ceil"):
                    vote(("float",) if called in ("round", "sqrt", "floor", "ceil") else ("int",))
                elif called in ("sorted", "sum", "min", "max", "enumerate", "any", "all"):
                    vote(("list", ("int",)))
                elif called in ("len",):
                    vote(("str",))
                    vote(("list", ANY), 0.9)
                elif called in ("sub", "match", "search", "findall", "split", "fullmatch", "loads"):
                    vote(("str",), 2)
        if not votes:
            return ANY
        ranked = sorted(votes, key=votes.get, reverse=True)
        return ranked[0] if len(ranked) == 1 else ("mostly", *ranked[:3])

    # ---------- values ----------

    def make(self, kind, depth=0):
        rng, pool = self.rng, self.pool
        head = kind[0]
        if head == "int":
            if pool.ints and rng.random() < 0.5:
                return rng.choice(pool.ints)
            return rng.choice(INTS) if rng.random() < 0.7 else rng.randint(-50, 200)
        if head == "float":
            if pool.floats and rng.random() < 0.5:
                return rng.choice(pool.floats)
            return rng.choice(FLOATS) if rng.random() < 0.7 else round(rng.uniform(-50, 200), 2)
        if head == "str":
            if pool.strings and rng.random() < 0.55:
                parts = [rng.choice(pool.strings if rng.random() < 0.7 else STRINGS) for _ in range(rng.randint(1, 3))]
                return rng.choice(["", "", " "]).join(parts)
            return rng.choice(STRINGS)
        if head == "bool":
            return rng.random() < 0.5
        if head == "bytes":
            return self.make(("str",)).encode()
        if head == "none":
            return None
        if head == "pick":
            return rng.choice(kind[1]) if kind[1] else None
        if head == "union":
            return self.make(rng.choice(kind[1:]), depth)
        if head == "mostly":
            return self.make(kind[1] if rng.random() < 0.7 else rng.choice(kind[2:]), depth)
        if head in ("list", "set", "tuple*"):
            size = rng.choice([0, 1, 1, 2, 3, 5]) if depth < 3 else 0
            element = kind[1]
            if element == ANY:  # a mixed list rarely makes sense, so settle on one type
                element = rng.choice([("int",), ("str",), ("int",), ("float",), ANY])
            items = [self.make(element, depth + 1) for _ in range(size)]
            if items and rng.random() < 0.3:
                items.append(rng.choice(items))
            if head == "set":
                return {i for i in items if _hashable(i)}
            return items if head == "list" else tuple(items)
        if head == "tuple":
            return tuple(self.make(k, depth + 1) for k in kind[1:])
        if head == "dict":
            size = rng.choice([0, 1, 2, 3]) if depth < 3 else 0
            pairs = [(self.make(kind[1], depth + 1), self.make(kind[2], depth + 1)) for _ in range(size)]
            return {k: v for k, v in pairs if _hashable(k)}
        if head == "class":
            return self.make_object(kind[1], depth + 1)
        return self.make(rng.choice([("int",), ("str",), ("float",), ("bool",), ("none",), ("list", ("int",)),
                                     ("list", ("str",)), ("dict", ("str",), ("int",))]), depth + 1)  # fmt: skip

    def make_object(self, name, depth=0):
        info = self.module.classes[name]
        if info.members:
            return Member(name, self.rng.choice(info.members))
        if depth > 4:
            return Make(name, {})
        return Make(name, {p.name: self.make(self.type_of(p), depth + 1) for p in info.params
                           if p.kind in ("normal", "keyword") and (p.required or self.rng.random() < 0.5)})

    # ---------- small changes to an input that already did something new ----------

    def nudge(self, value, depth=0):
        rng, pool = self.rng, self.pool
        kind = type(value)
        if kind is bool:
            return not value
        if kind is int:
            return rng.choice([value + 1, value - 1, -value, value * 2, value // 2, rng.choice(pool.ints or INTS)])
        if kind is float:
            return rng.choice([value + 1, value / 2, -value, float(round(value)), rng.choice(pool.floats or FLOATS)])
        if kind is str:
            at = rng.randint(0, len(value))
            bit = rng.choice(pool.strings or STRINGS) if rng.random() < 0.6 else rng.choice(STRINGS)
            return rng.choice([value[:at] + bit + value[at:], value[:at] + value[at + 1:], value + value,
                               value[:at], value[at:], value.upper(), value.lower(), bit])[:300]  # fmt: skip
        if kind is bytes:
            return self.nudge(value.decode("latin-1"), depth).encode("utf-8")
        if kind in (list, tuple, set):
            items = sorted(value, key=repr) if kind is set else list(value)
            if items and rng.random() < 0.6:
                at = rng.randrange(len(items))
                items[at] = self.nudge(items[at], depth + 1)
            elif items and rng.random() < 0.5:
                items.pop(rng.randrange(len(items)))
            elif items:
                items.insert(rng.randint(0, len(items)), rng.choice(items))
            else:
                items.append(self.make(ANY, 2))
            return {i for i in items if _hashable(i)} if kind is set else kind(items)
        if kind is dict and value:
            out = dict(value)
            key = rng.choice(list(out))
            if rng.random() < 0.7:
                out[key] = self.nudge(out[key], depth + 1)
            else:
                del out[key]
            return out
        if kind is Make and value.kwargs:
            key = rng.choice(list(value.kwargs))
            return Make(value.name, {**value.kwargs, key: self.nudge(value.kwargs[key], depth + 1)})
        if kind is Member:
            return Member(value.name, rng.choice(self.module.classes[value.name].members))
        return value


def smaller(value):
    """Simpler versions of a value, the boldest first. Used to boil an example down."""
    kind = type(value)
    if kind is bool or value is None or kind in (Member, Recorded):
        return
    if kind is int and value:
        yield from _unique([0, 1, abs(value), value // 10 * 10, value // 2, value - (1 if value > 0 else -1)])
    elif kind is float and value:
        yield from [0.0, 1.0, abs(value), float(int(value)) if abs(value) < 1e15 else 1.0, round(value, 1)]
    elif kind in (str, bytes, list, tuple) and value:
        half = len(value) // 2
        yield kind()
        if half:
            yield value[:half]
            yield value[half:]
        for i in range(min(len(value), 40)):
            yield value[:i] + value[i + 1:]
        for i in range(min(len(value), 40)):
            if kind is str and value[i] not in "a ":
                yield value[:i] + "a" + value[i + 1:]
            elif kind in (list, tuple):
                for less in smaller(value[i]):
                    yield value[:i] + kind([less]) + value[i + 1:]
    elif kind is set and value:
        for item in sorted(value, key=repr):
            yield value - {item}
    elif kind is dict:
        for key in value:
            yield {k: v for k, v in value.items() if k != key}
        for key, item in value.items():
            for less in smaller(item):
                yield {**value, key: less}
    elif kind is Make:
        for key in value.kwargs:
            yield Make(value.name, {k: v for k, v in value.kwargs.items() if k != key})
        for key, item in value.kwargs.items():
            for less in smaller(item):
                yield Make(value.name, {**value.kwargs, key: less})


def _hashable(value):
    try:
        hash(value)
    except TypeError:
        return False
    return True


def _unique(items):
    return list(dict.fromkeys(items))
