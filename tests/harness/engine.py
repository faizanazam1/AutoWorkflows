"""In-process engine driver for seam A tests.

`run_until_idle` repeatedly calls Worker.run_once, which is the same claim, execute and complete
code the production worker runs. A test drives it and then reads the results through the API.
"""

from opentelemetry.sdk.trace import TracerProvider

from autoworkflows.domain.quotas import Quotas
from autoworkflows.engine.email import EmailService
from autoworkflows.engine.heartbeat import HEARTBEAT_INTERVAL_S
from autoworkflows.engine.worker import Worker
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import SsrfPolicy
from autoworkflows.infra.settings import Settings
from autoworkflows.nodes.registry import NodeRegistry
from tests.harness.database import TestDatabase

MAX_STEPS = 10_000
# The settings defaults. Only the Error workflow Run reads them (its quota check).
DEFAULT_SETTINGS = Settings(
    _env_file=None,  # type: ignore[call-arg]
    database_url="postgresql+asyncpg://unused/unused",
)
DEFAULT_QUOTAS = DEFAULT_SETTINGS.quotas()
PUBLIC_BASE_URL = "http://localhost:8000"


class EngineHarness:
    """`http_policy` is the test SSRF policy (tests.harness.http_server.scripted_policy). It is
    the only way a test's workers reach the scripted server. `tracer_provider` (optional) is
    passed to every worker; None emits no spans. `quotas` defaults to the settings defaults."""

    def __init__(
        self,
        db: TestDatabase,
        registry: NodeRegistry,
        expressions: Expressions,
        http_policy: SsrfPolicy,
        keyring: Keyring,
        tracer_provider: TracerProvider | None = None,
        email: EmailService | None = None,
        quotas: Quotas = DEFAULT_QUOTAS,
        settings: Settings | None = None,
    ) -> None:
        self._db = db
        # Read at each use (the space guard, the prune batch size), so a test may change them.
        self._settings = settings if settings is not None else DEFAULT_SETTINGS
        self._registry = registry
        self._expressions = expressions
        self._http_policy = http_policy
        self._keyring = keyring
        self._tracer_provider = tracer_provider
        self._email = email
        self._quotas = quotas
        self._workers: list[Worker] = []
        self._worker = self.new_worker("harness")

    @property
    def worker(self) -> Worker:
        return self._worker

    def new_worker(
        self,
        name: str,
        *,
        heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
        keyring: Keyring | None = None,
        settings: Settings | None = None,
        quotas: Quotas | None = None,
    ) -> Worker:
        """A separate worker on the same engine and registry, for concurrency tests. A test can
        shorten the heartbeat interval (ticket 24); production's is 10 s. `keyring` restarts the
        worker with another keyring (ticket 33); the default is the harness's own. `settings`
        (ticket 25) overrides the harness's, e.g. a short shutdown_grace_s. `quotas` overrides the
        harness's quotas, which the scheduler loop and the executors enforce."""
        worker = Worker(
            self._db.engine_engine,
            self._db.api_engine,
            self._registry,
            self._expressions,
            keyring if keyring is not None else self._keyring,
            worker_id=name,
            http_policy=self._http_policy,
            tracer_provider=self._tracer_provider,
            email=self._email,
            quotas=quotas if quotas is not None else self._quotas,
            public_base_url=PUBLIC_BASE_URL,
            heartbeat_interval_s=heartbeat_interval_s,
            settings=settings if settings is not None else self._settings,
        )
        self._workers.append(worker)
        return worker

    async def aclose(self) -> None:
        """Close the HTTP clients of every worker this harness built."""
        for worker in self._workers:
            await worker.aclose()

    async def run_until_idle(self, max_steps: int = MAX_STEPS) -> int:
        """Drain every claimable Step and Job (Steps first, as the worker does). Returns how many
        were processed. Each iteration runs one scheduler tick first, as the worker's loop does, so
        overdue Runs are ended as time moves. Jobs are only enqueued by enqueue_scheduled_jobs."""
        processed = 0
        while True:
            await self._worker.scheduler_tick()
            if not await self._worker.run_once():
                break
            processed += 1
            if processed > max_steps:
                raise AssertionError(f"more than {max_steps} steps: a graph is not terminating")
        return processed

    async def scheduler_tick(self) -> int:
        """One scheduler tick on the harness's worker: ends the overdue Runs. Returns how many."""
        return await self._worker.scheduler_tick()

    async def run_jobs_until_idle(self, max_jobs: int = MAX_STEPS) -> int:
        """Drain every claimable Job and leave Steps alone. A test uses it to run prune while a
        Run is still in progress."""
        processed = 0
        while await self._worker.run_job_once():
            processed += 1
            if processed > max_jobs:
                raise AssertionError(f"more than {max_jobs} jobs: a Job is not terminating")
        return processed

    async def enqueue_scheduled_jobs(self) -> bool:
        """What an idle worker does (ADR-0004): insert this hour's prune Job if it is not queued.
        True when this call inserted it."""
        return await self._worker.enqueue_scheduled_jobs()


async def drain(worker: Worker, max_steps: int = MAX_STEPS) -> int:
    """Run one worker until it finds nothing to claim. Returns how many Steps it processed."""
    processed = 0
    while await worker.run_once():
        processed += 1
        if processed > max_steps:
            raise AssertionError(f"more than {max_steps} steps: a graph is not terminating")
    return processed
