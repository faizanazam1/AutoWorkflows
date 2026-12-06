"""Per-Attempt log lines, buffered and flushed as Run events (spec "Data limits and storage").

An executor logs with `ctx.log(message, level=...)`, which is synchronous. `LogBuffer.add` keeps
the line in memory. Lines reach `run_events` through `flush`: a background flusher calls it
every FLUSH_INTERVAL_S while the executor runs, and the runtime calls it once more when the
Attempt ends, before the completion transaction.

Limits, per Attempt: 200 lines are kept, each at most 2048 bytes (longer lines end with
"…[truncated]"). The 201st line is replaced by one warning, "log limit reached (200 lines)", and
later lines are dropped. So an Attempt has at most 201 log events.

Redaction (engine/redaction.py) runs when a line is written, not when it is added, so a secret
fetched after the line was logged is still scrubbed. The scrub comes before the truncation, so a
cut cannot leave half a secret behind.
"""

import asyncio
import contextlib
import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.engine.redaction import Redactor
from autoworkflows.nodes.sdk import LogLevel
from autoworkflows.runs.events import NewEvent, append_events

logger = logging.getLogger("autoworkflows.engine.logs")

MAX_LINES_PER_ATTEMPT = 200
MAX_LINE_BYTES = 2048
FLUSH_INTERVAL_S = 0.25
TRUNCATION_MARK = "…[truncated]"
LIMIT_MESSAGE = f"log limit reached ({MAX_LINES_PER_ATTEMPT} lines)"
# A raw line is cut to this many characters before it is kept, so a huge line cannot exhaust
# memory. It is far longer than MAX_LINE_BYTES, so the redacted text is never cut short.
MAX_RAW_CHARS = 64 * 1024

_MARK_BYTES = len(TRUNCATION_MARK.encode("utf-8"))


def truncate_line(message: str) -> str:
    """The message, cut so its UTF-8 size is at most MAX_LINE_BYTES, ending in the marker.

    NUL characters are removed first: PostgreSQL cannot store them in JSON text.
    """
    message = message.replace("\x00", "")
    encoded = message.encode("utf-8")
    if len(encoded) <= MAX_LINE_BYTES:
        return message
    budget = MAX_LINE_BYTES - _MARK_BYTES
    # Cutting mid-character leaves a partial sequence, which errors="ignore" drops.
    head = encoded[:budget].decode("utf-8", errors="ignore")
    return head + TRUNCATION_MARK


class LogBuffer:
    """The log lines of one Attempt. All methods run on the event loop."""

    def __init__(
        self,
        *,
        run_id: uuid.UUID,
        workspace_id: uuid.UUID,
        step_id: uuid.UUID,
        node_key: str,
        attempt: int,
        redactor: Redactor | None = None,
    ) -> None:
        self._run_id = run_id
        self._workspace_id = workspace_id
        self._step_id = step_id
        self._node_key = node_key
        self._attempt = attempt
        self._redactor = redactor if redactor is not None else Redactor()
        # Raw (message, level) pairs. They become events, scrubbed, at flush.
        self._pending: list[tuple[str, str]] = []
        self._accepted = 0
        self._limit_reached = False
        self._sealed = False
        # Flushes run one at a time, so the events of one Attempt commit in the order they were
        # added. A failed flush puts its events back at the front for the next flush.
        self._flush_lock = asyncio.Lock()

    @property
    def step_id(self) -> uuid.UUID:
        return self._step_id

    def add(self, message: str, *, level: LogLevel = "info") -> None:
        """The StepContext.log sink."""
        if self._sealed or self._limit_reached:
            return
        if self._accepted == MAX_LINES_PER_ATTEMPT:
            self._limit_reached = True
            self._pending.append((LIMIT_MESSAGE, "warning"))
            return
        self._accepted += 1
        self._pending.append((message[:MAX_RAW_CHARS], level))

    def _event(self, raw: str, level: str) -> NewEvent:
        """The event for one raw line: NULs removed, secrets scrubbed, then truncated."""
        message = truncate_line(self._redactor.scrub_text(raw.replace("\x00", "")))
        data: dict[str, Any] = {"level": level, "message": message}
        return NewEvent(
            "log",
            data,
            step_id=self._step_id,
            node_key=self._node_key,
            attempt=self._attempt,
        )

    async def flush(self, engine: AsyncEngine) -> None:
        """Write the pending lines as log events, in one short transaction."""
        async with self._flush_lock:
            if not self._pending:
                return
            pending, self._pending = self._pending, []
            events = [self._event(raw, level) for raw, level in pending]
            try:
                async with engine.begin() as conn:
                    await append_events(conn, self._run_id, self._workspace_id, events)
            except BaseException:
                self._pending[:0] = pending
                raise

    async def seal(self, engine: AsyncEngine) -> None:
        """End of the Attempt: flush what is left and drop any line logged later.

        A failure to write the last lines is logged and does not stop the Step from completing.
        """
        self._sealed = True
        try:
            await self.flush(engine)
        except Exception:
            logger.exception("could not write the log lines of step %s", self.step_id)


async def flush_periodically(engine: AsyncEngine, buffer: LogBuffer, stop: asyncio.Event) -> None:
    """Flush `buffer` every FLUSH_INTERVAL_S until `stop` is set. A failed flush is logged and
    retried on the next tick, so the loop survives a database error."""
    while not stop.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=FLUSH_INTERVAL_S)
        try:
            await buffer.flush(engine)
        except Exception:
            logger.exception("could not flush the log lines of step %s", buffer.step_id)
