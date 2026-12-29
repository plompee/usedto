"""The `usedto` command."""

from __future__ import annotations

import argparse
import pathlib
import sys

from . import __version__, agent, report
from .pin import as_tests
from .project import Problem, run

EXAMPLES = """examples:
  usedto                          your uncommitted changes against the last commit
  usedto main                     your working copy against main
  usedto main...my-branch         what a branch changes
  usedto --tests "pytest -q"      also use the real inputs your tests send
  usedto --write-tests tests/test_before.py
                                  keep the old behaviour as tests
  usedto agent install claude     let Claude Code see what its changes did (also: codex, cursor)
  usedto --check                  exit with code 1 if any behaviour changed (for refactors)
"""


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["agent"]:
        try:
            return agent.main(argv[1:])
        except Problem as problem:
            print(f"usedto: {problem}", file=sys.stderr)
            return 2
    parser = argparse.ArgumentParser(
        prog="usedto", description="Shows what your changed Python functions used to do, and what they do now.",
        epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    parser.add_argument("versions", nargs="?", help="a commit or branch, or two as A..B or A...B")
    parser.add_argument("-k", "--only", action="append", metavar="PATH", help="only files whose path contains this")
    parser.add_argument("--tests", metavar="COMMAND", help="run this command and reuse the inputs it sends")
    parser.add_argument("--seconds", type=float, default=10.0, help="search time per function (default: 10)")
    parser.add_argument("--python", help="the Python to run your code with (default: your virtual environment)")
    parser.add_argument("--check", action="store_true", help="exit with code 1 if any behaviour changed")
    parser.add_argument("--format", choices=["text", "markdown", "json"], default="text")
    parser.add_argument("--html", metavar="FILE", help="also write a page to this file")
    parser.add_argument("--write-tests", metavar="FILE", help="write pytest tests that hold on to the old behaviour")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    def say(text):
        if sys.stderr.isatty():
            print(f"\r\033[K{text[:78]}", end="", file=sys.stderr, flush=True)

    try:
        found = run(".", args.versions, args.only, args.tests, args.seconds, args.python, say)
    except Problem as problem:
        print(f"usedto: {problem}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    if sys.stderr.isatty():
        print("\r\033[K", end="", file=sys.stderr)
    writers = {"text": report.terminal, "markdown": report.markdown, "json": report.as_json}
    print(writers[args.format](found))
    if args.html:
        pathlib.Path(args.html).write_text(report.page(found), "utf-8")
    if args.write_tests:
        text, count, left_out = as_tests(found)
        if count:
            pathlib.Path(args.write_tests).write_text(text, "utf-8")
        said = f"{count} test{'' if count == 1 else 's'} written to {args.write_tests}" if count else "No tests written"
        print(said + (f", {left_out} example{'' if left_out == 1 else 's'} cannot be written as a test" if left_out else ""),
              file=sys.stderr)
    return 1 if args.check and any(r.status == "changed" for r in found.results) else 0
