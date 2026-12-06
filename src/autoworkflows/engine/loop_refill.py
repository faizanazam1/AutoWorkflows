"""The `loop_refill` Job: start the next children of a Loop Step (ticket 52, spec "Durable waits,
Loops and Sub-workflows").

Each Child Run of a Loop that finishes while items remain enqueues one of these (runs/children.py).
The work is in runs/children.py `refill_loop_step`, which locks the parent Run and Step before it
counts the open children, so the concurrency window holds however many refills run.
"""

import uuid

from autoworkflows.engine.jobs import JobContext
from autoworkflows.runs.children import LOOP_REFILL_KIND, refill_loop_step

KIND = LOOP_REFILL_KIND


async def refill_loop(ctx: JobContext) -> None:
    async with ctx.engine.begin() as conn:
        await refill_loop_step(
            conn,
            parent_run_id=uuid.UUID(ctx.payload["run_id"]),
            parent_step_id=uuid.UUID(ctx.payload["step_id"]),
            catalog=ctx.catalog,
            quotas=ctx.quotas,
            space=ctx.space,
        )
