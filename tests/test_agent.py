"""The hook for AI assistants, with the messages that their documentation describes."""

import io
import json
import subprocess

import pytest

from usedto.cli import main

OLD = "def fee(total: float):\n    return 0 if total >= 50 else 5\n"
NEW = OLD.replace(">=", ">")


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / "shop.py").write_text(OLD)
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "one"]):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *command], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    return tmp_path / "shop.py"


@pytest.fixture
def stop(project, monkeypatch, capsys):
    def ends_turn(**message):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(project.parent), **message})))
        assert main(["agent"]) == 0
        out = capsys.readouterr().out
        return json.loads(out) if out else None

    return ends_turn


def test_the_assistant_hears_about_a_difference_once(project, stop):
    assert stop(session_id="a") is None
    project.write_text(NEW)
    said = stop(session_id="a", hook_event_name="Stop", stop_hook_active=False)
    assert said["decision"] == "block"
    assert "fee(50.0)" in said["reason"] and "used to return 0" in said["reason"]
    assert stop(session_id="a", stop_hook_active=True) is None
    project.write_text(NEW + "\n\n# a comment\n")
    assert stop(session_id="a") is None
    project.write_text(NEW.replace("else 5", "else 6"))
    assert "returns 6" in stop(session_id="a")["reason"]
    assert stop(session_id="another") is not None


def test_a_safe_rewrite_is_not_interrupted(project, stop):
    project.write_text("def fee(total: float):\n    if total >= 50:\n        return 0\n    return 5\n")
    assert stop(session_id="a") is None


def test_cursor_gets_a_message(project, stop):
    project.write_text(NEW)
    said = stop(conversation_id="c", status="completed", loop_count=0)
    assert list(said) == ["followup_message"]


def test_it_does_not_go_on_forever(project, stop):
    for fee in range(6, 12):
        project.write_text(OLD.replace("else 5", f"else {fee}"))
        said = stop(session_id="a")
        assert (said is not None) == (fee < 9)


def test_outside_a_repository_nothing_happens(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(tmp_path)})))
    assert main(["agent"]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("name, path", [("claude", ".claude/settings.json"), ("codex", ".codex/hooks.json"),
                                        ("cursor", ".cursor/hooks.json")])  # fmt: skip
def test_install_keeps_other_settings(project, capsys, name, path):
    file = project.parent / path
    file.parent.mkdir()
    file.write_text('{"model": "x", "hooks": {"Other": [1]}}')
    assert main(["agent", "install", name]) == 0
    once = file.read_text()
    assert main(["agent", "install", name]) == 0
    assert file.read_text() == once
    settings = json.loads(once)
    assert settings["model"] == "x" and settings["hooks"]["Other"] == [1]
    assert once.count("usedto agent") == 1
