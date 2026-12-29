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


def test_a_made_up_file_can_be_read_but_not_changed():
    old = "import json\ndef save(cart, path):\n    with open(path, 'w') as file:\n        json.dump(cart, file)\n"
    from usedto.playground import compare_sources

    (result,) = compare_sources(old, old.replace("cart, file)", "cart, file, indent=1)"), 1)["results"]
    assert result["status"] == "untested"
    assert "writing a file" in result["note"]
