# usedto

`git diff` shows which lines changed. `usedto` shows what your code **used to** do, and what it does now.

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
  ? save  not tested: it would touch the outside world (writing a file)

1 of 3 changed functions behaves differently, no difference found in 1, 1 could not be tested.
```

It takes every Python function you changed, runs the old and the new version on the same inputs, and shows the smallest input on which they stop agreeing, and the edit that caused it. You do not write any tests for it. It is meant for reviewing code you did not write yourself, which today is often code from an AI assistant.

![The web page: two versions of a function side by side, and below them the calls that now give a different result](docs/demo.png)

## Try it

**On your project.** You need Python 3.11 or newer, and git.

```bash
pip install git+https://github.com/plompee/usedto
usedto                       # your uncommitted changes
usedto main                  # your working copy against main
usedto main...my-branch      # what a branch changes
usedto --tests "pytest -q"   # also use the real inputs your tests send
usedto --check               # exit code 1 if any behaviour changed, for refactors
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
2. **Make inputs.** They come from type hints, from how the code uses each value, and from numbers and strings written in the code, because limits and special cases are usually there. It can also make files to read, open streams, regular expression matches, small functions, and objects that had other methods called first. Kinds of input that work are used more often. With `--tests`, the arguments your own tests send are recorded and used first.
3. **Search.** Both versions run in separate processes. An input that reaches new lines in either one is kept and changed a little to make the next inputs. This is how it finds differences that need two unusual values together.
   If that shows nothing, the same is done with functions that call the changed one.
4. **Compare.** Return values, errors, printed text and changes to the arguments all count. Every difference is run again, and results that vary from run to run are left out.
5. **Boil down.** Each difference is shrunk to the simplest input that still takes the same route through the code.

6. **Find the reason.** Each edit is undone on its own and the example is run again. If the old result comes back and other results stay as they were, that edit is named. If a few others move too, it says "probably". If no single edit explains it, it gives no reason.

While your code runs on made-up inputs, writing files, starting programs and opening connections are refused. This prevents accidents. It is not a sandbox, so do not run it on code you would not run yourself.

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

It still misses about a third. Some of those change nothing that can be seen, such as `return` instead of `return None`. Most of the others need an input it could not make, such as a valid binary file, or code that only runs on Windows. I have not measured it on real pull requests yet.

Every case is in [`results`](results). To repeat it: `python tools/measure.py --fresh --per-module 12 --seconds 3`, and the same with `--final`.

## Speed

A function whose behaviour changed usually takes a few seconds. If no difference turns up, the search goes on for ten seconds, and then tries up to six functions that use the changed one, for five seconds each. `--seconds 2` makes it quicker and less thorough. Several functions are compared at the same time.

## Limits

- "No difference found" is evidence, not proof.
- Functions that need a database, a network or a file to write cannot be tested. Neither can objects that are hard to build, unless your tests use them and you pass `--tests`.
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

It has no dependencies. Run the tests with `uv run pytest`.

MIT licence. Made by Dima Livak.
