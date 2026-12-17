"""Production code picks one of two fixed network policies (spec "Outbound integrations").

The permissive policy (the default) and the strict one are the only policies production builds,
both in the guard module. `test_allow` and `resolver` come only from test fixtures. This scans
src/ so that a change which builds another policy in production fails here, not in a review.
"""

import re
from pathlib import Path

from autoworkflows.infra.http import PERMISSIVE_POLICY, STRICT_POLICY, SsrfPolicy, policy_for

SRC = Path(__file__).resolve().parents[2] / "src"
GUARD_MODULE = SRC / "autoworkflows" / "infra" / "http.py"
# Every construction of SsrfPolicy, including a dataclasses.replace of one. The class statement
# itself is not a construction.
CONSTRUCTED = re.compile(r"(?<!class )\bSsrfPolicy\(")
# The two constructions production code may make, in the guard module: the strict default and the
# permissive policy.
DEFAULT_CONSTRUCTION = re.compile(r"(?<!class )\bSsrfPolicy\((permissive=True)?\)")
LOOSENING_KEYWORDS = re.compile(r"\b(test_allow|resolver)\s*=(?!=)")


def _sources() -> list[Path]:
    return sorted(path for path in SRC.rglob("*.py") if "__pycache__" not in path.parts)


def test_src_constructs_only_the_two_fixed_policies() -> None:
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


def test_the_strict_policy_is_the_zero_argument_policy_and_has_no_allowlist() -> None:
    assert SsrfPolicy() == STRICT_POLICY
    assert not STRICT_POLICY.permissive


def test_the_setting_selects_the_policy() -> None:
    assert policy_for(strict_network=True) is STRICT_POLICY
    assert policy_for(strict_network=False) is PERMISSIVE_POLICY
    assert PERMISSIVE_POLICY.permissive
    assert PERMISSIVE_POLICY.test_allow == frozenset()
    assert PERMISSIVE_POLICY.resolver is None
