"""Cursor pagination over UUIDv7 ids (time-ordered), newest first.

The cursor is the last id of the previous page. Routes fetch `limit + 1` rows ordered by
id DESC with `id < cursor`, and `page()` trims and builds the response envelope:
`{"items": [...], "next_cursor": "<uuid>" | null}`.
"""

import uuid
from collections.abc import Callable, Sequence
from typing import Annotated, Any

from fastapi import Query

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

CursorParam = Annotated[uuid.UUID | None, Query(description="id of the last item seen")]
LimitParam = Annotated[int, Query(ge=1, le=MAX_LIMIT)]


def page[T](rows: Sequence[T], limit: int, id_of: Callable[[T], uuid.UUID]) -> dict[str, Any]:
    items = list(rows[:limit])
    next_cursor = str(id_of(items[-1])) if len(rows) > limit and items else None
    return {"items": items, "next_cursor": next_cursor}
