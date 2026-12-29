"""Stops code under test from touching the outside world.

Trying thousands of made-up inputs on a function that deletes files would be a disaster, so writes,
new processes and network connections are refused while a call runs. Python reports these actions
through audit hooks, which also cover the standard library. This prevents accidents. It is not a
sandbox for hostile code.
"""

import builtins
import os
import sys

from .values import MAKING

WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
REFUSED = {
    "os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.link", "os.symlink", "os.truncate", "os.chmod",
    "os.chown", "os.utime", "os.system", "os.exec", "os.fork", "os.forkpty", "os.spawn", "os.posix_spawn",
    "os.kill", "os.killpg", "os.putenv", "os.unsetenv", "os.chdir", "os.startfile", "subprocess.Popen",
    "socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo", "socket.gethostbyname",
    "shutil.rmtree", "shutil.move", "shutil.copyfile", "sqlite3.connect", "webbrowser.open", "ctypes.dlopen",
    "signal.pthread_kill", "pty.spawn", "syslog.syslog",
}  # fmt: skip


class OutsideWorld(BaseException):
    """Not an Exception, so `except Exception` in the tested code cannot hide it."""


class Open:
    """The built-in open(), except that a made-up number is not taken for one of our own open files."""

    def __init__(self, guard, real):
        self.guard, self.real = guard, real

    def __call__(self, file, *args, **kwargs):
        if self.guard.on and isinstance(file, int):
            self.guard.stop("an open file number")
        return self.real(file, *args, **kwargs)


class Guard:
    def __init__(self):
        self.on = False
        self.hit = None
        builtins.open = Open(self, builtins.open)
        sys.addaudithook(self._hook)

    def _hook(self, event, args):
        if not self.on:
            return
        if event in REFUSED or (event == "open" and self._writes(args)):
            self.stop(event if event != "open" else "writing a file")

    def stop(self, reason):
        self.hit = reason
        self.on = False  # let the clean-up code of the tested function run
        raise OutsideWorld(reason)

    @staticmethod
    def _writes(args):
        path, mode, flags = (*args, None, None, None)[:3]
        if path == os.devnull or isinstance(path, str) and path in MAKING:
            return False
        if isinstance(mode, str):
            return any(c in mode for c in "wax+")
        return isinstance(flags, int) and bool(flags & WRITE_FLAGS)
