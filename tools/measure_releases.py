"""Compares the last releases of well-known packages, to see what usedto says about real changes.

    python tools/measure_releases.py OUTPUT.json humanize boltons ...

Downloads the wheels from PyPI into a temporary folder and puts each release into a git repository of its own.
This runs code from those packages on made-up inputs, on your computer.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import venv
import zipfile
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).parent.parent
RELEASES = 3
LONGEST = 400  # seconds per comparison


def wheels(package):
    """The newest final releases that have a wheel for every system, oldest first."""
    with urllib.request.urlopen(f"https://pypi.org/pypi/{package}/json") as answer:
        releases = json.load(answer)["releases"]
    found = [(max(f["upload_time"] for f in files), version, f["url"]) for version, files in releases.items()
             for f in files if f["filename"].endswith("-none-any.whl") and not f["yanked"]
             and version.replace(".", "").isdigit()]
    return [(version, url) for _, version, url in sorted(found)[-RELEASES:]]


def short(path, result):
    """The status of one function, and its first example."""
    row = {"function": f"{path}: {result['name']}", "status": result["status"]}
    if result["examples"]:
        first = result["examples"][0]
        row.update({k: first[k] if len(first[k]) <= 300 else first[k][:299] + "…" for k in ("call", "used_to", "now", "why")})
    elif result["note"]:
        row["note"] = result["note"][:300]
    return row


def compare(package, folder, python):
    repo = folder / package
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, check=True,
                       capture_output=True)

    git("init", "-q")
    versions = []
    for version, url in wheels(package):
        for old in repo.iterdir():
            if old.name != ".git":
                shutil.rmtree(old) if old.is_dir() else old.unlink()
        file, _ = urllib.request.urlretrieve(url)
        with zipfile.ZipFile(file) as wheel:
            wheel.extractall(repo)
        git("add", "-A", "-f")
        git("commit", "-q", "--allow-empty", "-m", version)
        git("tag", f"v{version}")
        versions.append(version)
    rows = []
    for old, new in zip(versions, versions[1:]):
        row = {"package": package, "old": old, "new": new}
        command = [sys.executable, "-m", "usedto", f"v{old}..v{new}", "--format", "json", "--seconds", "2", "--python", python]
        try:
            done = subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=LONGEST,
                                  env={**os.environ, "PYTHONPATH": str(ROOT)})
            row["functions"] = [short(file["path"], r) for file in json.loads(done.stdout)["files"] for r in file["results"]]
        except subprocess.TimeoutExpired:
            row["error"] = f"not finished after {LONGEST} seconds"
        except ValueError:
            row["error"] = done.stderr[-500:]
        rows.append(row)
        print(package, old, new, row.get("error", "done"), file=sys.stderr, flush=True)
    return rows


def main():
    output, packages = sys.argv[1], sys.argv[2:]
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(2) as pool:
        folder = pathlib.Path(folder)
        venv.create(folder / "venv", with_pip=True)
        python = str(folder / "venv" / "bin" / "python")
        subprocess.run([python, "-m", "pip", "install", "-q", *packages], check=True)  # for what they import
        rows = [row for rows in pool.map(lambda p: compare(p, folder, python), packages) for row in rows]
    pathlib.Path(output).write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", "utf-8")


if __name__ == "__main__":
    main()
