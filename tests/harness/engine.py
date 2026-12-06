"""In-process engine driver for seam A tests.

`run_until_idle` repeatedly calls Worker.run_once, which is the same claim, execute and complete
code the production worker runs. A test drives it and then reads the results through the API.
"""

from autoworkflows.engine.worker import Worker
from autoworkflows.nodes.registry import NodeRegistry
from tests.harness.database import TestDatabase

MAX_STEPS = 10_000


class EngineHarness:
    def __init__(self, db: TestDatabase, registry: NodeRegistry) -> None:
        self._db = db
        self._registry = registry
        self._worker = Worker(db.engine_engine, registry, worker_id="harness")

    @property
    def worker(self) -> Worker:
        return self._worker

    def new_worker(self, name: str) -> Worker:
        """A separate worker on the same engine and registry, for concurrency tests."""
        return Worker(self._db.engine_engine, self._registry, worker_id=name)

    async def run_until_idle(self, max_steps: int = MAX_STEPS) -> int:
        """Drain every claimable Step. Returns how many Steps were processed."""
        processed = 0
        while await self._worker.run_once():
            processed += 1
            if processed > max_steps:
                raise AssertionError(f"more than {max_steps} steps: a graph is not terminating")
        return processed


async def drain(worker: Worker, max_steps: int = MAX_STEPS) -> int:
    """Run one worker until it finds nothing to claim. Returns how many Steps it processed."""
    processed = 0
    while await worker.run_once():
        processed += 1
        if processed > max_steps:
            raise AssertionError(f"more than {max_steps} steps: a graph is not terminating")
    return processed
