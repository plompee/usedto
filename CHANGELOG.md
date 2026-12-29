# Changes

## 0.4.0

- Understands projects of several files: classes and constants from other files are used to make inputs.
- `--write-tests FILE` keeps the old behaviour as pytest tests.
- Functions that write to a path they are given are compared by what they wrote. Before, they could not be tested.
- With `--tests`, inputs that use classes from the test files now work.
- Says when a change needs new arguments, or renames one that callers may pass by name.
- Makes stand-ins for protocols and abstract classes, and JSON text with the keys the code looks up.
- Can run before every commit with pre-commit.
- Fixed: arguments were passed by name although the example showed them by position, so a renamed argument could look like a difference.
- Fixed: after a forbidden action was stopped, code in a bare `except` or a `finally` ran without protection.
- Fixed: "it ran too long on every input" was sometimes said when only some inputs did.

## 0.3.0

- Shows 63% of the mistakes in the new measurement, where 0.2 showed 44%.
- Makes more kinds of input: files, streams, regular expression matches, functions, characters from all of Unicode, texts in common formats, texts that fit the patterns in the code, and stand-ins for unknown objects.
- Learns during the search which kinds of input work.
- Calls other methods of an object first, so that code depending on its state is reached.
- Tries the functions that use the changed one, if calling it directly shows nothing.
- Searches for up to 10 seconds per function instead of 3.
- Checks each difference eleven times, so that chance is not mistaken for a change.
- Building an object is now guarded too, and made-up numbers can no longer open or close the program's own files.

## 0.2.0

- Names the edit behind each difference, by undoing edits one at a time.
- About three times faster, and tries up to 6,000 inputs instead of 4,000.
- Gives the same answer every time for the same code. Before, the search depended on the order of Python sets.
- An object that cannot be printed no longer stops the whole run.

## 0.1.0

- First version.
