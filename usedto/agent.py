"""Shows an AI coding assistant what its change did, before it says that it is finished.

`usedto agent` is started by the assistant itself, as a hook that runs at the end of each turn. It
reads a small JSON message, compares the uncommitted changes with the last commit, and answers with
the differences. The assistant then goes on and either fixes them or tells the person about them.
`usedto agent install claude` (or codex, or cursor) writes the hook into the project's settings.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys

from .project import Problem, git, run
from .report import terminal

SECONDS = 3.0
ROUNDS = 3  # answers per conversation, so that an assistant can never be kept busy forever
LONGEST = 8000  # letters
COMMAND = "usedto agent"
FILES = {"claude": ".claude/settings.json", "codex": ".codex/hooks.json", "cursor": ".cursor/hooks.json"}
ADVICE = """usedto ran the old and the new version of the Python functions you changed on the same inputs. \
These calls now behave differently:

{findings}

Check each one. If the difference was asked for, leave it and mention it to the user in one line. \
If it was not, fix the code. Do not change code only to make this message go away."""


def main(argv) -> int:
    if argv[:1] == ["install"] and len(argv) == 2 and argv[1] in FILES:
        return install(argv[1])
    if argv:
        print(f"usage: {COMMAND}\n       {COMMAND} install {{{','.join(FILES)}}}", file=sys.stderr)
        return 2
    try:
        message = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        message = {}
    try:
        answer = check(message if isinstance(message, dict) else {})
    except (Problem, OSError) as problem:  # never stand in the way because of a problem of our own
        print(f"usedto: {problem}", file=sys.stderr)
        return 0
    if answer:
        # Cursor sends loop_count and wants a new message. Claude Code and Codex want a reason to go on.
        print(json.dumps({"followup_message": answer} if "loop_count" in message else {"decision": "block", "reason": answer}))
    return 0


def check(message) -> str:
    """What to tell the assistant, or nothing if there is no news."""
    folder = message.get("cwd") or next(iter(message.get("workspace_roots") or []), None) or "."
    diff = git(folder, "diff", "HEAD", "--", "*.py")
    if not diff:
        return ""
    notes = pathlib.Path(folder, git(folder, "rev-parse", "--git-path", "usedto-agent.json").strip())
    try:
        memory = json.loads(notes.read_text("utf-8"))
    except (OSError, ValueError):
        memory = {}
    talk = str(message.get("session_id") or message.get("conversation_id") or "")
    if memory.get("talk") != talk:
        memory = {"talk": talk, "rounds": 0, "told": []}
    state = hashlib.sha256(diff.encode("utf-8", "replace")).hexdigest()
    if memory["rounds"] >= ROUNDS or memory.get("state") == state:
        return ""
    report = run(folder, seconds=SECONDS)
    memory["state"] = state
    for file in report.files:
        for result in file.results:
            fresh = []
            for e in result.examples:
                mark = hashlib.sha256(repr((file.path, result.name, e.call, e.used_to, e.now)).encode()).hexdigest()[:16]
                if mark not in memory["told"]:
                    memory["told"].append(mark)
                    fresh.append(e)
            result.examples = fresh
        file.results = [r for r in file.results if r.examples]
    report.files = [f for f in report.files if f.results]
    memory["rounds"] += bool(report.files)
    notes.write_text(json.dumps(memory), "utf-8")
    if not report.files:
        return ""
    findings = "\n".join(terminal(report, colour=False).splitlines()[2:-2])
    return ADVICE.format(findings=findings if len(findings) <= LONGEST else findings[:LONGEST] + "\n…")


def install(name) -> int:
    path = pathlib.Path(git(".", "rev-parse", "--show-toplevel").strip(), FILES[name])
    try:
        settings = json.loads(path.read_text("utf-8")) if path.exists() else {}
        hooks = settings.setdefault("hooks", {}).setdefault("Stop" if name != "cursor" else "stop", [])
    except (ValueError, AttributeError):
        print(f"usedto: {path} is not in the usual form, so it was left alone", file=sys.stderr)
        return 2
    if COMMAND in json.dumps(hooks):
        print(f"Already in {path}")
        return 0
    if name == "cursor":
        settings.setdefault("version", 1)
        hooks.append({"command": COMMAND, "timeout": 300, "loop_limit": ROUNDS})
    else:
        hooks.append({"hooks": [{"type": "command", "command": COMMAND, "timeout": 300}]})
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", "utf-8")
    print(f"Written to {path}" + (". Codex asks you to trust a new hook: type /hooks in it." if name == "codex" else ""))
    return 0
