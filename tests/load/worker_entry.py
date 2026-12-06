"""A worker process for the load tests (ticket 57): the production shape, on the real clock.

Run as `python -m tests.load.worker_entry`, configured by the environment:

  DATABASE_URL    the owner URL of the load test's database (the engine roles are derived from it)
  SECRET_KEYS     the development keyring (tests/faults/support.py sets it the same way)
  AW_WORKER_ID    the worker id
  AW_CONCURRENCY  Steps in flight in this process (production: WORKER_CONCURRENCY=4)

It runs Worker.run_forever with its own engines and pool, as one production worker process does,
and exits 0 on SIGTERM after its in-flight Steps finish (the production shutdown path, ticket 25).
No fake clock is installed: app_now() is clock_timestamp().
"""

import asyncio
import os
import signal

from autoworkflows.engine.worker import Worker
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.settings import DEV_SECRET_KEYS, Settings
from tests.faults.worker_entry import build_registry


async def run() -> None:
    settings = Settings(_env_file=None, database_url=os.environ["DATABASE_URL"])  # type: ignore[call-arg]
    worker_engine = build_engine(settings.engine_database_url)
    api_engine = build_engine(settings.api_database_url)
    expressions = Expressions()
    worker = Worker(
        worker_engine,
        api_engine,
        build_registry(),
        expressions,
        Keyring.parse(DEV_SECRET_KEYS),
        worker_id=os.environ["AW_WORKER_ID"],
        concurrency=int(os.environ["AW_CONCURRENCY"]),
        quotas=settings.quotas(),
        public_base_url=settings.public_base_url,
        settings=settings,
    )
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    try:
        await worker.run_forever(stop)
    finally:
        await worker.aclose()
        expressions.close()
        await worker_engine.dispose()
        await api_engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
