"""Inputs that can be sent to both versions, and a stable way to write results down."""

from __future__ import annotations

import asyncio
import atexit
import enum
import hashlib
import importlib
import inspect
import io
import itertools
import os
import pathlib
import pickle
import re
import shutil
import tempfile
import types
from collections.abc import Iterator
from dataclasses import dataclass, field

ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")
def a_file(content=""):
    """The path of a file with this content. The same content always gives the same path."""
    data = content if isinstance(content, bytes) else content.encode("utf-8", "replace")
    path = os.path.join(FILES, hashlib.sha256(data).hexdigest()[:12] + ".txt")
    if path not in made:
        with open(path, "wb") as file:
            file.write(data)
        made[path] = data
    return path


def written() -> str:
    """What a call did to the made-up files, in words. Then the folder is emptied for the next call."""
    said = []
    for folder, _, names in sorted(os.walk(FILES)):
        said += [f"a new folder {os.path.relpath(folder, FILES)!r}"] if folder != FILES else []
        for name in sorted(names):
            path = os.path.join(folder, name)
            with open(path, "rb") as file:
                data = file.read(20_000)
            if made.get(path) != data:
                which = "the file" if path in made else f"a new file {os.path.relpath(path, FILES)!r}"
                said.append(f"{which} with {data.decode('utf-8', 'backslashreplace')!r}")
    said += ["the file deleted" for path in made if not os.path.exists(path)]
    forget()
    return ", ".join(said)


def forget():
    for name in os.listdir(FILES):
        path = os.path.join(FILES, name)
        shutil.rmtree(path, True) if os.path.isdir(path) else os.remove(path)
    made.clear()


def _folder():
    """Every process has its own. The command keeps them all in one place, so that they are cleaned up."""
    folder = tempfile.mkdtemp(prefix="usedto-files-", dir=os.environ.get("USEDTO_FILES"))
    atexit.register(shutil.rmtree, folder, True)
    return os.path.realpath(folder)


made: dict[str, bytes] = {}
FILES = _folder()
TOOLS = {"a_file": a_file, "Path": pathlib.Path, "io": io, "re": re, "SimpleNamespace": types.SimpleNamespace}
# Stored hashes and results, and docstrings: how an object remembers things, not what it is.
ASIDE = re.compile(r"_\w*cache\w*|_+(cached_)?hash|__\w+__")
PLAIN = (int, float, str, bytes, bool, type(None), complex)
SHOWN_WHOLE = (dict, list, tuple, set, frozenset, enum.Enum, Iterator, BaseException, io.StringIO, io.BytesIO)


class Gone(Exception):
    """The class of a made-up input is not in this version."""


@dataclass
class Make:
    """An object to be built separately in each version: Make("Order", {"qty": 2}) means Order(qty=2)."""

    name: str
    kwargs: dict = field(default_factory=dict)
    calls: tuple = ()  # (method, arguments) pairs, to be called right after building it
    home: str = ""  # the import name of the file it is defined in, if that is not the compared file


@dataclass
class Member:
    """An enum member, looked up separately in each version."""

    name: str
    member: str
    home: str = ""


@dataclass
class Recorded:
    """A real object seen while the tests ran. It is unpacked inside each version."""

    data: bytes
    text: str


@dataclass
class Special:
    """Something that has no literal: a file in memory, a regular expression match, a small function."""

    code: str  # Python that makes it, using only io, re and types
    parts: tuple = ()  # inputs put into the {} places of the code


def is_plain(value, depth=0):
    if type(value) in PLAIN:
        return True
    if depth > 8:
        return False
    if type(value) in (list, tuple, set, frozenset):
        return all(is_plain(v, depth + 1) for v in value)
    if type(value) is dict:
        return all(is_plain(v, depth + 1) for pair in value.items() for v in pair)
    return False


def build(value, module):
    """Turn an input into real objects. Containers are copied, so a call cannot spoil the next one."""
    kind = type(value)
    if kind is Recorded:
        return pickle.loads(value.data)
    if kind is Member:
        return getattr(_look_up(value, module), value.member)
    if kind is Special:
        parts = {f"_{i}": build(part, module) for i, part in enumerate(value.parts)}
        return eval(value.code.format(*parts), {**TOOLS, **parts})  # noqa: S307 - the code comes from guess.py
    if kind is Make:
        made = _look_up(value, module)(**{k: build(v, module) for k, v in value.kwargs.items()})
        for method, kwargs in value.calls:
            getattr(made, method)(**{k: build(v, module) for k, v in kwargs.items()})
        return made
    if kind in (list, tuple, set, frozenset):
        return kind(build(v, module) for v in value)
    if kind is dict:
        return {build(k, module): build(v, module) for k, v in value.items()}
    return value


def _look_up(value, module):
    found = importlib.import_module(value.home) if value.home else module
    for part in value.name.split("."):
        if not hasattr(found, part):
            raise Gone(value.name)
        found = getattr(found, part)
    return found


def show(value) -> str:
    """How an input is written in a report."""
    kind = type(value)
    if kind is Recorded:
        return value.text
    if kind is Member:
        return f"{value.name}.{value.member}"
    if kind is Special:
        return value.code.format(*map(show, value.parts))
    if kind is Make:
        return f"{value.name}({', '.join(f'{k}={show(v)}' for k, v in value.kwargs.items())})"
    if kind is list:
        return f"[{', '.join(map(show, value))}]"
    if kind is tuple:
        return f"({', '.join(map(show, value))}{',' if len(value) == 1 else ''})"
    if kind is dict:
        return f"{{{', '.join(f'{show(k)}: {show(v)}' for k, v in value.items())}}}"
    return repr(value)


def describe(value, exact=False, depth=0, seen=()) -> str:
    """Write a result as text.

    With exact=False this is what gets compared: sets and dicts are sorted, floats keep twelve digits
    and memory addresses are removed, so two equal results always give the same text.
    With exact=True it is what people read.
    """
    if depth > 12 or id(value) in seen:
        return "..."
    seen = (*seen, id(value))

    def inner(v):
        return describe(v, exact, depth + 1, seen)

    kind = type(value)
    if kind is float:
        return repr(value) if exact else repr(float(f"{value:.12g}"))
    if kind in PLAIN:
        return repr(value)
    if isinstance(value, enum.Enum):
        return f"{kind.__name__}.{value.name}"
    if kind in (io.StringIO, io.BytesIO):
        return f"{kind.__name__}({value.getvalue()!r})" if not value.closed else f"closed {kind.__name__}"
    if kind is re.Match:
        return f"match({value.group()!r}, {value.groups()!r})"
    if inspect.iscoroutine(value):
        return inner(asyncio.run(value))
    if isinstance(value, dict):
        pairs = [f"{inner(k)}: {inner(v)}" for k, v in value.items()]
        text = f"{{{', '.join(pairs if exact else sorted(pairs))}}}"
        return text if kind is dict else f"{kind.__name__}({text})"
    if isinstance(value, (set, frozenset)):
        items = sorted(map(inner, value))
        return f"{{{', '.join(items)}}}" if kind is set and items else f"{kind.__name__}({', '.join(items)})"
    if isinstance(value, tuple) and hasattr(kind, "_fields"):
        return f"{kind.__name__}({', '.join(f'{f}={inner(v)}' for f, v in zip(kind._fields, value))})"
    if kind is list:
        return f"[{', '.join(map(inner, value))}]"
    if kind is tuple:
        return f"({', '.join(map(inner, value))}{',' if len(value) == 1 else ''})"
    if isinstance(value, Iterator):
        items = list(itertools.islice(value, 101))
        more = ", ..." if len(items) > 100 else ""
        return f"iterator[{', '.join(map(inner, items[:100]))}{more}]"
    if inspect.isroutine(value) or inspect.isclass(value) or inspect.ismodule(value):
        return f"<{getattr(value, '__name__', kind.__name__)}>"
    if isinstance(value, BaseException):
        return f"{kind.__name__}({', '.join(map(inner, value.args))})"
    state = _state(value)
    if state is not None and not exact:
        public = [f"{k}={inner(v)}" for k, v in sorted(state.items()) if not k.startswith("_")]
        private = [f"\x02{kind.__name__}.{k}\x01, {k}={inner(v)}\x03" for k, v in sorted(state.items())
                   if k.startswith("_") and not ASIDE.fullmatch(k)]
        return f"{kind.__name__}({', '.join(public)}{''.join(private)})"
    if state is not None:
        return f"{kind.__name__}({', '.join(f'{k}={inner(v)}' for k, v in state.items() if not ASIDE.fullmatch(k))})"
    return ADDRESS.sub("", repr(value))


def private(text) -> set:
    """The private attributes mentioned in a compared text, as Class.name."""
    return set(re.findall(r"\x02([^\x01]*)\x01", text)) if "\x02" in text else set()


def without(text, names) -> str:
    """A compared text without some private attributes and everything inside them."""
    if not names:
        return text
    kept, skipping = [], 0
    for part in re.split(r"(\x02[^\x01]*\x01|\x03)", text):
        if skipping:
            skipping += part.startswith("\x02") - (part == "\x03")
        elif part.startswith("\x02") and part[1:-1] in names:
            skipping = 1
        else:
            kept.append(part)
    return "".join(kept)


def readable(text) -> str:
    """A compared text without the marks around private attributes."""
    if "\x02" not in text:
        return text
    return re.sub(r"\x02[^\x01]*\x01|\x03", "", re.sub(r"(^|\()\x02[^\x01]*\x01, ", r"\1", text))


def attributes(value) -> dict:
    """What there is to see in an object, attribute by attribute. Anything else has just one part, with no name."""
    state = _state(value) if type(value) not in PLAIN and not isinstance(value, SHOWN_WHOLE) else None
    if state is None:
        return {"": describe(value)}
    return {k: (type(value).__name__, describe(v, depth=1, seen=(id(value),))) for k, v in state.items()
            if not ASIDE.fullmatch(k)}


def _state(value):
    """The attributes of an ordinary Python object. None for types written in C, whose repr says more."""
    slots = [s for c in type(value).__mro__ for s in _slots(c)]
    if not hasattr(value, "__dict__") and not slots:
        return None
    if type(value).__module__ in ("decimal", "datetime", "fractions", "pathlib", "re", "uuid", "ipaddress"):
        return None
    state = {s: getattr(value, s) for s in slots if hasattr(value, s) and not s.startswith("__")}
    state.update(getattr(value, "__dict__", {}))
    return state


def _slots(cls):
    slots = cls.__dict__.get("__slots__", ())
    return (slots,) if isinstance(slots, str) else tuple(slots)
