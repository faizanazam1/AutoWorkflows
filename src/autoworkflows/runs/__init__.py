"""Run lifecycle shared by api, triggers and engine (engine-design.md "Packages").

This package must not import api, engine or triggers (import-linter contract). It works on the
connection it is given; the caller decides the database role.
"""

from autoworkflows.runs.admission import admit_queued, lock_workflow
from autoworkflows.runs.creation import (
    ChildLink,
    ConcurrencyLimitReached,
    RunCreationError,
    RunQuotaReached,
    create_run,
)
from autoworkflows.runs.end import EndedRun, EndStatus, end_run
from autoworkflows.runs.replay import ReplayRefused, ReplayRequest, load_source_run

__all__ = [
    "ChildLink",
    "ConcurrencyLimitReached",
    "EndStatus",
    "EndedRun",
    "ReplayRefused",
    "ReplayRequest",
    "RunCreationError",
    "RunQuotaReached",
    "admit_queued",
    "create_run",
    "end_run",
    "load_source_run",
    "lock_workflow",
]
