"""No production code can loosen the SSRF guard (spec "Outbound integrations", ADR-0010).

The policy takes test_allow and resolver only from test fixtures. This scans src/ so that a
change which builds a looser policy in production fails here, not in a review.
"""

import re
from pathlib import Path

from autoworkflows.infra.http import STRICT_POLICY, SsrfPolicy

SRC = Path(__file__).resolve().parents[2] / "src"
GUARD_MODULE = SRC / "autoworkflows" / "infra" / "http.py"
# Every construction of SsrfPolicy, including a dataclasses.replace of one. The class statement
# itself is not a construction.
CONSTRUCTED = re.compile(r"(?<!class )\bSsrfPolicy\(")
# The one construction production code may make: the zero-argument default, in the guard module.
DEFAULT_CONSTRUCTION = re.compile(r"(?<!class )\bSsrfPolicy\(\)")
LOOSENING_KEYWORDS = re.compile(r"\b(test_allow|resolver)\s*=(?!=)")


def _sources() -> list[Path]:
    return sorted(path for path in SRC.rglob("*.py") if "__pycache__" not in path.parts)


def test_src_constructs_only_the_default_policy() -> None:
    offenders = []
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        allowed = len(DEFAULT_CONSTRUCTION.findall(text)) if path == GUARD_MODULE else 0
        extra = len(CONSTRUCTED.findall(text)) - allowed
        if extra:
            offenders.append(f"{path.relative_to(SRC)}: {extra} construction(s)")
    assert offenders == []


def test_src_never_sets_the_allowlist_or_the_resolver() -> None:
    offenders = []
    for path in _sources():
        if path == GUARD_MODULE:
            continue
        for match in LOOSENING_KEYWORDS.finditer(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(SRC)}: {match.group(0)}")
    assert offenders == []


def test_the_strict_policy_is_the_default_and_has_no_allowlist() -> None:
    assert SsrfPolicy() == STRICT_POLICY
