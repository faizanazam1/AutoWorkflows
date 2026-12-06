"""The worker runtime: claim, execute and complete Steps (engine-design.md "Worker runtime").

run_once claims and runs one Step. run_forever keeps up to `concurrency` Steps in flight. It
sleeps on a NOTIFY `step_ready` (received on a dedicated LISTEN connection) and falls back to
polling every 5 s, or sooner when a waiting Step comes due.
"""

import asyncio
import logging
from typing import Any, cast

import asyncpg  # pyright: ignore[reportMissingTypeStubs]
from opentelemetry.sdk.trace import TracerProvider
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.domain.quotas import Quotas
from autoworkflows.engine.email import EmailService
from autoworkflows.engine.heartbeat import HEARTBEAT_INTERVAL_S
from autoworkflows.engine.outbound import OutboundHttp
from autoworkflows.engine.queue import ClaimedStep, claim_step, next_due_seconds
from autoworkflows.engine.runtime import run_claimed_step
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import STRICT_POLICY, GuardedHttpClient, SsrfPolicy
from autoworkflows.infra.tracing import RunTracing
from autoworkflows.nodes.registry import NodeRegistry, RegistryCatalog
from autoworkflows.runs.error_workflow import ErrorWorkflowContext

logger = logging.getLogger("autoworkflows.engine.worker")

STEP_READY_CHANNEL = "step_ready"
FALLBACK_POLL_S = 5.0
# Floor for a sleep computed from a due time, so a due-now Step cannot spin the loop.
MIN_SLEEP_S = 0.01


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
        concurrency: int = 4,
        *,
        http_policy: SsrfPolicy = STRICT_POLICY,
        tracer_provider: TracerProvider | None = None,
        email: EmailService | None = None,
        heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
        quotas: Quotas,
        public_base_url: str,
    ) -> None:
        """`tracer_provider` (built by infra.tracing.new_tracer_provider) turns on Run spans. None
        (the default) emits none. `email` is the Workflow email service (None: Email Nodes fail).
        `quotas` and `public_base_url` are for the Error workflow Run a failed Root Run starts
        (ticket 29)."""
        if concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        self._engine = engine_engine
        self._api_engine = api_engine
        self._keyring = keyring
        self._registry = registry
        self._expressions = expressions
        self._worker_id = worker_id
        self._concurrency = concurrency
        # One SSRF-guarded client per worker. Production always passes STRICT_POLICY (the
        # default); only test fixtures pass another policy.
        self._http = OutboundHttp(GuardedHttpClient(http_policy))
        self._tracing = RunTracing(tracer_provider) if tracer_provider is not None else None
        self._email = email
        self._heartbeat_interval_s = heartbeat_interval_s
        self._error_workflow = ErrorWorkflowContext(
            catalog=RegistryCatalog(registry), quotas=quotas, public_base_url=public_base_url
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
        """Claim, execute and complete one Step. False when nothing is claimable."""
        claimed = await self._claim()
        if claimed is None:
            return False
        await self._run(claimed)
        return True

    async def run_forever(self, stop: asyncio.Event) -> None:
        listener = await _open_listener(self._engine.url)
        wake = asyncio.Event()

        def _on_notify(*_args: object) -> None:
            wake.set()

        try:
            await listener.add_listener(STEP_READY_CHANNEL, _on_notify)  # pyright: ignore[reportUnknownMemberType]
            self.listening.set()
            await self._loop(stop, wake)
        finally:
            await listener.close()  # pyright: ignore[reportUnknownMemberType]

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

                timeout = await self._sleep_for() if idle else FALLBACK_POLL_S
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
            # Let Steps already executing finish and commit their results.
            if in_flight:
                await asyncio.gather(*in_flight, return_exceptions=True)

    async def _claim(self) -> ClaimedStep | None:
        async with self._engine.begin() as conn:
            return await claim_step(conn, self._worker_id)

    async def _run(self, claimed: ClaimedStep) -> None:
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
            heartbeat_interval_s=self._heartbeat_interval_s,
            error_workflow=self._error_workflow,
        )

    async def _process(self, claimed: ClaimedStep) -> None:
        try:
            await self._run(claimed)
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
