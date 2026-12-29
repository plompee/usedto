"""Makes up inputs: from type hints when there are any, otherwise from how the code uses each value."""

from __future__ import annotations

import ast
import json
import random
import re
from dataclasses import replace

from .source import Module, Param
from .values import Make, Member, Recorded, Special

INTS = [0, 1, -1, 2, 3, 5, 7, 10, 12, 60, 99, 100, 101, 255, 1000, 1024, 10**6, -7]
FLOATS = [0.0, 1.0, -1.0, 0.5, 0.1, 1.5, 2.5, 9.99, 19.99, 100.0, 1e-9, 1e9, -2.75]
STRINGS = ["", "a", "b", "ab", "A", "abc", "hello", "Hello World", " ", "  a ", "a b", "a,b", "a-b", "a_b", "0",
           "1", "-1", "3.5", "007", "a\nb", "é", "ß", "日本", "x" * 20, "a.b", "a/b", "a@b.com", "None", "true"]  # fmt: skip
# Text in common formats. Code that reads one of them gets nowhere with random letters.
FORMATS = ["http://a.b:80/c/d;e?f=g&h=i#j", "//a/b", "a=1&b=2", "a=b;c=d", "1.2.3.4", "1.2.3.4/24", "::1", "2024-02-29",
           "2024-02-29T12:30:59", "12:30", "%41%2", "+", "&amp;&#65;&#x41;", "<a b='c'>d</a>", '{"a": [1, null]}', "1e5",
           "1/3", "0x1F", "1,234.5", "~/a", "~", "$HOME/a", "${HOME}", "$a ${b}", "{0}{a!r:>5}", "%HOME%", "C:\\a\\b.c",
           "/a//b/../c.d", "../a", "a: b\r\n c\r\n", "[a]\nb = c\n", "=41=\n", "a, 'b c' \"d\"", "#a", "\\", "'", '"', ".3g",
           ">10.2f", "Mon, 01 Jan 2024 10:00:00 GMT", "a <b@c.d>", "key: value", "YWJj", "text/html; charset=utf-8"]  # fmt: skip
FUNCTIONS = ["lambda *a: a[0] if a else None", "lambda *a: 0", "lambda *a: True", "lambda *a: str(a[0]) if a else ''",
             "lambda *a: None", "lambda *a: -a[0]", "lambda *a: len(a)"]  # fmt: skip
STRING_METHODS = {"rfind", "find", "index", "rindex", "rsplit", "rpartition", "swapcase", "capitalize", "center",
                  "ljust", "rjust", "expandtabs", "isspace", "isupper", "islower", "isidentifier", "isnumeric", "split", "strip", "lower", "upper", "replace", "startswith", "endswith", "encode", "join",
                  "format", "lstrip", "rstrip", "title", "isdigit", "isalpha", "splitlines", "casefold",
                  "partition", "zfill", "removeprefix", "removesuffix", "translate"}  # fmt: skip
SIMPLE = {"int": "int", "float": "float", "str": "str", "bool": "bool", "bytes": "bytes", "None": "none",
          "Decimal": "any", "object": "any", "Any": "any", "Number": "float", "Real": "float",
          "Path": "path", "PathLike": "path", "SupportsFloat": "float", "AnyStr": "str", "Text": "str"}  # fmt: skip
LISTS = {"list", "List", "Sequence", "Iterable", "Collection", "Iterator", "MutableSequence", "Generator"}
SETS = {"set", "Set", "frozenset", "FrozenSet", "AbstractSet"}
DICTS = {"dict", "Dict", "Mapping", "MutableMapping", "defaultdict", "OrderedDict", "Counter"}
ANY = ("any",)
FALLBACK = [("str",), ("int",), ("float",), ("bytes",), ("bool",), ("none",), ("list", ("int",)), ("list", ("str",)),
            ("list", ANY), ("dict", ("str",), ANY), ("tuple*", ANY)]  # fmt: skip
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
        ints, floats, strings, patterns = [], [], [], []
        rng = random.Random(0)
        for node in (n for root in nodes for n in ast.walk(root)):
            texts = _matching(node, rng)
            strings += texts
            if texts:
                patterns.append(node.args[0].value)
            if not isinstance(node, ast.Constant):
                continue
            value = node.value
            if type(value) is int and abs(value) < 10**12:
                ints += [value, value - 1, value + 1, -value]
            elif type(value) is float:
                floats += [value, value * 1.01, value * 0.99, -value]
            elif type(value) in (str, bytes) and len(value) < 200:
                value = value.decode("latin-1") if type(value) is bytes else value
                strings += [value, value.lower(), value.upper()]
                strings += [w for w in re.split(r"[^\w]+", value) if w][:12]
                strings += [c for c in sorted(set(value)) if not c.isalnum()]
        self.keys = _unique(k for root in nodes for n in ast.walk(root) for k in _looked_up(n))[:8]
        self.json = any(_reads_json(n) for root in nodes for n in ast.walk(root))
        self.ints = _unique(ints)
        self.floats = _unique(floats + [float(i) for i in ints])
        self.patterns = [p for p in _unique(patterns) if _compiles(p)]
        # Limits also matter when a number arrives as text.
        written = [t for i in _unique(ints)[:60] if i > 9 for t in (str(i), f"{i:x}")]
        self.strings = _unique(s for s in strings + written if s)


class Guesser:
    def __init__(self, module: Module, pool: Pool, rng: random.Random):
        self.module, self.pool, self.rng = module, pool, rng
        self.in_json = False
        self.options: dict[str, dict] = {}  # for values without type hints: what they might be, and how likely
        self.steps: dict[str, list] = {}  # methods that prepare an object of a class for the real call
        self.good: dict[str, list] = {}  # objects that could be built, by class

    # ---------- types ----------

    def type_of(self, param: Param, body=None, key=None):
        default = param.default
        if param.annotation is not None:
            kind = self.read(param.annotation)
            if kind[0] != "any" and ANY not in kind:
                return kind
        elif default is not None and not (isinstance(default, ast.Constant) and default.value is None):
            kind = self._from_default(default)
            if kind != ANY and body is None:
                return kind
        else:
            kind = ANY
        if body is None:
            return NAMES.get(param.name.strip("_"), kind)
        votes = self._from_use(param.name, body)
        if kind != ANY:
            votes[kind] = votes.get(kind, 0) + 4
        if default is not None:
            votes[("none",)] = votes.get(("none",), 0) + 0.7
        for other in FALLBACK:
            votes.setdefault(other, 0.15)
        key = key or param.name
        self.options[key] = {option: [weight, 0, 0] for option, weight in votes.items()}
        return ("learn", key)

    def learn(self, kinds, inputs, built, worked):
        """Kinds of value that work become more likely than kinds that do not."""
        for name, value in inputs.items():
            if isinstance(value, Make):
                self._learn_object(value, built)
            kind = kinds.get(name, ANY)
            if kind[0] == "learn" and built:
                self._vote(kind[1], value, worked)

    def _learn_object(self, value, built):
        good = self.good.setdefault(value.name, [])
        if built and value not in good and not value.calls:
            good.append(value)
            del good[:-40]
        for name, part in value.kwargs.items():
            if f"{value.name}.{name}" in self.options:
                self._vote(f"{value.name}.{name}", part, built)

    def _vote(self, key, value, worked):
        for option, tally in self.options[key].items():
            if _fits(value, option):
                tally[1] += worked
                tally[2] += 1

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

    def _from_use(self, name, body, depth=0):
        """Look at what the code does with a value that has no type hint. Returns {kind: how likely}."""
        votes, attributes = {}, {}

        def vote(kind, weight=1):
            votes[kind] = votes.get(kind, 0) + weight

        if name.strip("_") in NAMES:
            vote(NAMES[name.strip("_")], 1.6)

        def is_it(node):
            return isinstance(node, ast.Name) and node.id == name

        called = {id(n.func) for n in ast.walk(body) if isinstance(n, ast.Call)}
        for node in ast.walk(body):
            if isinstance(node, ast.Attribute) and is_it(node.value):
                attributes[node.attr] = attributes.get(node.attr, False) or id(node) in called
            elif isinstance(node, ast.Subscript) and is_it(node.value):
                if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                    vote(("dict", ("str",), ANY), 3)
                else:
                    vote(("list", ANY))
                    vote(("str",), 0.8)
                    vote(("bytes",), 0.3)
            elif isinstance(node, (ast.For, ast.comprehension)) and is_it(node.iter):
                element = ANY
                if isinstance(node.target, ast.Name) and depth < 2:
                    inner = self._from_use(node.target.id, body, depth + 1)
                    element = max(inner, key=inner.get) if inner else ANY
                elif isinstance(node.target, ast.Tuple):
                    element = ("tuple", *[ANY] * len(node.target.elts))
                vote(("list", element), 1.5)
                vote(("str",), 0.5)
                vote(("bytes",), 0.3)
            elif isinstance(node, ast.Assign) and is_it(node.value) and isinstance(node.targets[0], ast.Tuple):
                vote(("tuple", *[ANY] * len(node.targets[0].elts)), 3)
            elif isinstance(node, ast.Compare) and any(map(is_it, [node.left, *node.comparators])):
                for other in (node.left, *node.comparators):
                    values = other.elts if isinstance(other, (ast.Tuple, ast.List, ast.Set)) else [other]
                    for v in values:
                        if isinstance(v, ast.Constant) and type(v.value) in (int, float, str, bytes):
                            vote((type(v.value).__name__,), 2)
                    if is_it(node.left) is False and isinstance(node.ops[0], (ast.In, ast.NotIn)):
                        vote(("str",), 0.7)
                        vote(("list", ANY), 0.5)
                        vote(("dict", ("str",), ANY), 0.5)
            elif isinstance(node, ast.BinOp) and (is_it(node.left) or is_it(node.right)):
                other = node.right if is_it(node.left) else node.left
                if isinstance(node.op, ast.Mod) and is_it(node.left) or not isinstance(node.op, (ast.Add, ast.Mult)):
                    vote(("float",))
                    vote(("int",), 1.5)
                elif isinstance(other, ast.Constant) and type(other.value) in (int, float, str, bytes):
                    vote((type(other.value).__name__,), 2)
                else:
                    vote(("int",), 0.7)
                    vote(("str",), 0.3)
            elif isinstance(node, ast.Call):
                called_name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if is_it(node.func):
                    vote(("function",), 5)
                if not any(map(is_it, node.args)):
                    continue
                if called_name in ("int", "float", "abs", "round", "range", "sqrt", "floor", "ceil", "chr", "divmod"):
                    vote(("float",) if called_name in ("round", "sqrt", "floor", "ceil") else ("int",))
                elif called_name in ("open", "stat", "getsize", "isfile", "exists"):
                    vote(("file",), 5)
                    vote(("str",))
                elif called_name in ("sorted", "sum", "min", "max", "enumerate", "any", "all", "reversed", "iter", "next"):
                    vote(("list", ("int",)))
                elif called_name in ("isinstance", "issubclass") and is_it(node.args[0]) and len(node.args) > 1:
                    options = node.args[1].elts if isinstance(node.args[1], ast.Tuple) else [node.args[1]]
                    for option in options:
                        if self.read(option) != ANY:
                            vote(self.read(option), 1.5)
                elif called_name == "len":
                    vote(("str",))
                    vote(("list", ANY), 0.9)
                    vote(("bytes",), 0.4)
                elif called_name in ("sub", "match", "search", "findall", "split", "fullmatch", "loads", "fspath"):
                    vote(("str",), 2)
                elif called_name in ("ord", "category", "combining", "bidirectional"):
                    vote(("character",), 4)
                elif called_name in ("Struct", "unpack", "a2b_base64", "b2a_hex", "hexlify", "memoryview", "from_bytes"):
                    vote(("bytes",), 2)
                elif depth < 2 and called_name in self.module.functions:
                    # Passed straight on: see what the next function does with it.
                    function = self.module.functions[called_name]
                    at = next(i for i, n in enumerate(node.args) if is_it(n))
                    if at < len(function.params) and function.node is not body:
                        for kind, weight in self._from_use(function.params[at].name, function.node, depth + 1).items():
                            vote(kind, weight * 0.7)
        self._from_attributes(attributes, vote, depth)
        return votes

    def _from_attributes(self, attributes, vote, depth):
        known = set(attributes)
        if known & STRING_METHODS:
            vote(("str",), 3)
            vote(("bytes",), 0.6)
        if known & {"items", "keys", "values", "get", "setdefault", "update"}:
            vote(("dict", ("str",), ANY), 3)
        if known & {"append", "extend", "sort", "pop", "insert"}:
            vote(("list", ANY), 3)
        if known & {"add", "discard", "union", "difference", "issubset"}:
            vote(("set", ANY), 3)
        if known & {"read", "readline", "readlines", "write", "writelines", "seek", "getvalue"}:
            vote(("bytes stream",), 3)
            vote(("text stream",), 3)
        if known & {"read_text", "read_bytes", "exists", "is_file", "stem", "suffix", "open"}:
            vote(("path",), 4)
        if known & {"group", "groups", "span", "groupdict", "start", "end"}:
            vote(("match",), 4)
        if known & {"finditer", "fullmatch", "sub", "subn", "search", "findall"}:
            vote(("pattern",), 3)
        if known & {"numerator", "denominator", "is_integer", "bit_length", "real", "imag"}:
            vote(("int",), 2)
            vote(("float",), 1)
        for info in self.module.classes.values():
            if known and known <= info.has:
                vote(("class", info.name), 3 if len(known) > 1 else 1.5)
        if known - STRING_METHODS and depth < 2:
            # No known type has these names, so make an object that has exactly them.
            vote(("object", tuple(sorted(attributes.items()))), 1.5)

    # ---------- values ----------

    def make(self, kind, depth=0):
        rng, pool = self.rng, self.pool
        head = kind[0]
        if head == "learn":
            tallies = self.options[kind[1]]  # how likely it looked, how often it worked, how often it was tried
            weights = [likely * (0.05 + (worked + 1) / (tried + 2)) for likely, worked, tried in tallies.values()]
            return self.make(rng.choices(list(tallies), weights)[0], depth)
        if head == "function":
            return Special(rng.choice(FUNCTIONS))
        if head == "text stream":
            return Special("io.StringIO({})", (self.make(("str",)) + rng.choice(["", "\n", "\nb\n"]),))
        if head == "bytes stream":
            return Special("io.BytesIO({})", (self.make(("bytes",)) + rng.choice([b"", b"\n", b"\nb\n"]),))
        if head in ("file", "path"):
            text = self.make(("str",)) + rng.choice(["", "\n", "\n" + self.make(("str",)) + "\n"])
            return Special("a_file({})" if head == "file" else "Path(a_file({}))", (text,))
        if head == "match":
            pattern = rng.choice(["(.*)", "(.)(.*)", *pool.patterns, *pool.patterns])
            matching = [t for t in [*pool.strings, *FORMATS, "ab"] if re.search(pattern, t)]
            return Special("re.search({}, {})", (pattern, rng.choice(matching or [""])))
        if head == "pattern":
            return Special("re.compile({})", (rng.choice(["a", ".", r"\d+", r"(\w)(\w*)", *pool.patterns]),))
        if head == "object":
            code, parts = [], []
            for name, method, *hint in kind[1]:
                code.append(f"{name}={'lambda *a, **k: ' if method else ''}{{}}")
                parts.append(self.make(hint[0] if hint else NAMES.get(name, ANY), depth + 1))
            return Special(f"SimpleNamespace({', '.join(code)})", tuple(parts))
        if head == "int":
            if pool.ints and rng.random() < 0.5:
                return rng.choice(pool.ints)
            return rng.choice(INTS) if rng.random() < 0.7 else rng.randint(-50, 200)
        if head == "float":
            if pool.floats and rng.random() < 0.5:
                return rng.choice(pool.floats)
            return rng.choice(FLOATS) if rng.random() < 0.7 else round(rng.uniform(-50, 200), 2)
        if head == "str" and pool.json and not self.in_json and rng.random() < 0.4:
            self.in_json = True  # JSON text inside JSON text would have no end
            try:
                return json.dumps(_plain(self.make(("dict", ("str",), rng.choice([ANY, ("str",), ("dict", ("str",), ANY)])), 1)))
            finally:
                self.in_json = False
        if head == "str":
            if pool.strings and rng.random() < 0.55:
                parts = [rng.choice(pool.strings if rng.random() < 0.7 else STRINGS) for _ in range(rng.randint(1, 3))]
                return rng.choice(["", "", " "]).join(parts)
            return rng.choice(STRINGS if rng.random() < 0.7 else FORMATS)
        if head == "character":
            block = rng.choice([128, 128, 256, 0x3100, 0xFFFF, 0x110000])
            return chr(rng.choice([rng.randrange(block), *[i for i in pool.ints if 0 <= i < 0x110000][:40]]))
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
            if kind[1] == ("str",) and pool.keys and depth < 5 and rng.random() < 0.5:
                # The code looks up these names, and usually needs several of them at once.
                return {k: self.make(kind[2], depth + 1) for k in pool.keys if rng.random() < 0.85}
            pairs = [(self._key(kind[1], depth), self.make(kind[2], depth + 1)) for _ in range(size)]
            return {k: v for k, v in pairs if _hashable(k)}
        if head == "class":
            return self.make_object(kind[1], depth + 1)
        return self.make(rng.choice([("int",), ("str",), ("float",), ("bool",), ("none",), ("list", ("int",)),
                                     ("list", ("str",)), ("dict", ("str",), ("int",)), ("bytes",)]), depth + 1)  # fmt: skip

    def _key(self, kind, depth):
        """Keys that the code looks up are written in the code."""
        if kind == ("str",) and self.pool.strings and self.rng.random() < 0.6:
            return self.rng.choice(self.pool.strings)
        return self.make(kind, depth + 1)

    def make_object(self, name, depth=0):
        rng = self.rng
        if self.module.classes[name].members:
            return Member(name, rng.choice(self.module.classes[name].members), self.module.classes[name].home)
        good = self.good.get(name)
        if good and rng.random() < 0.6:
            return rng.choice(good)
        name = rng.choice(self.module.concrete(name))
        info = self.module.classes[name]
        if info.abstract and info.shape:  # nothing implements it, so make something that looks right
            return self.make(("object", tuple((n, method, self.read(hint) if hint else ANY)
                                              for n, method, hint in info.shape)), depth + 1)
        if depth > 4:
            return Make(name, {}, (), info.home)
        kwargs = {}
        for p in info.params:
            if p.kind in ("normal", "keyword") and (p.required or rng.random() < 0.5):
                key = f"{name}.{p.name}"
                kind = ("learn", key) if key in self.options else self.type_of(p, info.init, key)
                kwargs[p.name] = self.make(kind, depth + 1)
        return Make(name, kwargs, (), info.home)

    def prepare(self, value, avoid):
        """Many methods only do something interesting after another one, such as load() before get()."""
        if not isinstance(value, Make) or self.rng.random() < 0.5:
            return value
        if value.name not in self.steps:
            self.steps[value.name] = self._steps(value.name, avoid)
        steps = self.steps[value.name]
        if not steps:
            return value
        calls = []
        for name, kinds in self.rng.choices(steps, k=self.rng.choice([1, 1, 2])):
            calls.append((name, {k: self.make(kind, 1) for k, (kind, needed) in kinds.items()
                                 if needed or self.rng.random() < 0.4}))
        return replace(value, calls=tuple(calls))

    def _steps(self, owner, avoid):
        family, todo = [], [owner]
        while todo:
            name = todo.pop()
            family.append(name)
            todo += [b for b in self.module.classes[name].bases if b in self.module.classes and b not in family]
        steps = []
        for name, function in self.module.functions.items():
            cls, _, last = name.rpartition(".")
            if cls not in family or function.kind != "method" or last.startswith("_") or name in avoid:
                continue
            # Methods that look at the object are often the ones that change it.
            if any(isinstance(n, ast.Attribute) and getattr(n.value, "id", "") == "self" for n in ast.walk(function.node)):
                steps.append((last, {p.name: (self.type_of(p, function.node, f"{name}.{p.name}"), p.required)
                                     for p in function.params if p.kind in ("normal", "keyword")}))
        return steps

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
        if kind is str and pool.json and value[:1] in ("{", "[") and rng.random() < 0.7:
            try:
                return json.dumps(self.nudge(json.loads(value), depth))
            except (ValueError, TypeError):
                pass
        if kind is str:
            at = rng.randint(0, len(value))
            bit = rng.choice(pool.strings or STRINGS) if rng.random() < 0.6 else rng.choice(STRINGS + FORMATS)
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
        if kind is Make and value.calls and rng.random() < 0.6:
            at = rng.randrange(len(value.calls))
            name, kwargs = value.calls[at]
            if kwargs:
                key = rng.choice(list(kwargs))
                kwargs = {**kwargs, key: self.nudge(kwargs[key], depth + 1)}
            return replace(value, calls=(*value.calls[:at], (name, kwargs), *value.calls[at + 1:]))
        if kind is Make and value.kwargs:
            key = rng.choice(list(value.kwargs))
            return replace(value, kwargs={**value.kwargs, key: self.nudge(value.kwargs[key], depth + 1)})
        if kind is Special and value.parts:
            at = rng.randrange(len(value.parts))
            changed = self.nudge(value.parts[at], depth + 1)
            if value.code.startswith("re.search") and not _matches(value.parts, at, changed):
                return value
            return Special(value.code, (*value.parts[:at], changed, *value.parts[at + 1:]))
        if kind is Special and value.code in FUNCTIONS:
            return Special(rng.choice(FUNCTIONS))
        if kind is Member:
            return replace(value, member=rng.choice(self.module.classes[value.name].members))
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
    elif kind is Special:
        for i, part in enumerate(value.parts):
            for less in smaller(part):
                if not value.code.startswith("re.search") or _matches(value.parts, i, less):
                    yield Special(value.code, (*value.parts[:i], less, *value.parts[i + 1:]))
    elif kind is Make:
        for i, (name, kwargs) in enumerate(value.calls):
            yield replace(value, calls=value.calls[:i] + value.calls[i + 1:])
            rest = [{k: v for k, v in kwargs.items() if k != key} for key in kwargs]
            rest += [{**kwargs, key: less} for key, item in kwargs.items() for less in smaller(item)]
            for less in rest:
                yield replace(value, calls=(*value.calls[:i], (name, less), *value.calls[i + 1:]))
        for key in value.kwargs:
            yield replace(value, kwargs={k: v for k, v in value.kwargs.items() if k != key})
        for key, item in value.kwargs.items():
            for less in smaller(item):
                yield replace(value, kwargs={**value.kwargs, key: less})


def _looked_up(node):
    """The key in data["key"] or data.get("key")."""
    if isinstance(node, ast.Subscript):
        key = node.slice
    elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("get", "pop") and node.args:
        key = node.args[0]
    else:
        return
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        yield key.value


def _reads_json(node):
    return (isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in ("loads", "load")
            and getattr(getattr(node.func, "value", None), "id", "json") == "json")


def _plain(value):
    """The parts of a value that JSON knows."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    return value if isinstance(value, (int, float, str, bool, type(None))) else str(value)


def _compiles(pattern):
    try:
        return bool(re.compile(pattern))
    except re.error:
        return False


def _matches(parts, at, changed):
    try:
        return re.search(*(changed if i == at else p for i, p in enumerate(parts))) is not None
    except (re.error, TypeError):
        return False


def _fits(value, kind):
    """Whether a value could have come from this kind."""
    if isinstance(value, Special):
        start = {"text stream": "io.S", "bytes stream": "io.B", "match": "re.s", "pattern": "re.c", "function": "lam", "file": "a_file", "path": "Path",
                 "object": "Simp"}  # fmt: skip
        return value.code.startswith(start.get(kind[0], "?"))
    if isinstance(value, Make):
        return kind[0] == "class"
    names = {"none": "NoneType", "character": "str", "tuple*": "tuple"}
    if type(value).__name__ != names.get(kind[0], kind[0]):
        return False
    if kind[0] == "list" and value and kind[1] != ANY:
        return _fits(value[0], kind[1])
    return True


def _matching(node, rng):
    """Texts that match a regular expression written in the code."""
    if not isinstance(node, ast.Call) or getattr(getattr(node.func, "value", None), "id", "") != "re" or not node.args:
        return []
    pattern = node.args[0]
    if not isinstance(pattern, ast.Constant) or not isinstance(pattern.value, str):
        return []
    verbose = any(getattr(n, "attr", "") in ("VERBOSE", "X") for n in ast.walk(node))
    try:
        tree = re._parser.parse(pattern.value, re.VERBOSE if verbose else 0)
        return [_write(tree, rng) for _ in range(15)]
    except (re.error, OverflowError, AttributeError, RecursionError):
        return []


def _write(tree, rng):
    out = []
    for op, arg in tree:
        op = str(op)
        if op == "LITERAL":
            out.append(chr(arg))
        elif op == "NOT_LITERAL":
            out.append(rng.choice([c for c in "ab1 " if ord(c) != arg]))
        elif op == "ANY":
            out.append(rng.choice("ab1 -"))
        elif op == "IN":
            out.append(_one_of(arg, rng))
        elif op == "BRANCH":
            out.append(_write(rng.choice(arg[1]), rng))
        elif op == "SUBPATTERN":
            out.append(_write(arg[3], rng))
        elif op in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            low, high, inner = arg
            for _ in range(rng.randint(low, min(int(high), low + 3))):
                out.append(_write(inner, rng))
        elif op == "ATOMIC_GROUP":
            out.append(_write(arg, rng))
    return "".join(out)


def _one_of(choices, rng):
    if str(choices[0][0]) == "NEGATE":
        ruled_out = {chr(a) for op, a in choices[1:] if str(op) == "LITERAL"}
        return rng.choice([c for c in "ab1 -_.X" if c not in ruled_out] or ["\u00e9"])
    op, arg = rng.choice(choices)
    if str(op) == "LITERAL":
        return chr(arg)
    if str(op) == "RANGE":
        return chr(rng.choice([arg[0], arg[1], rng.randint(*arg)]))
    return rng.choice({"CATEGORY_DIGIT": "0179", "CATEGORY_SPACE": " \t\n", "CATEGORY_WORD": "aZ_5"}.get(str(arg), "a-. "))


def _hashable(value):
    try:
        hash(value)
    except TypeError:
        return False
    return True


def _unique(items):
    return list(dict.fromkeys(items))
