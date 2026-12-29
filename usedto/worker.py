"""Runs one version in its own process: python -m usedto.worker ROOT MODULE FILE

Keeping the versions in separate processes means that they can both be imported under their real
names, and that a crash only loses one input.
"""

from __future__ import annotations

import importlib
import os
import pickle
import select
import struct
import subprocess
import sys
import threading

from .runner import Outcome, Runner

HANG_SECONDS = 20
MEMORY = 4 * 1024**3


def _read(stream):
    size = stream.read(8)
    if len(size) < 8:
        raise EOFError
    data = stream.read(struct.unpack("<Q", size)[0])
    return pickle.loads(data)


def _write(stream, value):
    data = pickle.dumps(value)
    stream.write(struct.pack("<Q", len(data)) + data)
    stream.flush()


class Worker:
    """The parent's side. Starts the process when needed and again after a crash."""

    def __init__(self, root, module, filename, python=sys.executable, folders=()):
        self.args = (str(root), module, str(filename), *folders)
        self.python = python
        self.process = None

    def _start(self):
        # -P keeps the current folder out of the import path, so the right version is always found.
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = {**os.environ, "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1"}
        start = f"import sys; sys.path.append({here!r}); from usedto.worker import serve; serve(*sys.argv[1:])"
        self.process = subprocess.Popen([self.python, "-P", "-c", start, *self.args], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=self.args[0])
        try:
            ready = self._ask(None)
        except (EOFError, OSError):
            ready = f"{self.python} stopped, usedto needs Python 3.11 or newer"
        if ready is not True:
            self.close()
            raise ImportError(ready)

    def _ask(self, message):
        self._put(message)
        return self._get()

    def _put(self, message):
        _write(self.process.stdin, message)

    def _get(self):
        if os.name == "posix":
            if not select.select([self.process.stdout], [], [], HANG_SECONDS)[0]:
                self.process.kill()
            return _read(self.process.stdout)
        timer = threading.Timer(HANG_SECONDS, self.process.kill)
        timer.start()
        try:
            return _read(self.process.stdout)
        finally:
            timer.cancel()

    def send(self, target, batch, exact=False):
        self.waiting = (target, batch, exact)
        if self.process is None:
            self._start()
        try:
            self._put(self.waiting)
        except OSError:
            pass  # receive() finds out and starts again

    def receive(self):
        target, batch, exact = self.waiting
        try:
            return self._get()
        except (EOFError, OSError):
            self.close()
        if len(batch) == 1:
            return [Outcome("slow", shown="the process stopped")]
        out, half = [], (len(batch) + 1) // 2
        for part in (batch[:half], batch[half:]):  # find the input that did it
            self.send(target, part, exact)
            out += self.receive()
        return out

    def attempt(self, source, target, batch):
        if self.process is None:
            self._start()
        try:
            return self._ask((source, target, batch))
        except (EOFError, OSError):
            self.close()
            return None

    def close(self):
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()
            self.process = None


def _far(number):
    try:
        import fcntl

        return fcntl.fcntl(number, fcntl.F_DUPFD_CLOEXEC, 873)
    except (ImportError, OSError, ValueError):
        return os.dup(number)


def serve(root, module, filename, *folders):
    # The tested code may print, so the real pipes are moved out of its reach.
    # A made-up number can be a file number too, so they get high ones that open(3) cannot hit by chance.
    commands, answers = os.fdopen(_far(0), "rb"), os.fdopen(_far(1), "wb")
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 0)
    os.dup2(null, 1)
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    except (ImportError, ValueError, OSError):
        pass
    for folder in (os.path.join(root, "src"), root):
        if os.path.isdir(folder):
            sys.path.insert(0, folder)
    sys.path += folders  # last, so that the right version of the project itself is found first
    sys.argv = [module]  # it held our own arguments
    runner = None
    while True:
        try:
            message = _read(commands)
        except EOFError:
            return
        if message is None:
            try:
                loaded = importlib.import_module(module)
                if os.path.realpath(loaded.__file__) != os.path.realpath(filename):
                    raise ImportError(f"{module} was loaded from {loaded.__file__}")
                runner = Runner(loaded, loaded.__file__, root=root)
                _write(answers, True)
            except (Exception, SystemExit) as error:
                _write(answers, f"{type(error).__name__}: {error}")
        elif isinstance(message[0], str):
            _write(answers, runner.attempt(*message))
        else:
            target, batch, exact = message
            _write(answers, [runner.run(target, inputs, exact) for inputs in batch])
