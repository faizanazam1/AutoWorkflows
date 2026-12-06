"""Failpoints are inert unless FAILPOINTS arms them, and `kill@N` fires on the Nth hit (ticket 24).

os.kill is replaced, so the test process survives: what is checked is which call would have
killed it. The real SIGKILL is exercised by the seam B tests in tests/faults/.
"""

import os
import signal
from collections.abc import Iterator

import pytest

from autoworkflows.infra import failpoints


@pytest.fixture
def kills(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[int, int]]]:
    """Records every os.kill instead of sending it."""
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(failpoints.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    monkeypatch.setattr(failpoints.os, "getpid", lambda: 4242)
    failpoints.reset_hits()
    yield sent
    failpoints.reset_hits()


def test_failpoints_do_nothing_when_the_environment_does_not_arm_them(
    monkeypatch: pytest.MonkeyPatch, kills: list[tuple[int, int]]
) -> None:
    monkeypatch.delenv("FAILPOINTS", raising=False)
    failpoints.failpoint("after_claim")
    assert kills == []


def test_a_failpoint_kills_the_process_on_its_first_hit_by_default(
    monkeypatch: pytest.MonkeyPatch, kills: list[tuple[int, int]]
) -> None:
    monkeypatch.setenv("FAILPOINTS", "after_claim=kill")
    failpoints.failpoint("after_claim")
    assert kills == [(4242, signal.SIGKILL)]


def test_kill_at_n_fires_on_the_nth_hit_only(
    monkeypatch: pytest.MonkeyPatch, kills: list[tuple[int, int]]
) -> None:
    monkeypatch.setenv("FAILPOINTS", "mid_completion_tx=kill@3, after_claim=kill")
    for _ in range(2):
        failpoints.failpoint("mid_completion_tx")
    failpoints.failpoint("after_claim")
    assert kills == [(4242, signal.SIGKILL)]  # after_claim, not mid_completion_tx
    failpoints.failpoint("mid_completion_tx")
    assert kills == [(4242, signal.SIGKILL), (4242, signal.SIGKILL)]


def test_an_unknown_action_is_refused_rather_than_ignored(
    monkeypatch: pytest.MonkeyPatch, kills: list[tuple[int, int]]
) -> None:
    monkeypatch.setenv("FAILPOINTS", "after_claim=sleep")
    with pytest.raises(ValueError, match="unknown failpoint action"):
        failpoints.failpoint("after_claim")
    assert kills == []
    assert os.environ["FAILPOINTS"] == "after_claim=sleep"
