"""Measures the whole command on a real project: python tools/measure_project.py PROJECT 'package/*.py'

Puts one mistake at a time in a copy of the project, commits the version before it, and runs usedto.
Without --tests all inputs are made up. With --tests "pytest -q" the project's own tests supply some.
"""

import argparse
import ast
import json
import os
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import measure  # noqa: E402

from usedto.source import Module  # noqa: E402

SKIP = shutil.ignore_patterns(".git", ".venv", "__pycache__", "node_modules")


def mistakes(project, pattern):
    for file in sorted(project.glob(pattern)):
        source = file.read_text()
        tree = ast.parse(source)
        for name, function in Module(source).functions.items():
            if function.kind != "class":
                node = measure.find(tree, name)
                for fresh in (False, True):
                    for spot, how in measure.spots(node, fresh):
                        yield file.relative_to(project), name, spot, how


def run(project, tool, options, mistake):
    path, name, spot, how = mistake
    with tempfile.TemporaryDirectory() as folder:
        copy = pathlib.Path(folder, "project")
        shutil.copytree(project, copy, ignore=SKIP)
        tree = ast.parse((copy / path).read_text())
        (copy / path).write_text(ast.unparse(tree))
        for command in (["init", "-q"], ["add", "-A", "-f"], ["commit", "-qm", "before"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *command], cwd=copy, check=True)
        (copy / path).write_text(measure.broken(tree, name, spot, how))
        done = subprocess.run([sys.executable, "-m", "usedto", "HEAD", "--format", "json", *options], cwd=copy,
                              capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(tool)})
    result = json.loads(done.stdout)["files"][0]["results"][0]
    first = result["examples"][0] if result["examples"] else {}
    example = " | ".join(str(first[k])[:120] for k in ("call", "used_to", "now", "why") if first)
    return dict(function=f"{path}: {name}", kind=how, status=result["status"], note=result["note"], example=example)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=pathlib.Path)
    parser.add_argument("pattern")
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seconds", default="3")
    parser.add_argument("--tests")
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--tool", type=pathlib.Path, default=HERE.parent, help="another version of usedto")
    parser.add_argument("--out", type=pathlib.Path)
    args = parser.parse_args()
    options = ["--seconds", args.seconds, *(["--tests", args.tests] if args.tests else [])]
    chosen = list(mistakes(args.project, args.pattern))
    chosen = random.Random(args.seed).sample(chosen, min(args.count, len(chosen)))
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(lambda m: run(args.project, args.tool.resolve(), options, m), chosen))
    print(dict(Counter(r["status"] for r in rows)))
    if args.out:
        args.out.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
