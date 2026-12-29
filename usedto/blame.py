"""Finds the edit behind a difference, by undoing edits one at a time.

A list of changed lines does not say which of them mattered. So each edit is put back on its own in
the new version, and the example is run again. If the old result returns, that edit is the reason.
Inputs on which both versions agreed are run too, and they have to stay as they were. This rules out
edits that only bring the old result back by luck.
"""

from __future__ import annotations

import ast
import copy
import difflib
from dataclasses import dataclass

LIMIT = 60  # edits to try for one example
LIKELY = 0.7  # an edit that also disturbs a few other results is only a probable reason


@dataclass
class Edit:
    path: tuple  # the way from the function to the edited place: (field, index or None) pairs
    old: list  # syntax nodes that used to be there
    new: list
    size: int
    around: tuple = ()  # the old and new code around it, for edits too small to understand alone
    whole: bool = False  # it replaces everything the function does

    def undo(self, function):
        """Put the old code back, in a copy of the new function."""
        *way, (name, index) = self.path
        node = function
        for step, i in way:
            node = getattr(node, step) if i is None else getattr(node, step)[i]
        old = copy.deepcopy(self.old)
        if index is None:
            setattr(node, name, old[0])
        else:
            items = getattr(node, name)
            items[index:index + len(self.new)] = old
            if name == "body" and not items:
                items.append(ast.Pass())

    def text(self):
        old, new = _short(self.old), _short(self.new)
        if self.around and all(isinstance(n, (ast.Constant, ast.Name)) for n in self.old + self.new):
            old, new = (_short([n]) for n in self.around)
        if not new:
            return f"`{old}` was removed"
        return f"`{new}` was added" if not old else f"`{new}` was `{old}`"


def _short(nodes):
    lines = [line for n in nodes for line in ast.unparse(n).splitlines()]
    text = " ".join(line.strip() for line in lines[:1])
    return text + (" …" if len(lines) > 1 else "")


def _size(nodes):
    return sum(1 for n in nodes for _ in ast.walk(n))


def _is_doc(node):
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _dumps(nodes, body):
    return ["docstring" if body and i == 0 and _is_doc(n) else ast.dump(n) for i, n in enumerate(nodes)]


def _pairs(x, y, left, right):
    """Match up the nodes of two blocks: one to one if they are equally long, otherwise by likeness."""
    if len(left) == len(right):
        yield from zip(left, right)
        return
    alike = [(difflib.SequenceMatcher(None, ast.unparse(x[i]), ast.unparse(y[j])).ratio(), i, j)
             for i in left for j in right if type(x[i]) is type(y[j])]
    taken = []
    for ratio, i, j in sorted(alike, reverse=True):
        # The best matches come first, and later ones may not cross them.
        if ratio > 0.5 and all((i < a and j < b) or (i > a and j > b) for a, b in taken):
            taken.append((i, j))
    yield from taken


def edits(old, new):
    """Every edit between two versions of a function, the smallest first."""
    found = []

    def add(path, a, b, around=()):
        around = () if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in around) else around
        found.append(Edit(path, a, b, _size(a) + _size(b), around))

    def align(a, b, path):
        """Returns True if the two nodes differ in a way that has no smaller node to blame."""
        if type(a) is not type(b):
            return True
        blunt = False
        for name in a._fields:
            x, y = getattr(a, name, None), getattr(b, name, None)
            if isinstance(x, ast.AST) and isinstance(y, ast.AST):
                if ast.dump(x) != ast.dump(y):
                    here = (*path, (name, None))
                    if isinstance(x, (ast.operator, ast.unaryop, ast.boolop, ast.expr_context)):
                        blunt = True
                    else:
                        align(x, y, here)
                        if not isinstance(x, ast.arguments):
                            add(here, [x], [y], (a, b))
            elif isinstance(x, list) and isinstance(y, list) and name != "ops" and (x + y) and isinstance((x + y)[0], ast.AST):
                align_lists(x, y, path, name, (a, b))
            elif isinstance(x, list) and name == "ops":
                blunt = blunt or list(map(type, x)) != list(map(type, y))
            elif x != y:
                blunt = True
        return blunt

    def align_lists(x, y, path, name, around):
        whole = not path and name == "body"
        matcher = difflib.SequenceMatcher(None, _dumps(x, whole), _dumps(y, whole), autojunk=False)
        for tag, a, b, c, d in matcher.get_opcodes():
            if tag == "equal":
                continue
            for i, j in _pairs(x, y, range(a, b), range(c, d)):
                align(x[i], y[j], (*path, (name, j)))
                add((*path, (name, j)), [x[i]], [y[j]], around)
            if b - a != 1 or d - c != 1:
                add((*path, (name, c)), x[a:b], y[c:d])
                left = {i for i, n in enumerate(x) if not _is_doc(n)} - set(range(a, b))
                right = {j for j, n in enumerate(y) if not _is_doc(n)} - set(range(c, d))
                found[-1].whole = whole and not left and not right

    align(old, new, ())
    return sorted(found, key=lambda e: e.size)


def blame(change, old_module, new_module, wanted, attempt):
    """The smallest edit whose undoing brings the old outcome back, as text, or an empty string.

    attempt(source) runs the example, then the inputs both versions agree on, on that source code.
    wanted is what the old version did with them.
    """
    parts = [ast.unparse(n) for n in new_module.tree.body]

    def agreement(place, node):
        """Try the new module with one part replaced: 0 if the old result stays away, 1 if all is as it was."""
        try:
            text = ast.unparse(ast.fix_missing_locations(node))
            ast.parse(text)
        except (SyntaxError, ValueError, AttributeError, TypeError):
            return 0
        outcomes = attempt("\n".join([*parts[:place], text, *parts[place + 1:]]))
        if not outcomes or not outcomes[0].same_as(wanted[0]):
            return 0
        return sum(a.same_as(b) for a, b in zip(outcomes, wanted)) / len(wanted)

    for place, node in enumerate(new_module.tree.body):
        for target in getattr(node, "targets", [getattr(node, "target", None)]):
            name = getattr(target, "id", None)
            if name in old_module.constants and old_module.constants[name] != new_module.constants.get(name):
                node = copy.deepcopy(node)
                node.value = copy.deepcopy(old_module.aliases[name])
                if agreement(place, node) == 1:
                    return f"`{name} = {_short([new_module.aliases[name]])}` was `{name} = {_short([old_module.aliases[name]])}`"

    for place, node in enumerate(new_module.tree.body):
        if node.lineno <= change.new.node.lineno <= node.end_lineno:
            best, likely = LIKELY, ""
            for edit in edits(change.old.node, change.new.node)[:LIMIT]:
                changed = copy.deepcopy(node)
                edit.undo(_find(changed, change.new.node))
                share = agreement(place, changed)
                if edit.whole:  # undoing everything always works, so it explains nothing
                    continue
                if share == 1:
                    return edit.text()
                if share > best:
                    best, likely = share, f"{edit.text()} (probably)"
            return likely
    return ""


def _find(tree, node):
    return next(n for n in ast.walk(tree) if type(n) is type(node) and n.lineno == node.lineno and n.name == node.name)
