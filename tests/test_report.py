import pytest

from usedto.explore import Result
from usedto.project import FileReport, Report
from usedto.report import summary


@pytest.mark.parametrize("states, text", [
    ([], "No changed Python functions to compare."),
    (["same", "same"], "No difference found in 2 changed functions."),
    (["untested"], "1 changed function could not be tested."),
    (["changed", "same", "untested"],
     "1 of 3 changed functions behaves differently, no difference found in 1, 1 could not be tested."),
])  # fmt: skip
def test_summary(states, text):
    results = [Result(f"f{i}", "", s) for i, s in enumerate(states)]
    assert summary(Report("a", "b", [FileReport("x.py", results)])) == text
