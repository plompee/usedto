"""Compares two pieces of source code in one process. This is what the web page runs."""

from __future__ import annotations

import sys
import types
from dataclasses import asdict

from .explore import explore
from .guard import Guard
from .runner import Lines, Runner
from .source import Module, compare


class Local:
    """One version, loaded from a string."""

    def __init__(self, source: str, label: str, shared: tuple):
        self.module = types.ModuleType(label)
        sys.modules[label] = self.module  # dataclasses look their module up by name
        filename = f"<{label}>"
        exec(compile(source, filename, "exec"), self.module.__dict__)
        self.runner = Runner(self.module, filename, *shared)

    def send(self, target, batch, exact=False):
        self.answer = [self.runner.run(target, inputs, exact) for inputs in batch]

    def receive(self):
        return self.answer

    def attempt(self, source, target, batch):
        return self.runner.attempt(source, target, batch)


_shared = None  # hooks into Python can only be installed, not removed


def compare_sources(old_source: str, new_source: str, seconds: float = 2.0) -> dict:
    """The differences in behaviour, as plain data."""
    global _shared
    _shared = _shared or (Guard(), Lines())
    try:
        old_module, new_module = Module(old_source), Module(new_source)
        old, new = Local(old_source, "old", _shared), Local(new_source, "new", _shared)
    except Exception as error:
        return {"error": f"{type(error).__name__}: {error}"}
    changes, added, removed = compare(old_module, new_module)
    results = [explore(c, old_module, new_module, old, new, seconds=seconds) for c in changes]
    out = []
    for r in results:
        for e in r.examples:
            e.inputs = {}
        out.append(asdict(r))
    return {"results": out, "added": added, "removed": removed}
