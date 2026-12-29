"""Collects real inputs by watching the project's own tests.

`record` runs the test command with a small start-up file on the import path. That file notes the
arguments of every call to a changed function, up to a limit for each one.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import pickle
import subprocess
import sys
import tempfile
import threading

from .values import Recorded, describe, is_plain

LIMIT = 150
START = """
import sys
sys.path.append({here!r})
from usedto.record import watch
watch({plan!r}, {out!r})
"""


def record(command, root, targets, timeout=600):
    """targets: {file: {function name: parameter names}}. Returns {function name: [inputs]} per file, the exit
    code, and the folders the tests were imported from, because the inputs may use classes defined there."""
    with tempfile.TemporaryDirectory() as folder:
        here = str(pathlib.Path(__file__).resolve().parent.parent)
        plan = pathlib.Path(folder, "plan.json")
        plan.write_text(json.dumps({os.path.realpath(f): names for f, names in targets.items()}))
        pathlib.Path(folder, "sitecustomize.py").write_text(START.format(here=here, plan=str(plan), out=folder))
        path = os.pathsep.join(filter(None, [folder, os.environ.get("PYTHONPATH")]))
        done = subprocess.run(command, shell=True, cwd=root, env={**os.environ, "PYTHONPATH": path},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
        found = {}
        for file in pathlib.Path(folder).glob("calls-*.pickle"):
            with contextlib.suppress(Exception):
                for key, calls in pickle.loads(file.read_bytes()).items():
                    found.setdefault(key, []).extend(calls)
        folders = set()
        for file in pathlib.Path(folder).glob("paths-*.json"):
            folders.update(json.loads(file.read_text()))
        return ({(os.path.realpath(f), n): calls[:LIMIT] for (f, n), calls in found.items()}, done.returncode,
                sorted(folders))


def watch(plan, out):
    """Runs inside the test process."""
    import atexit

    wanted = json.loads(pathlib.Path(plan).read_text())
    calls, seen, busy = {}, {}, threading.local()
    real = {}

    def on_call(frame, event, arg):
        if event != "call" or getattr(busy, "on", False):
            return
        code = frame.f_code
        file = real.get(code.co_filename)
        if file is None:
            file = real[code.co_filename] = os.path.realpath(code.co_filename)
        names = wanted.get(file)
        if not names or code.co_qualname not in names:
            return
        key = (file, code.co_qualname)
        if len(calls.setdefault(key, [])) >= LIMIT:
            return
        busy.on = True
        try:
            local = frame.f_locals
            inputs = {n: _pack(local[n]) for n in names[code.co_qualname] if n in local}
            mark = pickle.dumps(inputs)
            if mark not in seen.setdefault(key, set()):
                seen[key].add(mark)
                calls[key].append(inputs)
        except Exception:  # some objects cannot be copied, and then this call is simply not used
            pass
        finally:
            busy.on = False

    def save():
        sys.setprofile(None)
        if any(calls.values()):
            pathlib.Path(out, f"calls-{os.getpid()}.pickle").write_bytes(pickle.dumps(calls))
            near = [p for p in sys.path if os.path.realpath(p or ".").startswith(os.path.realpath("."))]
            pathlib.Path(out, f"paths-{os.getpid()}.json").write_text(json.dumps([os.path.realpath(p or ".") for p in near]))

    atexit.register(save)
    threading.setprofile(on_call)
    sys.setprofile(on_call)


def _pack(value):
    if is_plain(value) and len(repr(value)) < 5000:
        return pickle.loads(pickle.dumps(value))
    data = pickle.dumps(value)
    if len(data) > 100_000:
        raise ValueError("too big to keep")
    return Recorded(data, describe(value, exact=True)[:300])
