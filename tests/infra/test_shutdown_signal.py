"""SIGTERM stops the worker at once (ticket 25).

Under uvicorn, lifespan shutdown runs only after open HTTP connections close, and an SSE stream can
stay open for minutes. The worker must stop claiming when the signal arrives, not then, so the
lifespan chains a handler that sets `stop` in front of uvicorn's own.
"""

import asyncio
import os
import signal
from types import FrameType

from autoworkflows.infra.shutdown import stop_on_signals


async def test_sigterm_sets_stop_and_still_calls_the_previous_handler() -> None:
    seen: list[int] = []

    def previous(sig: int, _frame: FrameType | None) -> None:
        seen.append(sig)

    original = signal.signal(signal.SIGTERM, previous)
    try:
        stop = asyncio.Event()
        with stop_on_signals(stop, (signal.SIGTERM,)):
            os.kill(os.getpid(), signal.SIGTERM)
            await asyncio.wait_for(stop.wait(), timeout=2)
            assert seen == [signal.SIGTERM]
        # Leaving the block puts the previous handler back.
        assert signal.getsignal(signal.SIGTERM) is previous
    finally:
        signal.signal(signal.SIGTERM, original)


async def test_a_default_previous_handler_is_not_called() -> None:
    """With no Python handler before it (SIG_DFL), only `stop` is set: the process must not die."""
    original = signal.signal(signal.SIGTERM, signal.SIG_DFL)
    try:
        stop = asyncio.Event()
        with stop_on_signals(stop, (signal.SIGTERM,)):
            os.kill(os.getpid(), signal.SIGTERM)
            await asyncio.wait_for(stop.wait(), timeout=2)
    finally:
        signal.signal(signal.SIGTERM, original)
