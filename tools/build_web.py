"""Writes web/bundle.js: usedto itself, the example changes and their results.

    python tools/build_web.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from usedto.playground import compare_sources  # noqa: E402

PYODIDE = "https://cdn.jsdelivr.net/npm/pyodide@314.0.8/"
NEEDED = ["__init__", "values", "guard", "runner", "source", "guess", "blame", "explore", "playground"]
PRESETS = {
    "Cleaner discounts": ('''def price(total: float, code: str = "", quantity: int = 1):
    """What the customer pays."""
    if quantity >= 10:
        total = total * 0.9
    if code == "SAVE10":
        total -= 10
    return round(max(total, 0), 2)
''', '''def price(total: float, code: str = "", quantity: int = 1):
    """What the customer pays."""
    discount = 0.1 if quantity > 10 else 0
    if code.upper() == "SAVE10":
        total -= 10
    return round(total * (1 - discount), 2)
'''),
    "Shorter slugs": ('''def slug(title: str) -> str:
    out = []
    for ch in title.lower():
        if ch.isalnum():
            out.append(ch)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-")
''', '''import re


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
'''),
    "Simpler pages": ('''def pages(items: list[int], size: int):
    result = []
    for start in range(0, len(items), size):
        result.append(items[start:start + size])
    return result
''', '''def pages(items: list[int], size: int):
    count = len(items) // size
    return [items[i * size:(i + 1) * size] for i in range(count)]
'''),
    "Faster median": ('''def median(values: list[int]):
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
''', '''def median(values: list[int]):
    values.sort()
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return (values[middle - 1] + values[middle]) / 2
'''),
    "A safe rewrite": ('''def initials(name: str) -> str:
    letters = ""
    for word in name.split():
        letters += word[0].upper()
    return letters
''', '''def initials(name: str) -> str:
    return "".join(word[0].upper() for word in name.split())
'''),
}


def main():
    files = {f"{name}.py": (ROOT / "usedto" / f"{name}.py").read_text() for name in NEEDED}
    presets = [dict(title=title, old=old, new=new, found=compare_sources(old, new, 5))
               for title, (old, new) in PRESETS.items()]
    data = json.dumps(dict(pyodide=PYODIDE, files=files, presets=presets), ensure_ascii=False, indent=1)
    safe = data.replace("</", "<\\/")
    (ROOT / "web" / "bundle.js").write_text(f"window.USEDTO = {safe};\n")
    for p in presets:
        for r in p["found"]["results"]:
            print(p["title"], "|", r["status"], r["tried"], *[f"\n    {e['call']} | {e['used_to']} | {e['now']}" for e in r["examples"]])


if __name__ == "__main__":
    main()
