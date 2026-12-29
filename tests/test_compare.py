"""The search itself, on small pieces of code."""

import json
import os
import pathlib
import subprocess
import sys

import pytest

from usedto.playground import compare_sources
from usedto.report import _cut_both


def results(old, new, seconds=1.0):
    found = compare_sources(old, new, seconds)
    assert "error" not in found, found
    return {r["name"]: r for r in found["results"]}


def one(old, new):
    (result,) = results(old, new).values()
    return result


def test_shows_the_value_at_a_moved_limit():
    r = one("def fee(total: float):\n    return 0 if total >= 50 else 5\n",
            "def fee(total: float):\n    return 0 if total > 50 else 5\n")
    assert r["status"] == "changed"
    assert (r["examples"][0]["call"], r["examples"][0]["used_to"], r["examples"][0]["now"]) == (
        "fee(50.0)", "return 0", "returns 5")


def test_finds_a_special_case_written_as_text():
    r = one("def f(code: str):\n    if code == 'SAVE10':\n        return 10\n    return 0\n",
            "def f(code: str):\n    if code == 'SAVE10':\n        return 1\n    return 0\n")
    assert [e["call"] for e in r["examples"]] == ["f('SAVE10')"]


def test_finds_a_difference_that_needs_two_values_together():
    old = "def f(a: int, b: int):\n    if a > 90:\n        if b == 7:\n            return 1\n    return 0\n"
    r = one(old, old.replace("return 1", "return 2"))
    assert r["examples"][0]["call"] == "f(91, 7)"


def test_separate_reasons_get_separate_examples():
    old = "def f(n: int):\n    if n == 3:\n        return 'three'\n    if n == 8:\n        return 'eight'\n    return ''\n"
    r = one(old, old.replace("three", "3").replace("eight", "8"))
    assert {e["call"] for e in r["examples"]} == {"f(3)", "f(8)"}


@pytest.mark.parametrize("old, new", [
    ("def f(a: int, b: int):\n    return a + b\n", "def f(a: int, b: int):\n    total = b + a\n    return total\n"),
    ("def f(x: list[int]):\n    return [i for i in x if i]\n", "def f(x: list[int]):\n    return list(filter(None, x))\n"),
    ("def f(x: set[str]):\n    return {i: 1 for i in x}\n", "def f(x: set[str]):\n    return dict.fromkeys(x, 1)\n"),
    ("import time\ndef f(a: int):\n    return time.time()\n", "import time\ndef f(a: int):\n    x = time.time()\n    return x\n"),
])  # fmt: skip
def test_no_false_alarm(old, new):
    assert one(old, new)["status"] == "same"


def test_comments_layout_and_docstrings_are_not_changes():
    assert results("def f(a):\n    return a\n", "def f(a):\n    '''Doc.'''\n    # note\n    return (a)\n") == {}


def test_a_changed_constant_reaches_the_functions_that_use_it():
    r = one("RATE = 0.2\ndef tax(x: int):\n    return x * RATE\n", "RATE = 0.25\ndef tax(x: int):\n    return x * RATE\n")
    assert r["why"] == "it uses RATE, which changed"
    assert r["status"] == "changed"


def test_new_error_and_changed_argument_are_differences():
    r = one("def f(x: list[int]):\n    return x[0] if x else None\n", "def f(x: list[int]):\n    return x[0]\n")
    assert r["examples"][0]["now"] == "raises IndexError: list index out of range"
    r = one("def f(x: list[int]):\n    return sorted(x)[:0]\n", "def f(x: list[int]):\n    x.sort()\n    return x[:0]\n")
    assert r["examples"][0]["used_to"] == "leave its arguments alone"


def test_a_new_required_parameter_breaks_old_calls():
    r = one("def f(a: int):\n    return a\n", "def f(a: int, b: int):\n    return a\n")
    assert "missing 1 required positional argument" in r["examples"][0]["now"]


def test_objects_methods_properties_and_enums():
    old = """
from dataclasses import dataclass
from enum import Enum
class Size(Enum):
    S = 1
    L = 2
@dataclass
class Cup:
    size: Size
    sugar: int = 0
    @property
    def price(self):
        return 3 if self.size is Size.L else 2
    def sweet(self, limit: int = 2):
        return self.sugar > limit
"""
    found = results(old, old.replace("return 3", "return 4").replace("> limit", ">= limit"))
    assert found["Cup.price"]["examples"][0]["call"] == "Cup(size=Size.L).price"
    assert found["Cup.sweet"]["status"] == "changed"


def test_an_endless_loop_is_a_difference():
    r = one("def f(n: int):\n    while n > 0:\n        n -= 1\n    return n\n",
            "def f(n: int):\n    while n != 0:\n        n -= 1\n    return 0\n")
    assert any(e["now"] == "does not finish" for e in r["examples"])


def test_broken_code_is_reported():
    assert "SyntaxError" in compare_sources("def f(:", "x = 1")["error"]


def test_the_web_page_ships_this_version(tmp_path):
    root = pathlib.Path(__file__).parent.parent
    bundle = (root / "web" / "bundle.js").read_text().removeprefix("window.USEDTO = ").rstrip(";\n")
    (tmp_path / "usedto").mkdir()
    for name, text in json.loads(bundle)["files"].items():
        assert text == (root / "usedto" / name).read_text(), "run python tools/build_web.py"
        (tmp_path / "usedto" / name).write_text(text)
    # The page only has the files in the bundle, so they must be enough.
    subprocess.run([sys.executable, "-c", "import usedto.playground"], cwd=tmp_path, check=True,
                   env={**os.environ, "PYTHONPATH": str(tmp_path)})


def test_chance_is_not_mistaken_for_a_difference():
    old = "import os\ndef f(n: int):\n    pick = os.urandom(1)[0] % 2\n    return pick\n"
    for _ in range(3):
        assert one(old, old.replace("pick", "choice"))["status"] == "same"


def test_a_change_of_type_does_not_hide_a_change_of_value():
    old = "def f(paid: float, days: int):\n    if days > 30:\n        return 0.0\n    return round(max(paid - 2, 0), 2)\n"
    r = one(old, old.replace("days > 30", "days >= 30"))
    assert r["examples"][0]["used_to"] not in ("return 0", "return 0.0")
    assert "30" in r["examples"][0]["call"]


BOX = """class Box:
    def __init__(self, size: int):
        self.size = size
        self._left = size

    def take(self, n: int):
        self._left -= n
        return self

    def left(self):
        return self._left
"""


def test_a_new_private_attribute_is_no_difference():
    new = BOX.replace("        self._left = size\n", "        self._left = size\n        self._cache = None\n").replace(
        "        self._left -= n\n", "        self._cache = n\n        self._left -= n\n")
    assert {r["name"]: r["status"] for r in compare_sources(BOX, new, 1.0)["results"]} == {"Box": "same", "Box.take": "same"}


def test_a_result_that_is_stored_for_later_is_no_difference():
    new = BOX.replace("        self._left = size\n", "        self._left = size\n        self._cache = None\n")
    newer = new.replace("        return self._left\n", "        self._cache = self._left\n        return self._cache\n")
    assert results(new, newer)["Box.left"]["status"] == "same"


def test_a_wrong_private_attribute_is_a_difference():
    found = results(BOX, BOX.replace("self._left -= n", "self._left -= n + 1"))
    assert found["Box.take"]["status"] == "changed"


def test_changed_attributes_are_named_one_by_one():
    old = "class A:\n    def __init__(self, x: int):\n        self.x = x\n        self.y = 1\n\n    def go(self):\n        self.y = 2\n"
    example = results(old, old.replace("self.y = 2", "self.y = 3"))["A.go"]["examples"][0]
    assert (example["used_to"], example["now"]) == ("leave self.y = 2", "leaves self.y = 3")


def test_an_argument_that_was_different_before_the_call_is_no_difference():
    old = ("class A:\n    def __init__(self, x: int):\n        self.x = x\n        self.word = 'old'\n\n\n"
           "def wrap(a: A):\n    result = [a]\n    return result\n")
    new = old.replace("'old'", "'new'").replace("    result = [a]\n    return result", "    return [a]")
    found = results(old, new)
    assert (found["A"]["status"], found["wrap"]["status"]) == ("changed", "same")


def test_long_results_are_cut_where_they_differ():
    a, b = _cut_both(f"return {'x' * 300}1{'y' * 300}", f"returns {'x' * 300}2{'y' * 300}")
    assert "x1y" in a and "x2y" in b and max(len(a), len(b)) <= 160


def test_a_change_that_breaks_the_constructor():
    old = ("class Rows:\n    def __init__(self, first: str):\n        self.width = len(self.names(first))\n\n"
           "    def names(self, line: str):\n        return line.split(',')\n")
    example = results(old, old.replace("return line.split(',')", "line.split(',')"))["Rows.names"]["examples"][0]
    assert example["now"].startswith("fails to be built: TypeError")


def test_a_changed_constructor_is_not_blamed_on_every_method():
    old = "class A:\n    def __init__(self, x: int):\n        self.x = x\n\n    def go(self):\n        y = self.x\n        return y\n"
    new = old.replace("        self.x = x\n", "        self.x = 1 // (x - x)\n").replace("        y = self.x\n        return y", "        return self.x")
    found = results(old, new)
    assert (found["A"]["status"], found["A.go"]["status"]) == ("changed", "untested")


def test_json_text_with_many_keys_does_not_grow_without_end():
    keys = "".join(f"    total += len(str(data.get('key{i}')))\n" for i in range(12))
    old = f"import json\n\n\ndef f(text: str):\n    data = json.loads(text)\n    total = 0\n{keys}    return total\n"
    assert one(old, old.replace("total = 0", "total = 1"))["status"] == "changed"
