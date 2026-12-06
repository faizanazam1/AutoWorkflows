"""Stop the engine loops as soon as a shutdown signal arrives (ticket 25).

Uvicorn runs lifespan shutdown only after its open HTTP connections have closed, and an SSE stream
can stay open for minutes. Until then a worker in the same process would keep claiming Steps. The
lifespan therefore wraps the signal handler uvicorn installed: the wrapper sets `stop`, then calls
uvicorn's handler, so the server's own shutdown is unchanged.

Uvicorn installs its handlers before lifespan startup and restores the originals after shutdown,
so the wrapper lives exactly as long as the server.
"""

import asyncio
import contextlib
import signal
import threading
from collections.abc import Iterable, Iterator
from types import FrameType


@contextlib.contextmanager
def stop_on_signals(
    stop: asyncio.Event, signals: Iterable[int] = (signal.SIGTERM, signal.SIGINT)
) -> Iterator[None]:
    """Set `stop` when one of `signals` arrives, then run the handler that was there before.

    Must be entered on the event loop that waits on `stop`. Signal handlers can only be set from
    the main thread; elsewhere (a test client in a thread) this does nothing."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    loop = asyncio.get_running_loop()
    previous: dict[int, signal.Handlers | object] = {}

    def _handler(sig: int, frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(stop.set)
        before = previous[sig]
        # SIG_DFL and SIG_IGN are not callable; a default handler would kill the process.
        if callable(before):
            before(sig, frame)

    for sig in signals:
        previous[sig] = signal.signal(sig, _handler)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)  # type: ignore[arg-type]
