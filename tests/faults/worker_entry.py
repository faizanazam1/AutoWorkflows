"""Worker subprocess for the seam B fault tests (tests/faults/).

Run as `python -m tests.faults.worker_entry`, configured by the environment:

  DATABASE_URL  the owner URL of the test database; the aw_engine and aw_api URLs are derived
                from it, as the app does (infra/settings.py)
  AW_FAKE_NOW   the database clock this process uses (ISO 8601, UTC). The test process moves its
                own clock with advance_time; this process keeps the instant it started with,
                and is expected to die before time matters.
  FAILPOINTS    optional, see infra/failpoints.py
  AW_WORKER_ID  optional worker id
  AW_HEARTBEAT_INTERVAL_S  optional heartbeat interval (default 10 s, as in production); the
                crash tests shorten it so a Step that sleeps meets the heartbeat before it ends

It drains the queue one Step at a time until nothing is claimable, then exits 0. A failpoint
that fires SIGKILLs it first, so the exit code is -9.
"""

import asyncio
import os
from datetime import datetime

from autoworkflows.engine.worker import Worker
from autoworkflows.infra.clock import FakeClock
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.settings import DEV_SECRET_KEYS, Settings
from autoworkflows.nodes.registry import NodeRegistry, default_registry
from tests.harness.nodes import EchoNode, HookNode, LoggerNode, ScriptedNode


def build_registry() -> NodeRegistry:
    """The production Node types plus the test-only ones, as the test fixtures register them."""
    registry = NodeRegistry()
    for node_cls in default_registry.types():
        registry.register(node_cls)
    for node_cls in (ScriptedNode, EchoNode, LoggerNode, HookNode):
        registry.register(node_cls)
    return registry


async def drain_queue() -> None:
    settings = Settings(_env_file=None, database_url=os.environ["DATABASE_URL"])  # type: ignore[call-arg]
    clock = FakeClock(datetime.fromisoformat(os.environ["AW_FAKE_NOW"]))
    worker_engine = build_engine(settings.engine_database_url, fake_clock=clock)
    api_engine = build_engine(settings.api_database_url, fake_clock=clock)
    expressions = Expressions()
    worker = Worker(
        worker_engine,
        api_engine,
        build_registry(),
        expressions,
        Keyring.parse(DEV_SECRET_KEYS),
        worker_id=os.environ.get("AW_WORKER_ID", f"proc-{os.getpid()}"),
        concurrency=1,
        quotas=settings.quotas(),
        public_base_url=settings.public_base_url,
        heartbeat_interval_s=float(os.environ.get("AW_HEARTBEAT_INTERVAL_S", "10")),
    )
    try:
        while await worker.run_once():
            pass
    finally:
        await worker.aclose()
        expressions.close()
        await worker_engine.dispose()
        await api_engine.dispose()


if __name__ == "__main__":
    asyncio.run(drain_queue())
