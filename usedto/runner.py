"""Runs one version of the code: one input in, one written-down outcome out."""

from __future__ import annotations

import contextlib
import io
import random
import signal
import sys
import threading
from dataclasses import dataclass, field

from .guard import Guard, OutsideWorld
from .values import build, describe

MAX_LINES = 100_000  # lines of the tested file one call may run
MAX_SECONDS = 0.5


class TooSlow(BaseException):
    pass


@dataclass
class Target:
    """One function, method, property or class, by its dotted name inside the module."""

    name: str
    kind: str = "function"  # function, method, classmethod, staticmethod, property, class
    variadic: tuple = ()  # the names of *args and **kwargs
    positional: tuple = ()  # positional-only names, in order


@dataclass
class Outcome:
    kind: str  # return, raise, refused, slow, unbuilt
    text: str = ""  # what is compared
    shown: str = ""  # what is printed
    error: str = ""  # exception type
    printed: str = ""
    after: str = ""  # the arguments afterwards, if the call changed them
    lines: frozenset = field(default_factory=frozenset)

    def same_as(self, other):
        return (self.kind, self.text, self.error, self.printed, self.after) == (
            other.kind, other.text, other.error, other.printed, other.after)  # fmt: skip


class Runner:
    def __init__(self, module, filename, guard=None):
        self.module, self.filename = module, filename
        self.guard = guard or Guard()
        self.can_alarm = hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()
        if self.can_alarm:
            try:
                signal.signal(signal.SIGALRM, self._alarm)
            except (ValueError, OSError):
                self.can_alarm = False

    @staticmethod
    def _alarm(*_):
        raise TooSlow  # and again every tenth of a second, in case the tested code swallowed the first one

    def run(self, target: Target, inputs: dict) -> Outcome:
        lines, budget = set(), [MAX_LINES]

        def on_line(frame, event, arg):
            if event == "line":
                lines.add(frame.f_lineno)
                budget[0] -= 1
                if budget[0] < 0:
                    raise TooSlow
            return on_line

        def on_call(frame, event, arg):
            return on_line if frame.f_code.co_filename == self.filename else None

        random.seed(0)
        values, before = {}, {}
        printed = io.StringIO()
        previous = sys.gettrace()
        outcome = Outcome("slow")
        try:
            if self.can_alarm:
                signal.setitimer(signal.ITIMER_REAL, MAX_SECONDS, 0.1)
            with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
                try:
                    values = {k: build(v, self.module) for k, v in inputs.items()}
                    call = self._callable(target, values)
                except (Exception, SystemExit) as error:  # the made-up object could not be built, so there is nothing to test
                    return Outcome("unbuilt", error=type(error).__name__, shown=f"{type(error).__name__}: {error}")
                before = {k: describe(v) for k, v in values.items() if _can_change(v)}
                self.guard.on, self.guard.hit = True, None
                sys.settrace(on_call)
                result = call()
                text = describe(result)  # generators and coroutines do their work here
                sys.settrace(previous)
                outcome = Outcome("return", text, describe(result, exact=True) if text[:9] != "iterator[" else text)
                if target.kind != "class" and result is None:
                    outcome.shown = "None"
        except (OutsideWorld, TooSlow) as stop:
            outcome = Outcome("slow" if isinstance(stop, TooSlow) else "refused", shown=str(stop))
        except (Exception, SystemExit) as error:
            sys.settrace(previous)
            text = describe(error)
            message = str(error)
            name = type(error).__name__
            outcome = Outcome("raise", text, f"{name}: {message}" if message else name, name)
        finally:
            sys.settrace(previous)
            self.guard.on = False
            self._disarm()
        if self.guard.hit and outcome.kind != "slow":
            outcome = Outcome("refused", shown=self.guard.hit)
        if outcome.kind in ("return", "raise"):
            outcome.printed = printed.getvalue()[:2000]
            outcome.after = self._after(values, before)
        outcome.lines = frozenset(lines)
        return outcome

    def _disarm(self):
        while self.can_alarm:
            try:
                signal.setitimer(signal.ITIMER_REAL, 0)
                return
            except TooSlow:  # it went off at the last moment
                pass

    def _after(self, values, before):
        """What the call did to its arguments."""
        try:
            if self.can_alarm:
                signal.setitimer(signal.ITIMER_REAL, MAX_SECONDS, 0.1)
            after = {k: describe(values[k]) for k in before}
            return ", ".join(f"{k} = {v}" for k, v in after.items() if v != before[k])
        except (Exception, TooSlow):  # the call left an object that cannot be written down
            return ""
        finally:
            self._disarm()

    def _callable(self, target, values):
        owner, _, last = target.name.rpartition(".")
        holder = self.module
        for part in filter(None, owner.split(".")):
            holder = getattr(holder, part)
        if target.kind in ("method", "property"):
            holder = values["self"]
        if target.kind == "property":
            return lambda: getattr(holder, last)
        function = getattr(holder, last)
        given = {k: v for k, v in values.items() if k != "self" or target.kind not in ("method", "property")}
        args = [given.pop(name) for name in target.positional if name in given]
        for name in target.variadic:
            extra = given.pop(name, None)
            if isinstance(extra, dict):
                given.update(extra)
            elif extra:
                # Everything before *args has to be passed by position too.
                args = [*args, *given.values(), *extra]
                given = {}
        return lambda: function(*args, **given)


def _can_change(value):
    return not isinstance(value, (int, float, str, bytes, bool, type(None), frozenset))
