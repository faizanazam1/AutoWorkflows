"""The operator's key check (ticket 33): `python -m autoworkflows.ops.key_status` exits 0 only when
every credential and the canary are on the current (first) key of SECRET_KEYS."""

import base64

import pytest
from sqlalchemy import text

from autoworkflows.infra.crypto import Keyring, verify_canary
from autoworkflows.infra.settings import DEV_SECRET_KEYS, Settings
from autoworkflows.ops.key_status import main
from tests.harness.auth import WorkspaceFactory
from tests.harness.database import TestDatabase

KEY_V2 = base64.b64encode(b"C" * 32).decode()
ROTATED = f"v2:{KEY_V2},{DEV_SECRET_KEYS}"


async def _insert_credential(db: TestDatabase, workspace_id: object, key_version: str) -> None:
    """A credential row under a given key version. The ciphertext is opaque: the check counts
    versions and never decrypts."""
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO credentials"
                " (id, workspace_id, name, kind, key_version, nonce, ciphertext)"
                " VALUES (gen_random_uuid(), :ws, :name, 'bearer', :version, :nonce, :ct)"
            ),
            {
                "ws": workspace_id,
                "name": f"c-{key_version}-{workspace_id}",
                "version": key_version,
                "nonce": b"n" * 12,
                "ct": b"x" * 32,
            },
        )


def _settings(db: TestDatabase, settings: Settings, keys: str) -> Settings:
    settings.database_url = db.owner_url
    settings.secret_keys = keys
    return settings


@pytest.fixture
def ring_v1() -> Keyring:
    return Keyring.parse(DEV_SECRET_KEYS)


async def test_exits_zero_when_every_row_uses_the_current_key(
    db: TestDatabase,
    settings: Settings,
    workspace_factory: WorkspaceFactory,
    ring_v1: Keyring,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await verify_canary(db.api_engine, ring_v1)
    ws = await workspace_factory.create()
    await _insert_credential(db, ws.id, "v1")

    code = await main(settings=_settings(db, settings, DEV_SECRET_KEYS))
    out = capsys.readouterr().out

    assert code == 0
    assert "all rows are on the current key v1" in out


async def test_exits_one_when_a_credential_is_on_an_older_key(
    db: TestDatabase,
    settings: Settings,
    workspace_factory: WorkspaceFactory,
    ring_v1: Keyring,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await verify_canary(db.api_engine, ring_v1)
    ws = await workspace_factory.create()
    await _insert_credential(db, ws.id, "v1")

    code = await main(settings=_settings(db, settings, ROTATED))
    out = capsys.readouterr().out

    assert code == 1
    assert "credentials" in out and "v1" in out
    assert "not on the current key v2" in out
    assert DEV_SECRET_KEYS not in out and KEY_V2 not in out


async def test_exits_one_when_only_the_canary_is_on_an_older_key(
    db: TestDatabase,
    settings: Settings,
    ring_v1: Keyring,
) -> None:
    await verify_canary(db.api_engine, ring_v1)

    code = await main(settings=_settings(db, settings, ROTATED))

    assert code == 1


async def test_exits_zero_on_a_fresh_database_with_the_current_key_only(
    db: TestDatabase,
    settings: Settings,
) -> None:
    await verify_canary(db.api_engine, Keyring.parse(ROTATED))

    code = await main(settings=_settings(db, settings, ROTATED))

    assert code == 0


async def test_exits_two_when_secret_keys_is_malformed(
    db: TestDatabase,
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = await main(settings=_settings(db, settings, "v1:not-base64!"))
    err = capsys.readouterr().err

    assert code == 2
    assert "not-base64" not in err
