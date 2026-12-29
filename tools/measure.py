"""Measures usedto on Python's standard library: python tools/measure.py [--held-out | --fresh | --final]

Two questions, on code this project did not write:

1. Break one small thing in a function (a limit, an operator, a constant). Does usedto show it?
   Some breaks change nothing that can be seen, so 100% is not possible.
2. Rename the local variables, which changes nothing. Does usedto stay quiet?
"""

import argparse
import ast
import copy
import importlib
import inspect
import json
import os
import pathlib
import platform
import random
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from usedto.playground import compare_sources  # noqa: E402
from usedto.source import Module  # noqa: E402

# The first version was tuned on the first list, version 0.3 while looking at the misses in the second.
TUNED_ON = ["textwrap", "colorsys", "fnmatch", "shlex", "statistics"]
HELD_OUT = ["posixpath", "ntpath", "calendar", "heapq", "html", "base64", "urllib.parse", "difflib", "fractions",
            "ipaddress", "string", "quopri"]  # fmt: skip
# For the second set of mistakes, those of fresh_spots.
FRESH = ["configparser", "csv", "gettext", "mimetypes", "netrc", "pprint", "reprlib", "email.utils", "http.cookies",
         "urllib.robotparser", "tomllib._parser", "json.decoder", "_pydatetime", "nturl2path", "getopt", "bisect"]  # fmt: skip
# A second list of the same sort. The README says how both were used.
FINAL = ["optparse", "copy", "graphlib", "operator", "plistlib", "random", "stringprep", "uuid", "xml.sax.saxutils",
         "email.quoprimime", "email._parseaddr", "_strptime", "locale", "cmd", "tabnanny", "sched"]  # fmt: skip
SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
        ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Add, ast.FloorDiv: ast.Mult, ast.And: ast.Or,
        ast.Or: ast.And, ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}  # fmt: skip


def spots(node, fresh=False):
    """Every single change that could be made in a function."""
    if fresh:
        yield from fresh_spots(node)
        return
    for i, n in enumerate(ast.walk(node)):
        if isinstance(n, ast.Compare) and type(n.ops[0]) in SWAP:
            yield i, "compare"
        elif isinstance(n, (ast.BinOp, ast.BoolOp)) and type(n.op) in SWAP:
            yield i, "operator"
        elif isinstance(n, ast.Constant) and type(n.value) is int:
            yield i, "number"
        elif isinstance(n, ast.If):
            yield i, "condition"


def fresh_spots(node):
    """Mistakes of a different sort: something forgotten, mixed up or misspelled."""
    for i, n in enumerate(ast.walk(node)):
        body = getattr(n, "body", None)
        if isinstance(body, list):
            for j, line in enumerate(body):
                if isinstance(line, (ast.Assign, ast.AugAssign, ast.If, ast.Raise)) or (
                        isinstance(line, ast.Expr) and isinstance(line.value, ast.Call)):
                    yield (i, j), "forgotten line"
        if isinstance(n, ast.Return) and n.value is not None:
            yield i, "forgotten result"
        elif isinstance(n, ast.Call) and len(n.args) > 1 and ast.dump(n.args[0]) != ast.dump(n.args[1]):
            yield i, "swapped arguments"
        elif isinstance(n, ast.If) and n.orelse:
            yield i, "forgotten else"
        elif isinstance(n, (ast.Assign, ast.Compare)):
            values = [n.value] if isinstance(n, ast.Assign) else n.comparators
            if any(isinstance(v, ast.Constant) and isinstance(v.value, str) for v in values):
                yield i, "misspelled text"


def broken(tree, name, spot, how):
    tree = copy.deepcopy(tree)
    nodes = list(ast.walk(find(tree, name)))
    n = nodes[spot[0] if isinstance(spot, tuple) else spot]
    if how == "forgotten line":
        n.body[spot[1]] = ast.Pass()
    elif how == "forgotten result":
        n.value = None
    elif how == "swapped arguments":
        n.args[0], n.args[1] = n.args[1], n.args[0]
    elif how == "forgotten else":
        n.orelse = []
    elif how == "misspelled text":
        for v in [n.value] if isinstance(n, ast.Assign) else n.comparators:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                v.value += "x"
    elif how == "compare":
        n.ops[0] = SWAP[type(n.ops[0])]()
    elif how == "operator":
        n.op = SWAP[type(n.op)]()
    elif how == "number":
        n.value += 1
    else:
        n.test = ast.UnaryOp(ast.Not(), n.test)
    return ast.unparse(ast.fix_missing_locations(tree))


def renamed(tree, name):
    """The same function with new names for its local variables, or None if it has none."""
    tree = copy.deepcopy(tree)
    node = find(tree, name)
    params = {a.arg for a in ast.walk(node) if isinstance(a, ast.arg)}
    kept = {n for g in ast.walk(node) if isinstance(g, (ast.Global, ast.Nonlocal)) for n in g.names}
    if any(isinstance(n, (ast.FunctionDef, ast.ClassDef)) for n in ast.walk(node) if n is not node):
        return None
    local = {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} - params - kept
    if not local or any(getattr(n, "id", "") in ("locals", "vars") for n in ast.walk(node)):
        return None
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and n.id in local:
            n.id = f"renamed_{n.id}"
    return ast.unparse(tree)


def find(tree, name):
    node = tree
    for part in name.split("."):
        node = next(n for n in ast.walk(node) if getattr(n, "name", None) == part and n is not node)
    return node


def work(job):
    module, name, kind, old, new, seconds = job
    started = time.time()
    found = compare_sources(old, new, seconds)
    result = next((r for r in found.get("results", []) if r["name"] == name), None)
    if result is None:
        return None
    example = result["examples"][0] if result["examples"] else {}
    return dict(function=f"{module}.{name}", kind=kind, status=result["status"], seconds=round(time.time() - started, 2),
                note=result["note"], example=" | ".join(str(example[k])[:120] for k in ("call", "used_to", "now") if example))


def _answer(job, path):
    pathlib.Path(path).write_text(json.dumps(work(job)))


def alone(job):
    """Do one job in its own process, so that a crash or a hang costs one row and not the whole run."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "row.json")  # not a pipe: the tested code may close those
        process = get_context("spawn").Process(target=_answer, args=(job, path), daemon=True)
        process.start()
        process.join(20 + job[-1] * 6)
        process.kill()
        process.join()
        if os.path.exists(path):
            return json.loads(pathlib.Path(path).read_text())
        note = f"the measurement stopped with code {process.exitcode}"
    return dict(function=f"{job[0]}.{job[1]}", kind=job[2], status="untested", seconds=0.0, note=note, example="")


def is_python(module, name):
    """Some modules replace their Python functions with faster ones written in C, which never run ours."""
    thing = importlib.import_module(module)
    for part in name.split("."):
        thing = inspect.getattr_static(thing, part, None)
    thing = getattr(thing, "fget", None) or getattr(thing, "__func__", thing)
    return hasattr(inspect.unwrap(thing) if callable(thing) else thing, "__code__")


def jobs_for(modules, per_module, seconds, fresh=False):
    rng = random.Random(1)
    for module in modules:
        source = pathlib.Path(importlib.import_module(module).__file__).read_text()
        tree = ast.parse(source)
        old = ast.unparse(tree)
        names = [n for n, f in Module(old).functions.items() if f.kind != "class" and is_python(module, n)]
        breaks = [(n, *s) for n in names for s in spots(find(tree, n), fresh)]
        for name, spot, how in rng.sample(breaks, min(per_module, len(breaks))):
            yield module, name, how, old, broken(tree, name, spot, how), seconds
        for name in rng.sample(names, min(per_module // 2, len(names))):
            new = renamed(tree, name)
            if new:
                yield module, name, "renamed", old, new, seconds


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--held-out", action="store_true")
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--per-module", type=int, default=20)
    parser.add_argument("--seconds", type=float, default=1.0)
    parser.add_argument("--out", type=pathlib.Path)
    args = parser.parse_args()
    modules = FINAL if args.final else FRESH if args.fresh else HELD_OUT if args.held_out else TUNED_ON
    with ThreadPoolExecutor(args.jobs) as pool:
        rows = [r for r in pool.map(alone, jobs_for(modules, args.per_module, args.seconds, args.fresh or args.final)) if r]
    breaks, renames = [[r for r in rows if (r["kind"] == "renamed") is want] for want in (False, True)]
    count = {s: sum(r["status"] == s for r in breaks) for s in ("changed", "same", "untested")}
    summary = dict(python=platform.python_version(), modules=modules, seconds_per_function=args.seconds,
                   breaks=len(breaks), shown=count["changed"], no_difference_found=count["same"],
                   untested=count["untested"], renames=len(renames),
                   false_alarms=sum(r["status"] == "changed" for r in renames),
                   median_seconds=statistics.median(r["seconds"] for r in rows))
    print(json.dumps(summary, indent=1))
    if args.out:
        text = json.dumps(dict(summary=summary, rows=rows), indent=1)
        args.out.write_text(text.replace(os.getcwd(), "/project"))
    else:
        for r in rows:
            if (r["kind"] == "renamed") == (r["status"] == "changed") or r["status"] == "untested":
                print(r["function"], r["kind"], r["status"], r["note"], r["example"])


if __name__ == "__main__":
    main()
