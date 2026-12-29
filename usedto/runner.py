"""Runs one version of the code: one input in, one written-down outcome out."""

from __future__ import annotations

import io
import os
import random
import signal
import sys
import threading
import types
from dataclasses import dataclass, field

from .guard import Guard, OutsideWorld
from .values import (
    ADDRESS,
    FILES,
    attributes,
    build,
    describe,
    private,
    readable,
    without,
    written,
)

MAX_LINES = 100_000  # lines of the tested file one call may run
MAX_SECONDS = 0.5
TOOL = 4  # an id for sys.monitoring that debuggers, coverage and profilers do not use


class TooSlow(BaseException):
    pass


@dataclass
class Target:
    """One function, method, property or class, by its dotted name inside the module."""

    name: str
    kind: str = "function"  # function, method, classmethod, staticmethod, property, class
    variadic: tuple = ()  # the names of *args and **kwargs
    leading: tuple = ()  # names that can be passed by position, in order


@dataclass
class Outcome:
    kind: str  # return, raise, refused, slow, unbuilt
    text: str = ""  # what is compared
    shown: str = ""  # what is printed
    error: str = ""  # exception type
    printed: str = ""
    after: str = ""  # the arguments afterwards, if the call changed them
    lines: frozenset = field(default_factory=frozenset)
    given: dict = field(default_factory=dict)  # the objects it got, before the call

    def same_as(self, other):
        if (self.kind, self.error, self.printed) != (other.kind, other.error, other.printed):
            return False
        return (self.text, self.after) == (other.text, other.after) or _alike(self, other)


def _alike(a, b):
    """Is the difference only one that this call did not make?

    A private attribute that exists in one version only is how the code is written, not what it does. And if an
    argument was different before the call, finding that argument inside the result says nothing about the call.
    """
    names = [private("".join([o.text, o.after, *o.given.values()])) for o in (a, b)]
    if names[0] == names[1] and a.given == b.given:
        return False
    sides = []
    for one, extra in ((a, names[0] - names[1]), (b, names[1] - names[0])):
        given = {k: without(v, extra) for k, v in one.given.items()}
        sides.append((without(one.text, extra), without(one.after, extra), given))
    different = [k for k, v in sides[0][2].items() if v != sides[1][2].get(k)]
    for i, (text, after, given) in enumerate(sides):
        for name in different:
            if name in given:
                text, after = text.replace(given[name], f"<{name}>"), after.replace(given[name], f"<{name}>")
        sides[i] = text, after
    return sides[0] == sides[1]


class Lines:
    """Notes which lines of one file run. One of these is shared by all versions in a process."""

    def __init__(self):
        self.filename, self.seen, self.left = None, set(), MAX_LINES
        # Python 3.12 can report lines without slowing down everything else.
        self.fast = hasattr(sys, "monitoring") and sys.monitoring.get_tool(TOOL) is None
        if self.fast:
            monitoring = sys.monitoring
            monitoring.use_tool_id(TOOL, "usedto")
            monitoring.register_callback(TOOL, monitoring.events.LINE, self._line)

    def watch(self, filename):
        if self.fast and filename != self.filename:
            sys.monitoring.restart_events()  # lines of the other version were switched off
        self.filename = filename

    def start(self):
        self.seen, self.left = set(), MAX_LINES
        if self.fast:
            if not sys.monitoring.get_events(TOOL):
                sys.monitoring.set_events(TOOL, sys.monitoring.events.LINE)
        else:
            sys.settrace(self._trace_call)

    def stop(self):
        if not self.fast:
            sys.settrace(None)

    def _line(self, code, line):
        if code.co_filename != self.filename:
            return sys.monitoring.DISABLE  # never ask about this line again
        self.seen.add(line)
        self.left -= 1
        if self.left < 0:
            self.left = MAX_LINES
            raise TooSlow

    def _trace_call(self, frame, event, arg):
        return self._trace_line if frame.f_code.co_filename == self.filename else None

    def _trace_line(self, frame, event, arg):
        if event == "line":
            self._line(frame.f_code, frame.f_lineno)
        return self._trace_line


class Runner:
    def __init__(self, module, filename, guard=None, lines=None, root=""):
        self.module, self.filename, self.root = module, filename, root
        self.lines = lines or Lines()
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

    def run(self, target: Target, inputs: dict, exact=False) -> Outcome:
        """Make one call. With exact=True the result is also written the way people want to read it."""
        random.seed(0)
        values, given, before, after = {}, {}, {}, ""
        printed, real_out, real_err = io.StringIO(), sys.stdout, sys.stderr
        outcome = Outcome("slow")
        self.lines.watch(self.filename)
        try:
            if self.can_alarm:
                signal.setitimer(signal.ITIMER_REAL, MAX_SECONDS, 0.1)
            sys.stdout, sys.stderr = printed, io.StringIO()
            self.guard.on, self.guard.hit, self.guard.wrote = True, None, False  # building an object runs code too
            try:
                values = {k: build(v, self.module) for k, v in inputs.items()}
                call = self._callable(target, values)
                self.guard.wrote = False
                changeable = {k: v for k, v in values.items() if _can_change(v)}
                given = {k: describe(v) for k, v in changeable.items()}
                before = {k: attributes(v) for k, v in changeable.items()}
            except (Exception, SystemExit) as error:  # the made-up object could not be built, so there is nothing to test
                return Outcome("unbuilt", error=type(error).__name__, shown=f"{type(error).__name__}: {error}")
            try:
                self.lines.start()
                result = call()
                text = describe(result)  # generators and coroutines do their work here
                self.lines.stop()
                shown = describe(result, exact=True) if exact and not text.startswith("iterator[") else readable(text)
                outcome = Outcome("return", text, shown)
            except (Exception, SystemExit) as error:
                self.lines.stop()
                name, message = type(error).__name__, str(error)
                outcome = Outcome("raise", describe(error), f"{name}: {message}" if message else name, name)
            if before:
                after = self._after(values, before)
        except (OutsideWorld, TooSlow) as stop:
            outcome = Outcome("slow" if isinstance(stop, TooSlow) else "refused", shown=str(stop))
        finally:
            self._disarm()
            self.lines.stop()
            sys.stdout, sys.stderr = real_out, real_err
            self.guard.on = False
        if self.guard.hit and outcome.kind != "slow":
            outcome = Outcome("refused", shown=self.guard.hit)
        if outcome.kind in ("return", "raise"):
            outcome.printed = printed.getvalue()[:2000]
            outcome.after = after
            outcome.given = {k: v for k, v in given.items() if "=" in v and len(v) < 20_000}
        if self.guard.wrote:
            did = written()
            if outcome.kind in ("return", "raise"):
                outcome.after = ", ".join(filter(None, [outcome.after, did]))
        for part in ("text", "shown", "printed", "after"):
            setattr(outcome, part, self._same_everywhere(getattr(outcome, part)))
        outcome.given = {k: self._same_everywhere(v) for k, v in outcome.given.items()}
        outcome.lines = frozenset(self.lines.seen)
        return outcome

    def _same_everywhere(self, text):
        """Folders and memory addresses are different in each version, and that is not a change."""
        for folder in (FILES, self.root):
            if folder:
                text = text.replace(folder + os.sep, "").replace(folder, ".")
        return ADDRESS.sub(" at 0x...", text) if " at 0x" in text else text

    def attempt(self, source, target, batch):
        """Run some calls on edited source code. None if that code does not even load."""
        module = types.ModuleType(self.module.__name__)
        for name in ("__file__", "__package__", "__path__", "__spec__"):
            if hasattr(self.module, name):
                setattr(module, name, getattr(self.module, name))
        self.guard.on = True
        try:
            exec(compile(source, "<edited>", "exec"), module.__dict__)
        except (Exception, SystemExit, OutsideWorld):
            return None
        finally:
            self.guard.on = False
        edited = Runner(module, "<edited>", self.guard, self.lines, self.root)
        return [edited.run(target, inputs) for inputs in batch]

    def _disarm(self):
        while self.can_alarm:
            try:
                signal.setitimer(signal.ITIMER_REAL, 0)
                return
            except TooSlow:  # it went off at the last moment
                pass

    @staticmethod
    def _after(values, before):
        """What the call did to its arguments."""
        try:
            after = {k: attributes(values[k]) for k in before}
        except Exception:  # the call left an object that cannot be written down
            return ""
        public, private = [], []
        for name, parts in after.items():
            for part, text in parts.items():
                if text == before[name].get(part):
                    continue
                if not part:
                    public.append(f"{name} = {text}")
                elif not part.startswith("_"):
                    public.append(f"{name}.{part} = {text[1]}")
                else:
                    private.append(f"\x02{text[0]}.{part}\x01, {name}.{part} = {text[1]}\x03")
            public += [f"{name} without {part}" for part in before[name] if part not in parts]
        return ", ".join(public) + "".join(private)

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
        args = []
        for name in target.leading:
            if name not in given:
                break  # everything after a left out argument has to be passed by name
            args.append(given.pop(name))
        for name in target.variadic:
            extra = given.pop(name, None)
            if isinstance(extra, dict):
                given.update(extra)
            elif extra:
                args = [*args, *extra]
        return lambda: function(*args, **given)


def _can_change(value):
    return not isinstance(value, (int, float, str, bytes, bool, type(None), frozenset))
