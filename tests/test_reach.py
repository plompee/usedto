"""Mistakes that can only be seen with less ordinary inputs, or from further away."""

import pytest

from usedto.playground import compare_sources


def look(old, new, name, seconds=4):
    results = compare_sources(old, new, seconds)["results"]
    return next(r for r in results if r["name"] == name)


CASES = {
    "a file": ("def f(source):\n    return [line.strip() for line in source.readlines()]", "strip()", "rstrip()"),
    "a match": ("import re\ndef f(m):\n    return m.group(1) + '!'\ndef g(s):\n    return re.sub('<(.*?)>', f, s)",
                "group(1)", "group(0)"),
    "a function": ("def f(x, change):\n    return [change(i) for i in range(x)]", "range(x)", "range(x + 1)"),
    "an unknown object": ("def f(order):\n    return order.price * order.count if order.count > 3 else 0", "> 3", ">= 3"),
    "a path to a file": ("def f(file):\n    with open(file) as lines:\n        return [line.strip() for line in lines]",
                       "strip()", "rstrip()"),
    "a path object": ("from pathlib import Path\ndef f(where: Path):\n    return len(where.read_text()) > 2", "> 2", ">= 2"),
    "an object after another call": ("class Box:\n    def __init__(self):\n        self.items = []\n"
                                     "    def put(self, x: int):\n        self.items.append(x)\n"
                                     "    def f(self):\n        return self.items[-1:]", "[-1:]", "[-2:]"),
    "bytes": ("def f(raw):\n    if not isinstance(raw, bytes):\n        raise TypeError\n    return raw[:1] == b'#'",
              "raw[:1]", "raw[:2]"),
    "text in a pattern": ("import re\ndef f(s):\n    m = re.fullmatch(r'(\\d{4})-W(\\d\\d)', s)\n"
                          "    return int(m[2]) if m else None", "int(m[2])", "int(m[1])"),
    "a limit inside text": ("def f(s):\n    return s.isdigit() and int(s) > 48613", "> 48613", ">= 48613"),
}


@pytest.mark.parametrize("name", CASES)
def test_it_can_make(name):
    old, was, now = CASES[name]
    assert old.count(was) == 1
    found = look(old, old.replace(was, now), "Box.f" if "class Box" in old else "f")
    assert found["status"] == "changed", found["note"]


HARD = """
def _inner(token):
    if token.__class__.__name__ != "Token":
        raise RuntimeError("only tokens")
    return token.text[:LIMIT]

LIMIT = 3

def _make(text):
    return type("Token", (), {"text": text})()

def outer(text):
    return _inner(_make(text)) + "."
"""


def test_a_caller_is_used_when_the_function_cannot_be_called():
    found = look(HARD, HARD.replace("token.text[:LIMIT]", "token.text[1:LIMIT]"), "_inner")
    assert found["status"] == "changed"
    assert found["through"] == "outer"
    assert found["examples"][0]["call"].startswith("outer(")
    assert "`1:LIMIT` was `:LIMIT`" == found["examples"][0]["why"]


def test_a_caller_does_not_take_the_blame_for_another_change():
    new = HARD.replace("token.text[:LIMIT]", "token.text[0:LIMIT]").replace('return type("Token"', 'text += "?"\n    return type("Token"')
    assert look(HARD, new, "_inner")["status"] != "changed"
