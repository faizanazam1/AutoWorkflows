import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_lint() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "lint_no_now", REPO_ROOT / "scripts" / "lint_no_now.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lint = _load_lint()


@pytest.mark.parametrize(
    "sample",
    [
        "SELECT now()",
        "WHERE available_at <= now( )",
        "select NOW()",
        "DEFAULT CURRENT_TIMESTAMP",
        "current_timestamp",
        "x = (now())",
        "# a comment that mentions now() is still checked",
    ],
)
def test_flags_sql_clock_calls(sample: str) -> None:
    assert lint.find_violations(sample) != []


@pytest.mark.parametrize(
    "sample",
    [
        "SELECT app_now()",
        "SELECT clock_timestamp()",
        "now = datetime.now()",
        "deadline = clock.now()",
        "def now(self) -> datetime:",
        "knownow()",
        "snow()",
        "SELECT now()  # allow-now",
    ],
)
def test_allows_other_clocks_and_escaped_lines(sample: str) -> None:
    assert lint.find_violations(sample) == []


def test_reports_line_numbers() -> None:
    text = "SELECT 1\n\nWHERE t <= now()\n"
    assert lint.find_violations(text) == [(3, "WHERE t <= now()")]


def test_source_tree_is_clean() -> None:
    assert lint.scan(lint.SOURCE_ROOT) == []
