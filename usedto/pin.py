"""Turns the examples into a pytest file that holds on to what the code used to do.

The tests pass on the old version and fail on the new one. After a change that was a mistake, they
show when it is fixed. After a change that was meant, delete them or correct the expected values.
"""

from __future__ import annotations

import ast
import builtins
import re

BORROWED = {"io": "import io", "re": "import re", "SimpleNamespace": "from types import SimpleNamespace",
            "Path": "from pathlib import Path"}  # fmt: skip


def as_tests(report) -> tuple[str, int, int]:
    """The file, the number of tests in it, and the number of examples that cannot be written as code."""
    imports, tests, left_out = set(), [], 0
    for file in report.files:
        for result in file.results:
            number = 0
            for example in result.examples:
                made = _test(example, file, imports)
                if made is None:
                    left_out += 1
                    continue
                number += 1
                name = re.sub(r"\W+", "_", f"{file.module}_{result.name}").strip("_").lower()
                tests.append(f"def test_{name}_{number}():\n{made}")
    if any("pytest.raises" in t for t in tests):
        imports.add("import pytest")
    head = f'"""What this code did at {report.old}. Written by usedto."""\n\n'
    return head + "\n".join(sorted(imports, key=_import_order)) + "\n\n\n" + "\n\n\n".join(tests) + "\n", len(tests), left_out


def _test(example, file, imports):
    try:
        *before, last = ast.parse(example.call).body
    except (SyntaxError, ValueError):
        return None
    if not isinstance(last, ast.Expr):
        return None
    needed, made_here = set(), {"x"} if before else set()
    for name in {n.id for part in [*before, last] for n in ast.walk(part) if isinstance(n, ast.Name)} - made_here:
        if name in BORROWED:
            needed.add(BORROWED[name])
        elif name in file.homes:
            needed.add(f"from {file.homes[name] or file.module} import {name}")
        elif not hasattr(builtins, name) and name != "a":  # `a` is the argument of the small made-up functions
            return None
    lines = [ast.unparse(part) for part in before]
    call = ast.unparse(last)
    kind, _, rest = example.used_to.partition(" ")
    if kind == "return":
        try:
            value = ast.literal_eval(rest)
        except (ValueError, SyntaxError, MemoryError):
            return None
        lines.append(f"assert {call} is {value!r}" if value is None or isinstance(value, bool) else f"assert {call} == {value!r}")
    elif kind == "raise":
        error = getattr(builtins, rest.partition(":")[0], None)
        if not isinstance(error, type) or not issubclass(error, BaseException):
            return None
        lines += [f"with pytest.raises({error.__name__}):", f"    {call}"]
    else:
        return None
    imports |= needed
    return "\n".join(f"    {line}" for line in lines)


def _import_order(line):
    own = line.startswith("from ") and line.split()[1] not in ("types", "pathlib")
    return own, line == "import pytest", line.startswith("from "), line
