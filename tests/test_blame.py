"""The reason given for a difference must be the edit that caused it."""

import ast

import pytest

from usedto.blame import edits
from usedto.playground import compare_sources


def why(old, new):
    found = compare_sources(old, new, 1.0)
    return [e["why"] for r in found["results"] for e in r["examples"]]


def test_names_the_edit_that_matters_and_not_its_neighbours():
    old = "def f(n: int):\n    a = n + 1\n    b = 'x'\n    if a >= 10:\n        return b\n    return ''\n"
    new = "def f(n: int):\n    a = 1 + n\n    b = 'x' + ''\n    if a > 10:\n        return b\n    return ''\n"
    assert why(old, new) == ["`a > 10` was `a >= 10`"]


def test_two_causes_are_told_apart():
    old = "def f(n: int):\n    if n == 3:\n        return 'three'\n    if n == 8:\n        return 'eight'\n    return ''\n"
    assert sorted(why(old, old.replace("three", "3").replace("eight", "8"))) == [
        "`return '3'` was `return 'three'`", "`return '8'` was `return 'eight'`"]


def test_removed_and_added_lines():
    old = "def f(x: list[int]):\n    x = list(x)\n    x.sort()\n    return x[:3]\n"
    assert why(old, old.replace("    x.sort()\n", ""))[0] == "`x.sort()` was removed"
    assert why(old.replace("    x.sort()\n", ""), old)[0] == "`x.sort()` was added"


def test_a_changed_constant():
    code = "LIMIT = 50\ndef f(n: int):\n    return n > LIMIT\n"
    assert why(code, code.replace("50", "60")) == ["`LIMIT = 60` was `LIMIT = 50`"]


def test_no_reason_when_everything_was_rewritten():
    assert why("def f(x: str):\n    out = x.lower()\n    return out + '!'\n", "def f(x: str):\n    return x\n") == [""]


@pytest.mark.parametrize("old, new", [
    ("def f(a, b):\n    return a + b\n", "def f(a, b=2):\n    x = a\n    return x * b\n"),
    ("def f(a):\n    if a:\n        return 1\n    return 2\n", "def f(a):\n    return 1 if a else 2\n"),
    ("def f(a):\n    for i in a:\n        print(i)\n        yield i\n", "def f(a):\n    for j in a:\n        yield j\n"),
])  # fmt: skip
def test_every_edit_can_be_undone(old, new):
    old_node = ast.parse(old).body[0]
    for edit in edits(old_node, ast.parse(new).body[0]):
        tree = ast.parse(new)
        edit.undo(tree.body[0])
        ast.parse(ast.unparse(tree))


def test_a_shared_cause_is_only_probable():
    old = "def f(total: float, code: str = ''):\n    if code == 'HALF':\n        total = total / 2\n    return max(total, 0)\n"
    new = "def f(total: float, code: str = ''):\n    share = 0.5 if code == 'HALF' else 1\n    return total * share\n"
    # Undoing this edit alone also loses the discount, so it is not the whole story.
    assert "`total * share` was `max(total, 0)` (probably)" in why(old, new)
