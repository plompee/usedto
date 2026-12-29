"""Searches for inputs on which the two versions behave differently, then boils each one down."""

from __future__ import annotations

import ast
import random
import time
from dataclasses import dataclass, field

from .blame import blame
from .guess import Guesser, Pool, smaller
from .source import Change, Module
from .values import Make, show

BATCH = 40  # at most; slow code gets smaller batches, so the time limit holds
QUIET = 2000  # once a difference is known, stop after this many inputs in a row that did nothing new
HOPELESS = 3000  # give up after this many inputs if none of them could be used
WITNESSES = 30  # inputs with equal results, kept to check explanations
UNSUPPORTED = ("TypeError", "AttributeError", "NameError", "RecursionError")


@dataclass
class Example:
    """One difference: what goes in, what used to come out, what comes out now."""

    call: str
    used_to: str
    now: str
    why: str = ""  # the edit that caused it, if undoing that one edit brings the old result back
    real: bool = False  # the input came from the project's own tests
    inputs: dict = field(default_factory=dict, repr=False)


@dataclass
class Result:
    name: str
    why: str
    status: str  # changed, same, untested
    examples: list[Example] = field(default_factory=list)
    tried: int = 0
    reached: int = 0  # changed lines that ran
    changed_lines: int = 0
    note: str = ""


def explore(change: Change, old_module: Module, new_module: Module, old, new, recorded=(), seconds=3.0, limit=6000,
            seed=0) -> Result:
    """old and new each have send(target, inputs), and receive(), which returns one Outcome per input."""
    rng = random.Random(seed)
    function = change.old
    guesser = Guesser(old_module, _pool(change, old_module, new_module), rng)
    kinds = {p.name: guesser.type_of(p, function.node) for p in function.params}
    owner = function.name.rpartition(".")[0]
    result = Result(change.name, change.why, "same", changed_lines=len(change.old_lines) + len(change.new_lines))

    def fresh():
        inputs = {}
        if function.kind in ("method", "property"):
            inputs["self"] = guesser.make_object(owner) if owner in old_module.classes else None
        for p in function.params:
            if p.kind == "args":
                inputs[p.name] = [guesser.make(kinds[p.name], 1) for _ in range(rng.choice([0, 1, 2]))]
            elif p.kind == "kwargs":
                inputs[p.name] = {}
            elif p.required or rng.random() < 0.6:
                inputs[p.name] = guesser.make(kinds[p.name])
        return inputs

    def compare(batch, exact=False):
        # Both versions get the inputs before either is asked for its answers, so they work side by side.
        old.send(change.old.target, batch, exact)
        new.send(change.new.target, batch, exact)
        return list(zip(batch, old.receive(), new.receive()))

    def explain(inputs, wanted):
        def attempt(source):
            return new.attempt(source, change.old.target, [inputs, *(i for i, _ in agreed)])

        return blame(change, old_module, new_module, [wanted, *(o for _, o in agreed)], attempt)

    real = [dict(r) for r in recorded]
    real_ids = {id(r) for r in real}
    corpus, known, groups, agreed = [], set(), {}, []
    lines_old, lines_new = set(), set()
    usable = refused = slow = rejected = 0
    refusal = built_error = ""
    queue = real + [fresh() for _ in range(BATCH * 2)]
    ends = time.monotonic() + seconds
    size, quiet = 5, 0

    while result.tried < limit and time.monotonic() < ends:
        if quiet >= QUIET and groups or not usable and result.tried >= HOPELESS:
            break
        batch, queue = queue[:size], queue[size:]
        while len(batch) < size:
            if corpus and rng.random() < 0.6:
                base = dict(rng.choice(corpus[-30:] if rng.random() < 0.5 else corpus))
                for name in rng.sample(list(base), min(len(base), rng.choice([1, 1, 2]))):
                    base[name] = guesser.nudge(base[name])
                batch.append(base)
            else:
                batch.append(fresh())
        started = time.monotonic()
        compared = compare(batch)
        size = min(BATCH, size * 2) if time.monotonic() - started < seconds / 20 else max(1, size // 2)
        for inputs, a, b in compared:
            result.tried += 1
            quiet += 1
            if "unbuilt" in (a.kind, b.kind):
                rejected += 1
                built_error = a.shown or b.shown
                if a.kind == b.kind or a.kind != "return":
                    continue
            if "refused" in (a.kind, b.kind):
                refused += 1
                refusal = a.shown if a.kind == "refused" else b.shown
                continue
            if "slow" in (a.kind, b.kind) and a.kind == b.kind:
                slow += 1
                continue
            is_real = id(inputs) in real_ids
            # The old code could not handle this kind of value at all, so it is not a promise that broke.
            if not is_real and a.kind == "raise" and a.error in UNSUPPORTED:
                rejected += 1
                continue
            usable += 1
            lines_old |= a.lines
            lines_new |= b.lines
            path = (a.lines, b.lines, a.kind, b.kind)
            if path not in known:
                known.add(path)
                corpus.append(inputs)
                quiet = 0
            if a.same_as(b):
                if len(agreed) < WITNESSES and a.kind == "return":
                    agreed.append((inputs, a))
            else:
                key = _key(a, b)
                best = groups.get(key)
                if best is None or (not is_real, _cost(inputs)) < (not best[1], _cost(best[0])):
                    groups[key] = (inputs, is_real)
        if len(groups) >= 40:
            break

    result.reached = len(lines_old & change.old_lines) + len(lines_new & change.new_lines)
    _examples(result, groups, change, compare, time.monotonic() + seconds, explain)
    missed = result.changed_lines and not result.reached
    if not result.examples and (usable == 0 or missed):
        result.status = "untested"
        result.note = (f"it would touch the outside world ({refusal})" if refused
                       else "it ran too long on every input" if slow
                       else "no input reached the changed lines" if usable
                       else f"no usable input found{f' ({built_error})' if built_error else ''}")
    elif not result.examples and refused:
        result.note = f"{refused} of {result.tried} inputs were stopped because of {refusal}"
    return result


def _examples(result, groups, change, compare, ends, explain):
    found = []
    ranked = sorted(groups.items(), key=lambda g: (_rank(g[0]), _cost(g[1][0])))
    for key, (inputs, is_real) in ranked[:12]:
        def still(candidates, want=key):
            for candidate, a, b in compare(candidates):
                if _key(a, b) == want and not a.same_as(b):
                    return candidate
            return None

        # Run it again first. Code that depends on time or chance does not give the same answer twice.
        again = compare([inputs, inputs])
        if any(a.same_as(b) for _, a, b in again) or not (
                again[0][1].same_as(again[1][1]) and again[0][2].same_as(again[1][2])):
            result.note = "some results differ from run to run, so they were left out"
            continue
        inputs = _boil_down(inputs, still, change, ends)
        _, a, b = compare([inputs], exact=True)[0]
        used_to, now = _tell(a, b)
        found.append((Example(_call(change, inputs), used_to, now, "", is_real, inputs), key[:2], a))

    # Without type hints the inputs are guesses, and a wrong guess often ends in one of these errors.
    if any(p.annotation is None for p in change.old.params):
        sensible = [f for f in found if f[0].real or f[1][1][6:] not in UNSUPPORTED]
        found = sensible or found

    seen = set()
    olds = {}
    for example, labels, a in found:
        mark = (labels, example.used_to, example.now)
        if mark not in seen and example.call not in {e.call for e in result.examples}:
            seen.add(mark)
            result.examples.append(example)
            olds[example.call] = a
    if result.examples:
        result.status = "changed"
        result.examples = result.examples[:5]
        for example in result.examples:
            if time.monotonic() < ends + 1:
                example.why = explain(example.inputs, olds[example.call])


def _boil_down(inputs, still, change, ends):
    needed = {p.name for p in change.old.params if p.required}
    for _ in range(60):
        candidates = [{k: v for k, v in inputs.items() if k != name} for name in inputs
                      if name not in needed and name != "self"]
        for name, value in inputs.items():
            candidates += [{**inputs, name: less} for less in smaller(value)]
        cost = _cost(inputs)
        priced = [(_cost(c), i, c) for i, c in enumerate(candidates)]
        candidates = [c for price, _, c in sorted(priced, key=lambda p: p[:2]) if price < cost][:160]
        better = None
        for i in range(0, len(candidates), 20):
            if time.monotonic() > ends:
                return inputs
            better = still(candidates[i:i + 20])
            if better is not None:
                break
        if better is None:
            return inputs
        inputs = better
    return inputs


def _key(a, b):
    """Differences that take the same route through both versions usually have the same reason."""
    return _label(a), _label(b), a.lines, b.lines


def _label(outcome):
    return f"raise {outcome.error}" if outcome.kind == "raise" else outcome.kind


def _rank(key):
    """Differences between two real answers come first, and changes of wording in an error come last."""
    a, b = key[0], key[1]
    if a == b == "return":
        return 0
    if a == "return":
        return 1
    return 3 if a == b else 2


def _cost(inputs):
    return sum(len(show(v)) + _odd(v) for v in inputs.values()), sum(map(_size, inputs.values()))


def _odd(value):
    """Unusual letters and negative numbers make an example harder to read."""
    if isinstance(value, str):
        return sum(0.3 for c in value if not c.isascii() or not c.isprintable())
    if isinstance(value, (int, float)):
        return 3 if value < 0 or value != value else 0
    if isinstance(value, (list, tuple, set)):
        return sum(map(_odd, value))
    if isinstance(value, Make):
        return sum(map(_odd, value.kwargs.values()))
    return 0


def _size(value):
    if isinstance(value, (int, float)):
        return abs(value) if value == value and abs(value) < 1e300 else 1e300
    if isinstance(value, (list, tuple, set)):
        return sum(map(_size, value))
    if isinstance(value, dict):
        return sum(map(_size, value.values()))
    if isinstance(value, Make):
        return sum(map(_size, value.kwargs.values()))
    return 0


def _tell(a, b):
    """The two sides of the sentence `used to ..., now ...`."""

    def one(o, other, s):
        if o.kind == "raise":
            return f"raise{s} {o.shown}"
        if o.kind == "slow" and o.shown:
            return f"crash{'es' if s else ''} Python"
        if o.kind == "slow":
            return "never finish" if not s else "does not finish"
        if o.kind == "unbuilt":
            return f"fail{s} to be built: {o.shown}"
        if o.text == other.text and other.kind == "return":
            if o.printed != other.printed:
                return f"print{s} {o.printed!r}"
            if o.after != other.after:
                return f"leave{s} {o.after}" if o.after else f"leave{s} its arguments alone"
        return f"return{s} {o.shown}"

    return one(a, b, ""), one(b, a, "s")


def _call(change, inputs):
    kind, name = change.old.kind, change.old.name
    owner, _, last = name.rpartition(".")
    given, parts, by_name = dict(inputs), [], False
    head = name
    if kind in ("method", "property"):
        head = f"{show(given.pop('self'))}.{last}"
        if kind == "property":
            return head
    for p in change.old.params:
        if p.name not in given:
            by_name = by_name or p.kind == "normal"
            continue
        value = given[p.name]
        if p.kind == "args":
            parts += [show(v) for v in value]
        elif p.kind == "kwargs":
            parts += [f"{k}={show(v)}" for k, v in value.items()]
        elif p.kind == "keyword" or by_name:
            parts.append(f"{p.name}={show(value)}")
        else:
            parts.append(show(value))
    return f"{head}({', '.join(parts)})"


def _pool(change, old_module, new_module):
    nodes = [change.old.node, change.new.node]
    for module, function in ((old_module, change.old), (new_module, change.new)):
        names = {getattr(n, "id", "") for n in ast.walk(function.node)}
        nodes += [node for name, node in module.aliases.items() if name in names]
        # Limits are often in a helper that the function calls.
        nodes += [f.node for n, f in module.functions.items() if n in names]
        owner = change.name.rpartition(".")[0]
        if owner in module.functions:
            nodes.append(module.functions[owner].node)
    return Pool(*nodes)
