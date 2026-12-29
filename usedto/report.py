"""Writes the findings for a terminal, a pull request, another program or a browser."""

from __future__ import annotations

import html
import json
import os
import sys
from dataclasses import asdict

from .project import Report

LONG = 160


def _cut(text, limit=LONG):
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _cut_both(a, b, limit=LONG):
    """Two long texts, cut so that the place where they start to differ can be seen."""
    starts = [text.find(" ") + 1 for text in (a, b)]  # after "return" and "returns"
    same = len(os.path.commonprefix([a[starts[0]:], b[starts[1]:]]))
    if max(len(a), len(b)) <= limit or same < limit * 3 // 4:
        return _cut(a, limit), _cut(b, limit)
    return tuple(_cut(f"{text[:s + 30]} … {text[s + same - 40:]}", limit) for text, s in zip((a, b), starts))


def _counts(report):
    states = [r.status for r in report.results]
    return states.count("changed"), states.count("same"), states.count("untested")


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def summary(report: Report) -> str:
    changed, same, untested = _counts(report)
    if not report.results:
        return "No changed Python functions to compare."
    if same == len(report.results):
        return f"No difference found in {_plural(same, 'changed function')}."
    if untested == len(report.results):
        return f"{_plural(untested, 'changed function')} could not be tested."
    parts = [f"{changed} of {_plural(len(report.results), 'changed function')} behave{'s' if changed == 1 else ''} differently"]
    if same:
        parts.append(f"no difference found in {same}")
    if untested:
        parts.append(f"{untested} could not be tested")
    return ", ".join(parts) + "."


def _same_text(r):
    text = f"no difference found in {r.tried:,} tries"
    if r.changed_lines and r.reached < r.changed_lines:
        text += f", but only {r.reached} of {r.changed_lines} changed lines ran"
    return text


def terminal(report: Report, colour=None) -> str:
    colour = sys.stdout.isatty() if colour is None else colour

    def paint(code, text):
        return f"\033[{code}m{text}\033[0m" if colour else text

    out = [paint("2", f"{report.old} → {report.new}")]
    for file in report.files:
        out += ["", paint("1", file.path)]
        if file.note:
            out.append(f"  {file.note}")
        for r in file.results:
            if r.status == "changed":
                out.append(f"  {paint('1;33', '≠')} {paint('1', r.name)}")
                for e in r.examples:
                    used_to, now = _cut_both(e.used_to, e.now)
                    out.append(f"      {_cut(e.call)}{paint('2', '   (from your tests)') if e.real else ''}")
                    out.append(f"        used to {paint('31', used_to)}")
                    out.append(f"        now     {paint('32', now)}")
                    if e.why:
                        out.append(f"        because {_cut(e.why)}")
            elif r.status == "same":
                out.append(f"  {paint('32', '=')} {r.name}  {paint('2', _same_text(r))}")
            else:
                out.append(f"  {paint('2', '?')} {r.name}  {paint('2', 'not tested: ' + _cut(r.note))}")
            if r.status != "untested" and r.note:
                out.append(paint("2", f"      note: {_cut(r.note)}"))
        if file.removed:
            out.append(paint("2", f"  removed: {', '.join(file.removed)}"))
    out += ["", paint("1", summary(report))]
    if report.recorded:
        out.append(paint("2", f"Used {_plural(report.recorded, 'real input')} from your tests. {report.note}".strip()))
    return "\n".join(out)


def markdown(report: Report) -> str:
    def code(text):
        text = _cut(text).replace("\n", " ").replace("|", "\\|")
        ticks = "``" if "`" in text else "`"
        return f"{ticks}{text}{ticks}"

    out = ["### What this change does", "", summary(report)]
    changed = [(f, r) for f in report.files for r in f.results if r.status == "changed"]
    if changed:
        out += ["", "| Call | Used to | Now | Because |", "|---|---|---|---|"]
        out += [f"| {code(e.call)} | {' | '.join(map(code, _cut_both(e.used_to, e.now)))} | {_cell(e.why)} |" for _, r in changed for e in r.examples]
    rest = [r for r in report.results if r.status != "changed"]
    if rest:
        out += ["", "<details><summary>Everything else</summary>", ""]
        out += [f"- `{r.name}`: {_same_text(r) if r.status == 'same' else 'not tested, ' + _cut(r.note)}" for r in rest]
        out += ["", "</details>"]
    out += ["", "<sub>Both versions were run on the same inputs by "
            "[usedto](https://github.com/plompee/usedto). No difference found is not a proof of no difference.</sub>"]
    return "\n".join(out)


def _cell(text):
    return _cut(text).replace("|", "\\|")


def as_json(report: Report) -> str:
    data = asdict(report)
    for file in data["files"]:
        del file["module"], file["homes"]
        for r in file["results"]:
            for e in r["examples"]:
                del e["inputs"]
    return json.dumps(data, indent=2, ensure_ascii=False)


STYLE = """
:root{color-scheme:light dark;--bg:#fbfaf6;--ink:#1c2321;--dim:#5d6965;--line:#dcdfd8;--was:#a23b16;--now:#0b6b4f}
@media(prefers-color-scheme:dark){:root{--bg:#101514;--ink:#edf2ee;--dim:#9daca5;--line:#2a3532;--was:#ff9d6e;--now:#6fe0b0}}
body{font:16px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--ink);max-width:900px;margin:40px auto;padding:0 20px}
code{font:14px/1.5 ui-monospace,Menlo,Consolas,monospace;overflow-wrap:anywhere}h1{font-size:1.6rem;line-height:1.25}
h2{font-size:1rem;margin:32px 0 4px;color:var(--dim);font-weight:500}h3{margin:20px 0 6px;font-size:1.1rem}
dl{display:grid;grid-template-columns:auto 1fr;gap:2px 14px;margin:0 0 14px;padding:12px 0 0;border-top:1px solid var(--line)}
dt{color:var(--dim)}dd{margin:0}.was{color:var(--was)}.now{color:var(--now)}p{color:var(--dim)}
"""


def page(report: Report) -> str:
    esc = html.escape
    out = [f"<!DOCTYPE html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
           f"<title>usedto: {esc(report.old)} → {esc(report.new)}</title><style>{STYLE}</style>"
           f"<h1>{esc(summary(report))}</h1><p>{esc(report.old)} → {esc(report.new)}</p>"]
    for file in report.files:
        out.append(f"<h2>{esc(file.path)}</h2>")
        for r in file.results:
            out.append(f"<h3>{esc(r.name)}</h3>")
            if r.status == "same":
                out.append(f"<p>{esc(_same_text(r))}</p>")
            elif r.status == "untested":
                out.append(f"<p>Not tested: {esc(r.note)}</p>")
            for e in r.examples:
                out.append(f"<dl><dt>Call</dt><dd><code>{esc(e.call)}</code></dd>"
                           f"<dt>Used to</dt><dd><code class=was>{esc(e.used_to)}</code></dd>"
                           f"<dt>Now</dt><dd><code class=now>{esc(e.now)}</code></dd>"
                           + (f"<dt>Because</dt><dd><code>{esc(e.why)}</code></dd>" if e.why else "") + "</dl>")
    return "".join(out) + "</html>\n"
