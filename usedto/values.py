"""Inputs that can be sent to both versions, and a stable way to write results down."""

from __future__ import annotations

import asyncio
import enum
import inspect
import itertools
import pickle
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")
PLAIN = (int, float, str, bytes, bool, type(None), complex)


@dataclass
class Make:
    """An object to be built separately in each version: Make("Order", {"qty": 2}) means Order(qty=2)."""

    name: str
    kwargs: dict = field(default_factory=dict)


@dataclass
class Member:
    """An enum member, looked up separately in each version."""

    name: str
    member: str


@dataclass
class Recorded:
    """A real object seen while the tests ran. It is unpacked inside each version."""

    data: bytes
    text: str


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
        return getattr(getattr(module, value.name), value.member)
    if kind is Make:
        return getattr(module, value.name)(**{k: build(v, module) for k, v in value.kwargs.items()})
    if kind in (list, tuple, set, frozenset):
        return kind(build(v, module) for v in value)
    if kind is dict:
        return {build(k, module): build(v, module) for k, v in value.items()}
    return value


def show(value) -> str:
    """How an input is written in a report."""
    kind = type(value)
    if kind is Recorded:
        return value.text
    if kind is Member:
        return f"{value.name}.{value.member}"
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
    if state is not None:
        return f"{kind.__name__}({', '.join(f'{k}={inner(v)}' for k, v in state.items())})"
    return ADDRESS.sub("", repr(value))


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
