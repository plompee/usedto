# usedto

`git diff` shows which lines changed. `usedto` shows what your code **used to** do, and what it does now.

![Two versions of a function look equally good in git diff. usedto runs both and shows the call that now gives a different result](https://raw.githubusercontent.com/plompee/usedto/main/docs/usedto.gif)

Try it in your browser: [plompee.github.io/usedto](https://plompee.github.io/usedto/)

```
$ usedto main

shop/cart.py
  ≠ price
      price(0.1, quantity=10)
        used to return 0.09
        now     returns 0.1
      price(-0.1)
        used to return 0
        now     returns -0.1
        because `total * (1 - discount)` was `max(total, 0)` (probably)
      price(0.0, 'SAVE10')
        used to return 0
        now     returns -10.0
        because `total * (1 - discount)` was `max(total, 0)` (probably)
      price(0.0, 'save10')
        used to return 0.0
        now     returns -10.0
        because `code.upper()` was `code`
  = initials  no difference found in 40,035 tries
  ≠ save
      save([0], a_file(''))
        used to leave the file with '[0]'
        now     leaves the file with '[\n 0\n]'
        because `indent=1` was added

2 of 3 changed functions behave differently, no difference found in 1.
```

It takes every Python function you changed, runs the old and the new version on the same inputs, and shows the smallest input on which they stop agreeing, and the edit that caused it. You do not write any tests for it. It is meant for reviewing code you did not write yourself, which today is often code from an AI assistant.

![The web page: two versions of a function side by side, and below them the calls that now give a different result](https://raw.githubusercontent.com/plompee/usedto/main/docs/demo.png)

`a_file('')` means the path of a file with that content.

## Install

You need Python 3.11 or newer, and git. There is nothing else to install and nothing to set up.

```bash
pip install usedto
```

Or run it once without installing, with [uv](https://docs.astral.sh/uv/): `uvx usedto`. The newest code comes straight from GitHub: `pip install git+https://github.com/plompee/usedto`.

## Use

**On your project.** Run it in the project's folder.

```bash
usedto                       # your uncommitted changes
usedto main                  # your working copy against main
usedto main...my-branch      # what a branch changes
usedto --tests "pytest -q"   # also use the real inputs your tests send
usedto --check               # exit code 1 if any behaviour changed, for refactors
```

`--tests` helps a lot if you have tests, because real inputs reach code that made-up ones do not.

**With an AI assistant.** Run one of these in your project:

```bash
usedto agent install claude   # Claude Code
usedto agent install codex    # Codex, then approve it there with /hooks
usedto agent install cursor   # Cursor
```

From then on, each time the assistant finishes a turn, usedto compares your uncommitted Python changes with the last commit. If something behaves differently, the assistant gets the calls and has to look at them before it stops: it either fixes the code or tells you what changed. It hears about each difference once, and at most three times per conversation. If nothing changed, you notice nothing except a short wait.

The command adds one hook to the project's own settings (`.claude/settings.json`, `.codex/hooks.json` or `.cursor/hooks.json`) and leaves the rest of the file as it is. To turn it off, delete that hook. I have run it with Claude Code. For Codex and Cursor I followed their documentation, so tell me if something is off. For other assistants, put this into the file with their instructions, such as `AGENTS.md`: "After changing Python code, run `usedto` and explain every difference it shows."

**To keep the old behaviour.** `usedto --write-tests tests/test_before.py` turns the examples into ordinary pytest tests. They pass on the old version and fail on the new one until the difference is gone. If a change was meant, delete its test.

**Before every commit.** With [pre-commit](https://pre-commit.com), add this to `.pre-commit-config.yaml`. It shows the findings and does not block the commit. To block it, add `args: [--check]`.

```yaml
repos:
  - repo: https://github.com/plompee/usedto
    rev: a2750f36246b3502e4db2827fca77a0626580fb3
    hooks:
      - id: usedto
```

`--format markdown`, `--format json` and `--html FILE` write the same findings in other forms.

**In your browser.** The page in `web/` runs the same code with [Pyodide](https://pyodide.org). Start `python -m http.server -d web` and open http://localhost:8000.

**On pull requests.** The findings appear as one comment, updated on every push.

```yaml
on: pull_request
permissions: { contents: read, pull-requests: write }
jobs:
  usedto:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v6
        with: { python-version: "3.13" }
      - run: pip install -e .       # whatever your code needs to be imported
      - uses: plompee/usedto@main
        with: { tests: "pytest -q" }
```

## How it works

1. **Find the changes.** Both versions are parsed. Comments, layout and docstrings do not count. A function also counts as changed when a constant it uses has changed.
2. **Make inputs.** They come from type hints, from how the code uses each value, and from numbers and strings written in the code, because limits and special cases are usually there. Classes from other files of the project are built too. It can also make files to read and write, open streams, regular expression matches, small functions, and objects that had other methods called first. Kinds of input that work are used more often. With `--tests`, the arguments your own tests send are recorded and used first.
3. **Search.** Both versions run in separate processes. An input that reaches new lines in either one is kept and changed a little to make the next inputs. This is how it finds differences that need two unusual values together.
   If that shows nothing, the same is done with functions that call the changed one.
4. **Compare.** Return values, errors, printed text, changes to the arguments and what is written to a made-up file all count. Every difference is run again, and results that vary from run to run are left out. A private attribute that only one version has, or that only stores a result (`_cache`, `_hash`), is not a difference.
5. **Boil down.** Each difference is shrunk to the simplest input that still takes the same route through the code.

6. **Find the reason.** Each edit is undone on its own and the example is run again. If the old result comes back and other results stay as they were, that edit is named. If a few others move too, it says "probably". If no single edit explains it, it gives no reason.

While your code runs on made-up inputs, writing to any other file, starting programs and opening connections are refused. This prevents accidents. It is not a sandbox, so do not run it on code you would not run yourself.

## What it finds in real projects

I ran it on the last two updates of 25 well-known packages, among them click, Jinja2, Werkzeug, humanize, boltons, packaging and Markdown. No tests, no setup, two seconds per function. A few of the calls it came up with:

| Update | Call | Used to | Now |
|---|---|---|---|
| boltons 26.2.0 | `xfrange(1, step=0.1)` | 11 numbers, up to `1.0` | 10 numbers, up to `0.9` |
| boltons 26.2.0 | `pluralize('x')` | `'xs'` | `'xes'` |
| humanize 4.16.0 | `fractional(-2.8)` | `'-2 -4/5'` | `'-2 4/5'` |
| humanize 4.16.0 | `naturalsize(1024.0, format='%dB')` | `'1B kB'` | `ValueError` |
| Jinja2 3.1.5 | `urlize('@@c.d', extra_schemes=[])` | a link to `mailto:@@c.d` | plain text |
| click 8.5.0 | `style('', -1, bold=False)` | text with an invalid colour code | `ValueError: Unknown color -1` |

Most of these look intended. That is the point: the diff shows new lines, and this shows what they mean for a caller.

| 996 changed functions in 50 updates | |
|---|---|
| Behaves differently, with an example | 352 (35%) |
| No difference found | 396 (40%) |
| Could not be tested | 248 (25%) |

To check these, I ran the examples again in plain Python, without usedto. For 327 of the 352 functions the two versions gave different answers there too. The other 25 are mostly differences that this simple check cannot see, such as a renamed class or a value deep inside an object. The first run on these packages also showed noise, which is now gone, so expect a little more on code I have not tried. Everything is in [`results/releases.json`](https://github.com/plompee/usedto/blob/main/results/releases.json), made with `tools/measure_releases.py`.

## How well it works

I measured it on functions from Python's standard library, which has few type hints, so inputs mostly have to be guessed. 335 functions from 32 modules got one mistake each: a forgotten line, a missing `else`, a missing return value, swapped arguments or misspelled text. The search had three seconds per function.

| 335 mistakes | Version 0.2 | Now |
|---|---|---|
| Shown, with an example | 146 (44%) | 212 (63%) |
| Said it could not test the change | 157 (47%) | 89 (27%) |
| Said "no difference found" | 32 (10%) | 34 (10%) |

| Renaming local variables, which changes nothing (95 times) | Version 0.2 | Now |
|---|---|---|
| False alarms | 0 | 0 |

These numbers are not fully blind. I looked at the misses in both halves and then improved the search in general ways, without rules for single modules. The first run on the first half showed 109 of 168 (now 114), and the first run on the second half 91 of 167 (now 98).

It still misses about a third. Some of those change nothing that can be seen, such as `return` instead of `return None`. Most of the others need an input it could not make, such as a valid binary file, or code that only runs on Windows. 
I also put 60 mistakes in [hijack-bench](https://github.com/plompee/hijack-bench), a small project of mine with several files, type hints and tests:

| 60 mistakes | Version 0.3 | Now |
|---|---|---|
| Shown, inputs all made up | 24 (40%) | 27 (45%) |
| Shown, with `--tests "pytest -q"` | 25 (42%) | 34 (57%) |

I improved the tool while looking at this project, so expect less on yours. Of the 26 mistakes it did not show with `--tests`, 20 are in `main()` functions, which read the command line and write their results to fixed places.

Every case is in [`results`](https://github.com/plompee/usedto/tree/main/results). To repeat it: `python tools/measure.py --fresh --per-module 12 --seconds 3`, and the same with `--final`. For a project: `python tools/measure_project.py PROJECT 'package/*.py'`.

## Speed

A function whose behaviour changed usually takes a few seconds. If no difference turns up, the search goes on for ten seconds, and then tries up to six functions that use the changed one, for five seconds each. `--seconds 2` makes it quicker and less thorough. Several functions are compared at the same time.

## Limits

- "No difference found" is evidence, not proof.
- Functions that need a database, a network or a fixed place to write to cannot be tested. Neither can objects that are hard to build, unless your tests use them and you pass `--tests`.
- The functions that call a changed one are only tried when calling it directly shows nothing, and only within the same file.
- Changes in timing, threads and speed are not noticed.
- Results that use the clock are left out, even if the change is real.

## Similar tools

[CrossHair](https://github.com/pschanely/CrossHair) can compare two Python functions with a solver, which can go deeper on code it supports. [twinrun](https://github.com/prian3003/twinrun) has the same goal for Python and also checks callers. [doppeldiff](https://github.com/7suheel/doppeldiff) does this for TypeScript. usedto differs from twinrun in searching by coverage, shrinking every example, and running in the browser.

## The code

| File | What it does |
|---|---|
| `source.py` | Finds the changed functions |
| `guess.py` | Makes inputs, changes them and simplifies them |
| `explore.py` | Runs the search and picks the examples |
| `blame.py` | Finds the edit behind each difference |
| `runner.py`, `guard.py` | Run one call, with limits, and refuse side effects |
| `worker.py`, `project.py` | Handle processes and git |
| `record.py` | Records real inputs from your tests |
| `pin.py` | Writes the examples as pytest tests |
| `agent.py` | Tells an AI assistant what its change did |

It has no dependencies. Run the tests with `uv run pytest`.

MIT licence. Made by Dima Livak.
