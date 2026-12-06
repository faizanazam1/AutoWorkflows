"""The `cancel_run` Job: end one Child Run because its parent ended (ticket 53, spec
"Cancellation, Replay and Re-run", engine-design.md "Lock order").

The parent's cancel transaction enqueues this Job per open Child Run (runs/children.py). The Job
takes only its child's Run lock, through end_run: the child's Steps are cancelled, its own Child
Runs get Jobs in turn, and a parent Step that waits on it is not touched, because the parent is
already terminal. A child that is already terminal is left alone, so a repeated run is a no-op.
"""

import uuid

from autoworkflows.engine.jobs import JobContext
from autoworkflows.infra import metrics
from autoworkflows.runs.children import CANCEL_RUN_KIND
from autoworkflows.runs.end import end_run

KIND = CANCEL_RUN_KIND


async def cancel_child_run(ctx: JobContext) -> None:
    run_id = uuid.UUID(ctx.payload["run_id"])
    async with ctx.engine.begin() as conn:
        ended = await end_run(conn, run_id=run_id, status="cancelled")
    if ended is not None and ended.ended:
        metrics.run_finished("cancelled")
