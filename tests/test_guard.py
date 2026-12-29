"""Made-up inputs must never touch the outside world."""

import pytest

from usedto.playground import compare_sources

ACTIONS = {
    "delete": "import os\ndef f(name: str):\n    os.remove({path!r})\n    return {n}\n",
    "write": "def f(name: str):\n    open({path!r}, 'w').write(name)\n    return {n}\n",
    "pathlib": "import pathlib\ndef f(name: str):\n    pathlib.Path({path!r}).write_text(name)\n    return {n}\n",
    "shell": "import os\ndef f(name: str):\n    os.system('rm ' + {path!r})\n    return {n}\n",
    "process": "import subprocess\ndef f(name: str):\n    subprocess.run(['rm', {path!r}])\n    return {n}\n",
    "network": "import socket\ndef f(name: str):\n    socket.create_connection(('127.0.0.1', 9))\n    return {n}\n",
    "hidden": "import os\ndef f(name: str):\n    try:\n        os.remove({path!r})\n    except Exception:\n        pass\n    return {n}\n",
    "bare except": "import os\ndef f(name: str):\n    try:\n        os.remove({path!r})\n    except:\n        pass\n    return {n}\n",
}  # fmt: skip


@pytest.mark.parametrize("action", ACTIONS)
def test_refused(action, tmp_path):
    file = tmp_path / "keep.txt"
    file.write_text("precious")
    source = ACTIONS[action]
    found = compare_sources(source.format(path=str(file), n=1), source.format(path=str(file), n=2), 0.5)
    (result,) = found["results"]
    assert file.read_text() == "precious"
    assert result["status"] == "untested"
    assert "outside world" in result["note"]


def test_what_is_written_to_a_made_up_file_is_compared():
    old = "import json\ndef save(cart, path):\n    with open(path, 'w') as file:\n        json.dump(cart, file)\n"
    from usedto.playground import compare_sources

    (result,) = compare_sources(old, old.replace("cart, file)", "cart, file, indent=1)"), 1)["results"]
    assert result["status"] == "changed"
    assert "the file with" in result["examples"][0]["used_to"]


def test_other_files_stay_out_of_reach(tmp_path):
    from usedto.playground import compare_sources

    for line in ("open(folder + '/new', 'w')", "os.symlink(folder, path + '2')", "os.rename(path, folder + '/x')"):
        old = f"import os\ndef f(path, folder={str(tmp_path)!r}):\n    {line}\n    return 1\n"
        (result,) = compare_sources(old, old.replace("return 1", "return 2"), 0.5)["results"]
        assert not any("return 1" in e["used_to"] and "folder" not in e["call"] for e in result["examples"]), result
    assert not list(tmp_path.iterdir())


def test_a_bare_except_does_not_open_the_door(tmp_path):
    from usedto.playground import compare_sources

    kept = tmp_path / "kept"
    kept.write_text("x")
    old = f"import os\ndef f(n: int):\n    try:\n        os.system('true')\n    except:\n        os.remove({str(kept)!r})\n    return 1\n"
    compare_sources(old, old.replace("return 1", "return 2"), 0.5)
    assert kept.exists()
