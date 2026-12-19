"""The worker runtime: claim, execute and complete Steps (engine-design.md "Worker runtime").

run_once claims and runs one Step. run_forever keeps up to `concurrency` Steps in flight. It
sleeps on a NOTIFY `step_ready` (received on a dedicated LISTEN connection) and falls back to
polling every 5 s, or sooner when a waiting Step comes due.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, cast

import asyncpg  # pyright: ignore[reportMissingTypeStubs]
from opentelemetry.sdk.trace import TracerProvider
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.engine import cancel_run, loop_refill, poll_trigger, reencrypt, scheduler
from autoworkflows.engine.email import EmailService
from autoworkflows.engine.heartbeat import HEARTBEAT_INTERVAL_S
from autoworkflows.engine.jobs import (
    ClaimedJob,
    JobContext,
    LostLease,
    claim_job,
    complete_job,
    enqueue_hourly_prune,
    renew_job_lease,
)
from autoworkflows.engine.outbound import OutboundHttp
from autoworkflows.engine.queue import ClaimedStep, claim_step, next_due_seconds, queue_depth
from autoworkflows.engine.retention import prune
from autoworkflows.engine.runtime import run_claimed_step
from autoworkflows.infra import metrics
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import GuardedHttpClient, SsrfPolicy, policy_for
from autoworkflows.infra.logging_setup import step_context
from autoworkflows.infra.settings import Settings
from autoworkflows.infra.tracing import RunTracing
from autoworkflows.nodes.registry import NodeRegistry, RegistryCatalog
from autoworkflows.runs.error_workflow import ErrorWorkflowContext

logger = logging.getLogger("autoworkflows.engine.worker")

STEP_READY_CHANNEL = "step_ready"
FALLBACK_POLL_S = 5.0
# How often every worker runs the scheduler loop (ADR-0004): timeouts, and enqueueing Jobs.
SCHEDULER_INTERVAL_S = 1.0
# How often the scheduler loop reads the Steps per status for the queue_depth gauge (ticket 56).
QUEUE_DEPTH_INTERVAL_S = 30.0
# Floor for a sleep computed from a due time, so a due-now Step cannot spin the loop.
MIN_SLEEP_S = 0.01

# The system Job kinds this worker runs. A kind not listed here fails its Job.
_JOB_HANDLERS: dict[str, Callable[[JobContext], Awaitable[None]]] = {
    "prune": prune,
    reencrypt.KIND: reencrypt.reencrypt_credentials,
    cancel_run.KIND: cancel_run.cancel_child_run,
    poll_trigger.KIND: poll_trigger.poll_trigger,
    loop_refill.KIND: loop_refill.refill_loop,
}
# Only used when a caller builds a Worker without settings (tests of the Worker alone).
_UNUSED_DATABASE_URL = "postgresql+asyncpg://unused/unused"


def _listener_kwargs(url: URL) -> dict[str, Any]:
    """Connection arguments for asyncpg, taken from the SQLAlchemy URL (no DSN string quoting)."""
    return {
        "host": url.host,
        "port": url.port,
        "user": url.username,
        "password": url.password,
        "database": url.database,
    }


async def _open_listener(url: URL) -> Any:
    """A dedicated asyncpg connection for LISTEN. asyncpg has no type information, so its calls
    are confined to this function and to the listener it returns."""
    connection = await asyncpg.connect(**_listener_kwargs(url))  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return cast(Any, connection)


class Worker:
    """`engine_engine` (role aw_engine) runs the queue. `api_engine` (role aw_api) is what
    executors use to read tenant data such as credentials, under RLS. `keyring` decrypts them."""

    def __init__(
        self,
        engine_engine: AsyncEngine,
        api_engine: AsyncEngine,
        registry: NodeRegistry,
        expressions: Expressions,
        keyring: Keyring,
        worker_id: str,
        concurrency: int | None = None,
        *,
        http_policy: SsrfPolicy | None = None,
        tracer_provider: TracerProvider | None = None,
        email: EmailService | None = None,
        heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
        public_base_url: str,
        settings: Settings | None = None,
    ) -> None:
        """`tracer_provider` (built by infra.tracing.new_tracer_provider) turns on Run spans. None
        (the default) emits none. `email` is the Workflow email service (None: Email Nodes fail).
        `public_base_url` is for the Error workflow Run a failed Root Run starts (ticket 29).
        `concurrency` (default: the `worker_concurrency` setting, 16) is how many Steps run at
        once. `http_policy` (default: the one `http_strict_network` selects) is the outbound HTTP
        guard."""
        # The retention, the prune batch size and the defaults above come from these settings.
        self._settings = (
            settings
            if settings is not None
            else Settings(_env_file=None, database_url=_UNUSED_DATABASE_URL)  # type: ignore[call-arg]
        )
        if concurrency is None:
            concurrency = self._settings.worker_concurrency
        if concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        if http_policy is None:
            http_policy = policy_for(self._settings.http_strict_network)
        self._engine = engine_engine
        self._api_engine = api_engine
        self._keyring = keyring
        self._registry = registry
        self._expressions = expressions
        self._worker_id = worker_id
        self._concurrency = concurrency
        # One guarded client per worker. The policy is permissive unless HTTP_STRICT_NETWORK is
        # set; test fixtures pass their own.
        self._http = OutboundHttp(GuardedHttpClient(http_policy))
        self._http_policy = http_policy
        self._tracing = RunTracing(tracer_provider) if tracer_provider is not None else None
        self._email = email
        self._heartbeat_interval_s = heartbeat_interval_s
        self._public_base_url = public_base_url
        self._error_workflow = ErrorWorkflowContext(
            catalog=RegistryCatalog(registry),
            public_base_url=public_base_url,
        )
        # Set once run_forever is LISTENing, so a caller can avoid a missed NOTIFY.
        self.listening = asyncio.Event()

    @property
    def worker_id(self) -> str:
        return self._worker_id

    async def aclose(self) -> None:
        """Release the outbound HTTP client. Call after run_forever and every run_once return."""
        await self._http.aclose()

    async def run_once(self) -> bool:
        """Claim and execute one Step, or one Job when no Step is claimable. False when neither
        is claimable."""
        claimed = await self._claim()
        if claimed is None:
            return False
        await self._execute(claimed)
        return True

    async def run_job_once(self) -> bool:
        """Claim and execute one Job, ignoring Steps. The harness uses it to drive Jobs alone."""
        async with self._engine.begin() as conn:
            job = await claim_job(conn, self._worker_id)
        if job is None:
            return False
        await self._run_job(job)
        return True

    async def enqueue_scheduled_jobs(self) -> bool:
        """Insert this hour's `prune` Job if it is not queued yet (ADR-0004: any worker may). True
        when this call inserted it. The scheduler loop calls it every tick; the harness calls it
        directly."""
        async with self._engine.begin() as conn:
            return await enqueue_hourly_prune(conn)

    async def scheduler_tick(self) -> int:
        """End the overdue Runs this worker can lock (ticket 27). Returns how many it ended."""
        return await scheduler.scheduler_tick(self._engine, error_workflow=self._error_workflow)

    async def enqueue_credential_reencryption(self) -> bool:
        """Insert the `reencrypt_credentials` Job when a credential or the canary is on an older
        key version (ticket 33). True when this call inserted it. run_forever calls it at start."""
        async with self._engine.begin() as conn:
            return await reencrypt.enqueue_if_needed(conn, self._keyring)

    async def run_forever(self, stop: asyncio.Event) -> None:
        await self.enqueue_credential_reencryption()
        listener = await _open_listener(self._engine.url)
        wake = asyncio.Event()

        def _on_notify(*_args: object) -> None:
            wake.set()

        # The scheduler loop runs beside the step loop in every worker process (ADR-0004). Each
        # tick is one transaction per Run, so cancelling it at shutdown rolls back at most one.
        scheduler_task = asyncio.create_task(self._scheduler_loop(stop), name="scheduler")
        try:
            await listener.add_listener(STEP_READY_CHANNEL, _on_notify)  # pyright: ignore[reportUnknownMemberType]
            self.listening.set()
            await self._loop(stop, wake)
        finally:
            scheduler_task.cancel()
            await asyncio.gather(scheduler_task, return_exceptions=True)
            await listener.close()  # pyright: ignore[reportUnknownMemberType]

    async def _scheduler_loop(self, stop: asyncio.Event) -> None:
        """Every SCHEDULER_INTERVAL_S: end overdue Runs, and make sure this hour's prune Job
        exists. A failed tick is logged and the loop carries on."""
        next_depth_at = 0.0
        while not stop.is_set():
            try:
                await self.scheduler_tick()
                await self.enqueue_scheduled_jobs()
                if time.monotonic() >= next_depth_at:
                    next_depth_at = time.monotonic() + QUEUE_DEPTH_INTERVAL_S
                    await self.observe_queue_depth()
            except Exception:
                logger.exception("worker %s scheduler tick failed", self._worker_id)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=SCHEDULER_INTERVAL_S)

    async def _loop(self, stop: asyncio.Event, wake: asyncio.Event) -> None:
        in_flight: set[asyncio.Task[None]] = set()
        stop_wait = asyncio.ensure_future(stop.wait())
        try:
            while not stop.is_set():
                # Clear before claiming: a NOTIFY that lands after this point sets wake again,
                # so no wake-up is lost between the claim and the wait below.
                wake.clear()
                idle = False
                while len(in_flight) < self._concurrency and not stop.is_set():
                    claimed = await self._claim()
                    if claimed is None:
                        idle = True
                        break
                    in_flight.add(asyncio.create_task(self._process(claimed)))

                if idle:
                    timeout = await self._sleep_for()
                else:
                    timeout = FALLBACK_POLL_S
                wake_wait = asyncio.ensure_future(wake.wait())
                done, _pending = await asyncio.wait(
                    {wake_wait, stop_wait, *in_flight},
                    timeout=timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                wake_wait.cancel()
                in_flight.difference_update(done)
        finally:
            stop_wait.cancel()
            await self._drain(in_flight)

    async def _drain(self, in_flight: set[asyncio.Task[None]]) -> None:
        """Wait up to `shutdown_grace_s` for the Steps and Jobs in flight, so those that finish
        commit their results. The ones still running at the deadline are abandoned: cancelled
        with no completion written. Their heartbeat stops with them, so the lease lapses and
        another worker recovers the Step (ticket 25, engine-design.md "Leases")."""
        if not in_flight:
            return
        try:
            await asyncio.wait(in_flight, timeout=self._settings.shutdown_grace_s)
        finally:
            abandoned = [task for task in in_flight if not task.done()]
            for task in abandoned:
                task.cancel()
            if abandoned:
                logger.warning(
                    "worker %s abandoned %d running step(s) at the shutdown deadline; "
                    "their leases will lapse",
                    self._worker_id,
                    len(abandoned),
                )
            await asyncio.gather(*in_flight, return_exceptions=True)

    async def _claim(self) -> ClaimedStep | ClaimedJob | None:
        """A Step if one is claimable, otherwise a Job. Steps are drained first."""
        async with self._engine.begin() as conn:
            step = await claim_step(conn, self._worker_id)
            if step is None:
                return await claim_job(conn, self._worker_id)
        # Recorded after the claim commits, so a rolled-back claim is not counted.
        if step.available_at is not None and step.claimed_at is not None:
            lag_s = (step.claimed_at - step.available_at).total_seconds()
            metrics.step_claimed(lag_s)
        return step

    async def observe_queue_depth(self) -> None:
        """Read the Steps per status and publish them to the queue_depth gauge (one cheap GROUP
        BY). The scheduler loop calls it every QUEUE_DEPTH_INTERVAL_S, not every tick."""
        async with self._engine.connect() as conn:
            metrics.set_queue_depth(await queue_depth(conn))

    async def _execute(self, claimed: ClaimedStep | ClaimedJob) -> None:
        if isinstance(claimed, ClaimedJob):
            await self._run_job(claimed)
        else:
            await self._run(claimed)

    async def _run_job(self, job: ClaimedJob) -> None:
        """Run a Job's handler under its lease, then complete it fenced on that lease. A handler
        error fails the Job with its message. A lost lease drops the result."""
        handler = _JOB_HANDLERS.get(job.kind)
        error: str | None = None
        try:
            if handler is None:
                error = f"unknown job kind {job.kind!r}"
            else:
                await handler(
                    JobContext(
                        payload=job.payload,
                        engine=self._engine,
                        batch_size=self._settings.prune_batch_size,
                        retention_days=self._settings.retention_days,
                        renew=lambda: self._renew_job(job),
                        keyring=self._keyring,
                        api_engine=self._api_engine,
                        http=self._http,
                        policy=self._http_policy,
                        expressions=self._expressions,
                        catalog=self._error_workflow.catalog,
                    )
                )
        except LostLease:
            logger.warning("worker %s lost the lease of job %s", self._worker_id, job.id)
            return
        except Exception as exc:
            logger.exception("job %s (%s) failed", job.id, job.kind)
            error = f"{type(exc).__name__}: {exc}"
        async with self._engine.begin() as conn:
            await complete_job(conn, job, error=error)

    async def _renew_job(self, job: ClaimedJob) -> None:
        async with self._engine.begin() as conn:
            if not await renew_job_lease(conn, job):
                raise LostLease()

    async def _run(self, claimed: ClaimedStep) -> None:
        # Every log line emitted while the Step runs carries its run_id, step_id and trace_id
        # (the Attempt number is added by the runtime once the Attempt begins).
        with step_context(claimed.run_id, claimed.id):
            await run_claimed_step(
                self._engine,
                self._api_engine,
                self._keyring,
                self._registry,
                self._expressions,
                self._http,
                claimed,
                self._tracing,
                email=self._email,
                policy=self._http_policy,
                heartbeat_interval_s=self._heartbeat_interval_s,
                error_workflow=self._error_workflow,
                public_base_url=self._public_base_url,
            )

    async def _process(self, claimed: ClaimedStep | ClaimedJob) -> None:
        try:
            await self._execute(claimed)
        except Exception:
            # The Step keeps its lease and is recovered by lease expiry (ticket 24).
            logger.exception("worker %s failed while running step %s", self._worker_id, claimed.id)

    async def _sleep_for(self) -> float:
        """Seconds to sleep when idle: the earlier of the next due `available_at` and 5 s."""
        async with self._engine.connect() as conn:
            due = await next_due_seconds(conn)
        if due is None:
            return FALLBACK_POLL_S
        return min(FALLBACK_POLL_S, max(due, MIN_SLEEP_S))
