"""The whole command, on real git repositories made for the test."""

import json
import os
import subprocess
import sys

import pytest

from usedto.cli import main
from usedto.project import is_test

OLD = '''"""Prices."""
from .money import to_pence


def add_vat(net, rate=0.2):
    return to_pence(net * (1 + rate))


def label(order):
    return f"{order.code}:{order.count}"


def gone():
    pass


class Order:
    def __init__(self, code, count):
        self.code, self.count = code, count
'''


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True,
                       capture_output=True)

    package = tmp_path / "src" / "shop"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "money.py").write_text("def to_pence(x):\n    return round(x * 100)\n")
    (package / "price.py").write_text(OLD)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_price.py").write_text(
        "from shop.price import Order, add_vat, label\n"
        "def test_it():\n    assert add_vat(10) == 1200\n    assert label(Order('tea', 41)) == 'tea:41'\n")
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-qm", "one")
    monkeypatch.chdir(tmp_path)
    return package / "price.py", git


def test_working_copy_against_last_commit(repo, capsys):
    file, _ = repo
    file.write_text(OLD.replace("0.2)", "0.25)").replace("def gone():\n    pass\n", ""))
    assert main(["--check", "--seconds", "1", "--format", "json"]) == 1
    found = json.loads(capsys.readouterr().out)["files"][0]
    assert found["path"] == "src/shop/price.py"
    assert found["removed"] == ["gone"]
    assert [r["name"] for r in found["results"]] == ["add_vat"]
    assert found["results"][0]["status"] == "changed"


def test_two_commits_and_a_refactor(repo, capsys):
    file, git = repo
    file.write_text(OLD.replace("net * (1 + rate)", "(1 + rate) * net"))
    git("commit", "-qam", "two")
    assert main(["HEAD~1..HEAD", "--check", "--seconds", "1"]) == 0
    assert "no difference found" in capsys.readouterr().out


def test_real_inputs_come_from_the_tests(repo, capsys):
    file, _ = repo
    file.write_text(OLD.replace("{order.code}:{order.count}", "{order.code}: {order.count}"))
    command = f"PYTHONPATH=$PYTHONPATH:src {sys.executable} -m pytest -q tests"
    main(["--seconds", "1", "--format", "json", "--tests", command])
    (result,) = json.loads(capsys.readouterr().out)["files"][0]["results"]
    assert result["examples"][0]["real"]
    assert result["examples"][0]["used_to"] == "return 'tea:41'"


def test_a_crash_is_contained(repo, capsys):
    file, _ = repo
    crash = OLD.replace("    return to_pence(net", "    import os\n    if net == 7:\n        os._exit(3)\n    return to_pence(net")
    file.write_text(crash)
    main(["--seconds", "1"])
    assert "crashes Python" in capsys.readouterr().out


def test_page_and_markdown(repo, capsys, tmp_path):
    file, _ = repo
    file.write_text(OLD.replace("0.2)", "0.25)"))
    main(["--seconds", "1", "--format", "markdown", "--html", str(tmp_path / "out.html")])
    assert "| `add_vat(" in capsys.readouterr().out
    assert "add_vat(" in (tmp_path / "out.html").read_text()


def test_problems_are_explained(repo, capsys):
    assert main(["no-such-branch"]) == 2
    assert "no-such-branch" in capsys.readouterr().err


def test_test_files_are_left_out():
    assert is_test("tests/helpers.py") and is_test("pkg/test_a.py") and not is_test("pkg/latest.py")


def test_old_behaviour_becomes_tests(repo, capsys, tmp_path):
    file, git = repo
    new = OLD.replace("0.2)", "0.25)").replace("{order.code}:", "{order.code}-")
    file.write_text(new)
    main(["--seconds", "1", "--write-tests", "tests/test_before.py"])
    assert "written to tests/test_before.py" in capsys.readouterr().err

    def outcome():
        run = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_before.py"]
        return subprocess.run(run, cwd=tmp_path, env={**os.environ, "PYTHONPATH": "src"}, capture_output=True).returncode

    assert outcome() == 1
    file.write_text(OLD)
    assert outcome() == 0


TILL = '''from .price import Order
from . import limits


def total(orders: list[Order], price: int):
    return sum(o.count for o in orders) * price


def allowed(order: Order):
    return order.count < limits.MOST
'''


def test_classes_from_other_files_are_understood(repo, capsys):
    file, git = repo
    till = file.with_name("till.py")
    till.write_text(TILL)
    file.with_name("limits.py").write_text("MOST = 731\n")
    git("add", "-A")
    git("commit", "-qm", "till")
    till.write_text(TILL.replace("* price", "+ price").replace("< limits", "<= limits"))
    main(["--seconds", "3", "--format", "json"])
    results = json.loads(capsys.readouterr().out)["files"][0]["results"]
    assert {r["name"]: r["status"] for r in results} == {"total": "changed", "allowed": "changed"}
    assert results[1]["examples"][0]["call"] == "allowed(Order(code='', count=731))"


def test_a_new_argument_is_said_once(repo, capsys):
    file, _ = repo
    file.write_text(OLD.replace("net, rate=0.2", "net, rate=0.2, *, country"))
    main(["--seconds", "1", "--format", "json"])
    (result,) = json.loads(capsys.readouterr().out)["files"][0]["results"]
    assert result["note"] == "calls now also need `country`"
    assert len(result["examples"]) == 1


def test_a_renamed_argument_is_mentioned_but_is_no_difference(repo, capsys):
    file, _ = repo
    file.write_text(OLD.replace("net", "amount"))
    main(["--seconds", "1", "--format", "json"])
    (result,) = json.loads(capsys.readouterr().out)["files"][0]["results"]
    assert result["status"] == "same"
    assert result["note"] == "calls that pass `net` by name no longer work"


def test_inputs_can_use_classes_from_the_tests(repo, capsys):
    file, git = repo
    (file.parents[2] / "tests" / "test_price.py").write_text(
        "from shop.price import label\nclass Fake:\n    code, count = 'tea', 41\n"
        "    def __repr__(self):\n        return 'Fake()'\n"
        "def test_it():\n    assert label(Fake()) == 'tea:41'\n")
    git("commit", "-qam", "fake")
    file.write_text(OLD.replace("{order.code}:", "{order.code}-"))
    main(["--seconds", "1", "--format", "json", "--tests", f"PYTHONPATH=$PYTHONPATH:src {sys.executable} -m pytest -q tests"])
    (result,) = json.loads(capsys.readouterr().out)["files"][0]["results"]
    assert any(e["real"] and e["used_to"] == "return 'tea:41'" for e in result["examples"])


def test_folders_and_addresses_are_not_differences(repo, capsys):
    file, git = repo
    text = "import os, sys\ndef f(x: int):\n    y = x\n    return f'{sys.argv} {os.getcwd()} {__file__} {object()} {y}'\n"
    file.write_text(text)
    git("commit", "-qam", "f")
    file.write_text(text.replace("y", "z").replace("szs", "sys"))
    main(["--seconds", "1", "--format", "json"])
    (result,) = json.loads(capsys.readouterr().out)["files"][0]["results"]
    assert result["status"] == "same", result["examples"]


def test_a_mistake_of_our_own_costs_one_function_only(repo, monkeypatch, capsys):
    from usedto import project
    real = project.explore

    def broken(change, *args, **kwargs):
        if change.name == "add_vat":
            raise RecursionError("too deep")
        return real(change, *args, **kwargs)

    monkeypatch.setattr(project, "explore", broken)
    file, _ = repo
    file.write_text(OLD.replace("0.2)", "0.25)"))
    main(["--seconds", "1"])
    out = capsys.readouterr().out
    assert "? add_vat  not tested: usedto itself failed here" in out
