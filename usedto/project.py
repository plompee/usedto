"""Works on a git repository: finds the changed files, sets up both versions and explores them."""

from __future__ import annotations

import io
import os
import pathlib
import subprocess
import sys
import tarfile
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .explore import Result, explore
from .record import record
from .source import Module, compare, import_name, import_root
from .worker import Worker


class Problem(Exception):
    """Something the person running the command can fix."""


@dataclass
class FileReport:
    path: str
    results: list[Result] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    note: str = ""
    module: str = ""  # its import name
    homes: dict[str, str] = field(default_factory=dict)  # its functions and classes, and where the borrowed ones live


@dataclass
class Report:
    old: str
    new: str
    files: list[FileReport]
    recorded: int = 0
    note: str = ""

    @property
    def results(self):
        return [r for f in self.files for r in f.results]


def git(root, *args, text=True):
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=text)
    if done.returncode:
        message = done.stderr if text else done.stderr.decode(errors="replace")
        raise Problem(message.strip() or f"git {args[0]} failed")
    return done.stdout


def is_test(path):
    parts = pathlib.PurePath(path).parts
    name = parts[-1]
    return (name.startswith("test_") or name.endswith("_test.py") or name in ("conftest.py", "setup.py")
            or any(p in ("tests", "test", "testing", "docs", "examples") for p in parts[:-1]))


def run(folder=".", spec=None, only=None, tests=None, seconds=3.0, python=None, say=lambda text: None) -> Report:
    root = pathlib.Path(git(folder, "rev-parse", "--show-toplevel").strip())
    old_ref, new_ref = _versions(root, spec)
    python = python or _python(root)
    paths = git(root, "diff", "--name-only", "--diff-filter=M", "-z", old_ref, *([new_ref] if new_ref else []), "--",
                "*.py").split("\0")
    paths = [p for p in paths if p and not is_test(p) and (not only or any(o in p for o in only))]
    report = Report(_name(root, old_ref), _name(root, new_ref) if new_ref else "your working copy", [])

    with tempfile.TemporaryDirectory(prefix="usedto-") as temp:
        old_root = _export(root, old_ref, pathlib.Path(temp, "old"))
        new_root = _export(root, new_ref, pathlib.Path(temp, "new")) if new_ref else root
        os.environ["USEDTO_FILES"] = str(pathlib.Path(temp, "files"))  # the worker processes read this
        os.mkdir(os.environ["USEDTO_FILES"])
        jobs = []
        for path in paths:
            file = FileReport(path)
            report.files.append(file)
            try:
                old, new = (_module(r, path) for r in (old_root, new_root))
            except (SyntaxError, UnicodeDecodeError, OSError) as error:
                file.note = f"could not be read: {error}"
                continue
            file.module = import_name(new_root / path, new.top)
            file.homes = {**{n: c.home for n, c in new.classes.items()}, **{n: "" for n in new.functions}}
            changes, file.added, file.removed = compare(old, new)
            jobs += [(file, path, change, old, new) for change in changes]

        recorded, folders = {}, []
        if tests and jobs:
            say(f"Running your tests to collect real inputs: {tests}")
            wanted = {}
            for _, path, change, _, _ in jobs:
                names = [p.name for p in change.old.params]
                if change.old.kind in ("method", "property"):
                    names.insert(0, "self")
                called = f"{change.name}.__init__" if change.old.kind == "class" else change.name
                wanted.setdefault(str(new_root / path), {})[called] = names
            recorded, code, folders = record(tests, new_root, wanted)
            report.recorded = sum(map(len, recorded.values()))
            if code:
                report.note = f"The test command ended with code {code}."

        def work(job):
            file, path, change, old, new = job
            called = f"{change.name}.__init__" if change.old.kind == "class" else change.name
            real = recorded.get((os.path.realpath(new_root / path), called), [])
            say(f"Comparing {change.name}")
            with lock:
                workers = idle[path].pop() if idle.get(path) else None
            workers = workers or [_worker(r, path, python, folders) for r in (old_root, new_root)]
            try:
                return explore(change, old, new, *workers, recorded=real, seconds=seconds)
            except ImportError as error:
                return Result(change.name, change.why, "untested", note=f"the file could not be imported ({error})")
            except Exception as error:  # a mistake in usedto must not cost the results of all other functions
                for worker in workers:
                    worker.close()
                workers = None
                return Result(change.name, change.why, "untested",
                              note=f"usedto itself failed here, please report it ({type(error).__name__}: {error})")
            finally:
                if workers:
                    with lock:
                        idle.setdefault(path, []).append(workers)

        # Starting Python and importing the code takes longer than many searches, so pairs of processes are reused.
        idle, lock = {}, threading.Lock()
        try:
            with ThreadPoolExecutor(max(1, min(8, (os.cpu_count() or 2) // 2))) as pool:
                for job, result in zip(jobs, pool.map(work, jobs)):
                    job[0].results.append(result)
        finally:
            del os.environ["USEDTO_FILES"]
            for worker in (w for pairs in idle.values() for pair in pairs for w in pair):
                worker.close()
    report.files = [f for f in report.files if f.results or f.added or f.removed or f.note]
    return report


def _versions(root, spec):
    if spec and ".." in spec:
        old, new = spec.replace("...", "..").split("..", 1)
        if "..." in spec:
            old = git(root, "merge-base", old, new or "HEAD").strip()
        return old or "HEAD", new or "HEAD"
    return spec or "HEAD", None


def _name(root, ref):
    short = git(root, "rev-parse", "--short", ref).strip()
    return short if ref.startswith(short) else f"{ref} ({short})"


def _export(root, ref, target):
    target.mkdir()
    with tarfile.open(fileobj=io.BytesIO(git(root, "archive", "--format=tar", ref, text=False))) as tar:
        tar.extractall(target, filter="data")
    return target


def _python(root):
    folders = [root / ".venv", root / "venv"]
    active = os.environ.get("VIRTUAL_ENV")
    if active:
        # If the active one only holds this tool, as with pre-commit, the project's own comes first.
        folders.insert(2 if os.path.realpath(active) == os.path.realpath(sys.prefix) else 0, active)
    for folder in folders:
        for name in ("bin/python", "Scripts/python.exe"):
            if (pathlib.Path(folder) / name).exists():
                return str(pathlib.Path(folder) / name)
    return None


def _module(root, path):
    file = root / path
    return Module(file.read_text("utf-8"), file, import_root(root, file))


def _worker(root, path, python, folders=()):
    file = root / path
    top = import_root(root, file)
    return Worker(top, import_name(file, top), file, python or sys.executable, folders)
