"""In-process engine driver for seam A tests.

`run_until_idle` repeatedly calls Worker.run_once, which is the same claim, execute and complete
code the production worker runs. A test drives it and then reads the results through the API.
"""

from opentelemetry.sdk.trace import TracerProvider

from autoworkflows.engine.worker import Worker
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import SsrfPolicy
from autoworkflows.nodes.registry import NodeRegistry
from tests.harness.database import TestDatabase

MAX_STEPS = 10_000


class EngineHarness:
    """`http_policy` is the test SSRF policy (tests.harness.http_server.scripted_policy). It is
    the only way a test's workers reach the scripted server. `tracer_provider` (optional) is
    passed to every worker; None emits no spans."""

    def __init__(
        self,
        db: TestDatabase,
        registry: NodeRegistry,
        expressions: Expressions,
        http_policy: SsrfPolicy,
        keyring: Keyring,
        tracer_provider: TracerProvider | None = None,
    ) -> None:
        self._db = db
        self._registry = registry
        self._expressions = expressions
        self._http_policy = http_policy
        self._keyring = keyring
        self._tracer_provider = tracer_provider
        self._workers: list[Worker] = []
        self._worker = self.new_worker("harness")

    @property
    def worker(self) -> Worker:
        return self._worker

    def new_worker(self, name: str) -> Worker:
        """A separate worker on the same engine and registry, for concurrency tests."""
        worker = Worker(
            self._db.engine_engine,
            self._db.api_engine,
            self._registry,
            self._expressions,
            self._keyring,
            worker_id=name,
            http_policy=self._http_policy,
            tracer_provider=self._tracer_provider,
        )
        self._workers.append(worker)
        return worker

    async def aclose(self) -> None:
        """Close the HTTP clients of every worker this harness built."""
        for worker in self._workers:
            await worker.aclose()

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
