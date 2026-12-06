"""Named failpoints for process-level fault tests (seam B, tests/faults/).

`failpoint(name)` is a no-op unless the environment variable FAILPOINTS lists the name. The format
is a comma-separated list of `name=kill` or `name=kill@N`, where N is the hit that fires (1 by
default). `kill` sends SIGKILL to this process, so no `finally`, no commit and no flush runs:
exactly what a crashed worker leaves behind.

Production never sets FAILPOINTS. The variable is read at each call, so a test process that
never sets it pays one dictionary lookup per failpoint.
"""

import os
import signal
from typing import Final

ENV_VAR: Final = "FAILPOINTS"

# Hits per failpoint name in this process.
_hits: dict[str, int] = {}


def _armed(name: str) -> int | None:
    """The hit number that kills this process at `name`, or None when the name is not armed."""
    spec = os.environ.get(ENV_VAR, "")
    for entry in spec.split(","):
        entry = entry.strip()
        if not entry:
            continue
        armed_name, _, action = entry.partition("=")
        if armed_name.strip() != name:
            continue
        kill_at, _, hit = action.strip().partition("@")
        if kill_at != "kill":
            raise ValueError(f"unknown failpoint action {action!r} for {name!r}")
        return int(hit) if hit else 1
    return None


def failpoint(name: str) -> None:
    """Crash the process here if FAILPOINTS arms `name` and this is the armed hit."""
    target = _armed(name)
    if target is None:
        return
    _hits[name] = _hits.get(name, 0) + 1
    if _hits[name] == target:
        os.kill(os.getpid(), signal.SIGKILL)


def reset_hits() -> None:
    """Forget the hit counts. For tests that run several armed scenarios in one process."""
    _hits.clear()
