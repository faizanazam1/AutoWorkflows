"""System information for the About box: the app version and a health summary."""

import asyncio
from importlib.metadata import PackageNotFoundError, version
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from autoworkflows.api.context import RequestContextDep
from autoworkflows.api.deps import EngineDep

router = APIRouter(tags=["system"])

DB_CHECK_TIMEOUT_SECONDS = 2


class Health(BaseModel):
    status: Literal["ok", "error"]
    app: Literal["ok"]
    database: Literal["ok", "error"]


class SystemInfo(BaseModel):
    version: str
    # The process role: "all", "api" or "worker" (AW_ROLE).
    role: str
    health: Health


def app_version() -> str:
    try:
        return version("autoworkflows")
    except PackageNotFoundError:
        return "unknown"


@router.get("/system", response_model=SystemInfo)
async def system_info(request: Request, _ctx: RequestContextDep, engine: EngineDep) -> SystemInfo:
    """Unlike /health, a database failure still answers 200: the About box shows the problem."""
    database: Literal["ok", "error"] = "ok"
    try:
        async with asyncio.timeout(DB_CHECK_TIMEOUT_SECONDS), engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        # Any failure to reach or query the database is reported, not raised.
        database = "error"
    return SystemInfo(
        version=app_version(),
        role=request.app.state.settings.aw_role,
        health=Health(status="ok" if database == "ok" else "error", app="ok", database=database),
    )
