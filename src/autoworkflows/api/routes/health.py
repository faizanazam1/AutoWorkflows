"""Health endpoint: reports app and database status."""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from autoworkflows.api.deps import EngineDep

router = APIRouter(tags=["health"])

DB_CHECK_TIMEOUT_SECONDS = 2


@router.get("/health")
async def health(engine: EngineDep) -> JSONResponse:
    database = "ok"
    try:
        async with asyncio.timeout(DB_CHECK_TIMEOUT_SECONDS), engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        # Any failure to reach or query the database means the service is not ready.
        database = "error"
    healthy = database == "ok"
    body = {"status": "ok" if healthy else "error", "app": "ok", "database": database}
    return JSONResponse(body, status_code=200 if healthy else 503)
