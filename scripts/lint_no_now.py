"""Reject `now()` and `CURRENT_TIMESTAMP` in application SQL (ADR-0008).

Queries compare times against app_now(), never now() or CURRENT_TIMESTAMP, so that one
clock controls leases, deadlines, backoff and cron. Python's datetime.now() is not matched.
A line containing `# allow-now` is an explicit exception.

Usage: uv run python scripts/lint_no_now.py
"""

import re
import sys
from collections.abc import Iterable
from pathlib import Path

PATTERN = re.compile(r"CURRENT_TIMESTAMP|(?<![\w.])now\s*\(\s*\)", re.IGNORECASE)
ALLOW_COMMENT = "# allow-now"
REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOT = REPO_ROOT / "src"


def find_violations(text: str) -> list[tuple[int, str]]:
    """Return (1-based line number, line) for every line that uses a forbidden clock call."""
    hits = []
    for number, line in enumerate(text.splitlines(), start=1):
        if ALLOW_COMMENT in line:
            continue
        if PATTERN.search(line):
            hits.append((number, line.strip()))
    return hits


def source_files(root: Path) -> Iterable[Path]:
    yield from sorted(root.glob("**/*.py"))
    yield from sorted(root.glob("**/*.sql"))


def scan(root: Path) -> list[str]:
    problems = []
    for path in source_files(root):
        text = path.read_text(encoding="utf-8")
        for number, line in find_violations(text):
            problems.append(f"{path.relative_to(REPO_ROOT)}:{number}: {line}")
    return problems


def main() -> int:
    problems = scan(SOURCE_ROOT)
    for problem in problems:
        print(problem)
    if problems:
        print(f"{len(problems)} forbidden now()/CURRENT_TIMESTAMP use(s); use app_now().")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
