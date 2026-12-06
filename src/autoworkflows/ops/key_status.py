"""The key rotation check (ticket 33; docs/deploy.md "Rotating the encryption key").

    uv run python -m autoworkflows.ops.key_status

Prints how many credentials and canary rows use each key version. Exit codes:
0 every row is on the current key (the first entry of SECRET_KEYS), so the old key can be removed;
1 some row is on an older key (or cannot be read); run the reencrypt_credentials Job first;
2 SECRET_KEYS is malformed.

It connects as DATABASE_URL, the migration owner, as the migrations do. The aw_api role is limited
by RLS to one Workspace at a time, so it could not count every row.
"""

import asyncio
import sys

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.crypto import Keyring, KeyringError
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.schema import credentials, crypto_canary
from autoworkflows.infra.settings import Settings, get_settings

EXIT_CURRENT, EXIT_OLD_ROWS, EXIT_CONFIG = 0, 1, 2


async def _counts(conn: AsyncConnection, table: object, column: str) -> dict[str, int]:
    """Rows per key_version. The table is a SQLAlchemy Table, so the column is read by name."""
    key_version = getattr(table.c, column)  # type: ignore[attr-defined]
    rows = (await conn.execute(select(key_version, func.count()).group_by(key_version))).all()
    return {str(version): int(count) for version, count in rows}


async def main(settings: Settings | None = None) -> int:
    """Print the per-version counts and return the exit code."""
    settings = settings if settings is not None else get_settings()
    try:
        keyring = Keyring.parse(settings.secret_keys)
    except KeyringError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    current = keyring.current_version

    engine = build_engine(settings.database_url)
    try:
        async with engine.connect() as conn:
            tables = {
                "credentials": await _counts(conn, credentials, "key_version"),
                "crypto_canary": await _counts(conn, crypto_canary, "key_version"),
            }
    finally:
        await engine.dispose()

    stale = 0
    for name, counts in tables.items():
        for version, count in sorted(counts.items()):
            print(f"{name}\t{version}\t{count}")
            if version != current:
                stale += count
    if stale:
        print(
            f"{stale} row(s) not on the current key {current}; "
            "run the reencrypt_credentials Job before removing an old key"
        )
        return EXIT_OLD_ROWS
    print(f"all rows are on the current key {current}; an old key may be removed")
    return EXIT_CURRENT


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
