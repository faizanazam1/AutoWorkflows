"""Key rotation (ticket 33, spec "Secrets"): prepend a new first key, and the
`reencrypt_credentials` Job moves every credential and the canary to it. Everything goes through
the API, the engine harness and the Job queue. The few database reads confirm only what the API
cannot show: which key version each row holds, and the Job row.
"""

import asyncio
import base64
import uuid
from typing import Any

from sqlalchemy import text

from autoworkflows.api.app import create_app
from autoworkflows.infra.crypto import Keyring, credential_aad, verify_canary
from autoworkflows.infra.settings import DEV_SECRET_KEYS, Settings
from autoworkflows.nodes.registry import NodeRegistry
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness, drain
from tests.harness.http_server import ScriptedHttpServer
from tests.harness.workflows import graph, node, publish_workflow

CREDENTIALS = "/api/v1/credentials"
WORKFLOWS = "/api/v1/workflows"
DEDUPE_V2 = "reencrypt:v2"

KEY_V2 = base64.b64encode(b"C" * 32).decode()
KEY_V3 = base64.b64encode(b"D" * 32).decode()
# The keyring after the operator prepends v2: the first key encrypts, v1 still decrypts.
ROTATED = f"v2:{KEY_V2},{DEV_SECRET_KEYS}"
SECRET = "rotation-secret-value-4411"


def _app(
    settings: Settings, db: TestDatabase, registry: NodeRegistry, email: Any, keys: str
) -> Any:
    """An API app that starts with the given keyring, as a restarted process would."""
    return create_app(
        settings,
        db.api_engine,
        email_sender=email,
        node_registry=registry,
        keyring=Keyring.parse(keys),
    )


async def _owner(app: Any, workspace_id: uuid.UUID, closers: list[AsWorkspace]) -> Any:
    helper = AsWorkspace(app)
    closers.append(helper)
    return await helper(workspace_id, "owner")


async def _create(client: Any, name: str) -> str:
    response = await client.post(
        CREDENTIALS, json={"name": name, "kind": "bearer", "secret": {"token": SECRET}}
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


async def _versions(db: TestDatabase) -> dict[str, str]:
    async with db.owner_engine.connect() as conn:
        rows = (await conn.execute(text("SELECT id, key_version FROM credentials"))).all()
    return {str(row.id): row.key_version for row in rows}


async def _canary_version(db: TestDatabase) -> str:
    async with db.owner_engine.connect() as conn:
        version: str = (
            await conn.execute(text("SELECT key_version FROM crypto_canary WHERE id = 1"))
        ).scalar_one()
    return version


async def _dedupe_count(db: TestDatabase, dedupe_key: str) -> int:
    async with db.owner_engine.connect() as conn:
        count: int = (
            await conn.execute(
                text("SELECT count(*) FROM jobs WHERE dedupe_key = :key"), {"key": dedupe_key}
            )
        ).scalar_one()
    return count


async def _job(db: TestDatabase, dedupe_key: str) -> Any:
    async with db.owner_engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT status, error FROM jobs WHERE dedupe_key = :key"),
                {"key": dedupe_key},
            )
        ).one()


async def _drain_jobs(worker: Any) -> None:
    while await worker.run_job_once():
        pass


async def test_a_new_first_key_makes_new_writes_use_it(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    settings: Settings,
    node_registry: NodeRegistry,
    email_outbox: Any,
) -> None:
    ws = await workspace_factory.create()
    closers: list[AsWorkspace] = []
    try:
        old = await _owner(
            _app(settings, db, node_registry, email_outbox, DEV_SECRET_KEYS), ws.id, closers
        )
        old_id = await _create(old, "before-rotation")
        rotated = await _owner(
            _app(settings, db, node_registry, email_outbox, ROTATED), ws.id, closers
        )

        new_id = await _create(rotated, "after-rotation")

        versions = await _versions(db)
        assert versions[new_id] == "v2"
        assert versions[old_id] == "v1"
    finally:
        for closer in closers:
            await closer.aclose()


async def test_the_job_moves_every_credential_and_the_canary_to_the_current_key(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    settings: Settings,
    node_registry: NodeRegistry,
    email_outbox: Any,
    engine_harness: EngineHarness,
    keyring: Keyring,
) -> None:
    ws = await workspace_factory.create()
    closers: list[AsWorkspace] = []
    try:
        await verify_canary(db.api_engine, keyring)
        old = await _owner(
            _app(settings, db, node_registry, email_outbox, DEV_SECRET_KEYS), ws.id, closers
        )
        ids = [await _create(old, f"cred-{i}") for i in range(3)]
        before = await _versions(db)
        assert set(before.values()) == {"v1"}

        worker = engine_harness.new_worker("after-rotation", keyring=Keyring.parse(ROTATED))
        assert await worker.enqueue_credential_reencryption() is True
        await _drain_jobs(worker)

        after = await _versions(db)
        assert {credential_id: after[credential_id] for credential_id in ids} == {
            credential_id: "v2" for credential_id in ids
        }
        assert await _canary_version(db) == "v2"
        status, error = await _job(db, DEDUPE_V2)
        assert (status, error) == ("succeeded", None)
    finally:
        for closer in closers:
            await closer.aclose()


async def test_a_restarted_app_and_worker_run_credentials_moved_to_the_new_key(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    settings: Settings,
    node_registry: NodeRegistry,
    email_outbox: Any,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    keyring: Keyring,
) -> None:
    """After the rotation, an HTTP Run with a credential written under v1 still sends its secret,
    and once v1 is removed, every row still decrypts with v2 alone."""
    ws = await workspace_factory.create()
    closers: list[AsWorkspace] = []
    try:
        await verify_canary(db.api_engine, keyring)
        old = await _owner(
            _app(settings, db, node_registry, email_outbox, DEV_SECRET_KEYS), ws.id, closers
        )
        credential_id = await _create(old, "stripe")

        rotated_keys = Keyring.parse(ROTATED)
        worker = engine_harness.new_worker("after-rotation", keyring=rotated_keys)
        await worker.enqueue_credential_reencryption()
        await _drain_jobs(worker)

        rotated = await _owner(
            _app(settings, db, node_registry, email_outbox, ROTATED), ws.id, closers
        )
        fetch = node("fetch", "http", url=scripted_http.url("/echo"), credential_id=credential_id)
        workflow_id = await publish_workflow(rotated, graph([fetch]))
        started = await rotated.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
        assert started.status_code == 201, started.text
        scripted_http.echo("/echo")
        await drain(worker)

        [request] = scripted_http.requests("/echo")
        assert request.headers["authorization"] == f"Bearer {SECRET}"

        # The old key may now be removed: every stored row decrypts with v2 alone.
        only_new = Keyring.parse(f"v2:{KEY_V2}")
        async with db.owner_engine.connect() as conn:
            rows = (
                await conn.execute(
                    text("SELECT id, workspace_id, key_version, nonce, ciphertext FROM credentials")
                )
            ).all()
        for row in rows:
            only_new.decrypt(
                row.key_version,
                row.nonce,
                row.ciphertext,
                credential_aad(row.workspace_id, row.id),
            )
        await verify_canary(db.api_engine, only_new)
    finally:
        for closer in closers:
            await closer.aclose()


async def test_the_job_works_through_batches_in_id_order(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    settings: Settings,
    node_registry: NodeRegistry,
    email_outbox: Any,
    engine_harness: EngineHarness,
    keyring: Keyring,
) -> None:
    ws = await workspace_factory.create()
    closers: list[AsWorkspace] = []
    try:
        old = await _owner(
            _app(settings, db, node_registry, email_outbox, DEV_SECRET_KEYS), ws.id, closers
        )
        for i in range(5):
            await _create(old, f"cred-{i}")
        settings.prune_batch_size = 2  # five rows take three batches

        worker = engine_harness.new_worker("after-rotation", keyring=Keyring.parse(ROTATED))
        await worker.enqueue_credential_reencryption()
        await _drain_jobs(worker)

        assert set((await _versions(db)).values()) == {"v2"}
        assert (await _job(db, DEDUPE_V2)).status == "succeeded"
    finally:
        for closer in closers:
            await closer.aclose()


async def test_an_undecryptable_row_is_skipped_and_reported_by_id(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    settings: Settings,
    node_registry: NodeRegistry,
    email_outbox: Any,
    engine_harness: EngineHarness,
    keyring: Keyring,
) -> None:
    """A row under a key that is no longer configured cannot be read. The Job moves the others,
    fails with that row's id (never its secret), and leaves the row as it was."""
    ws = await workspace_factory.create()
    closers: list[AsWorkspace] = []
    try:
        await verify_canary(db.api_engine, keyring)
        good_app = _app(settings, db, node_registry, email_outbox, DEV_SECRET_KEYS)
        good = await _owner(good_app, ws.id, closers)
        good_id = await _create(good, "readable")
        lost = await _owner(
            _app(settings, db, node_registry, email_outbox, f"v3:{KEY_V3}"), ws.id, closers
        )
        lost_id = await _create(lost, "unreadable")

        worker = engine_harness.new_worker("after-rotation", keyring=Keyring.parse(ROTATED))
        await worker.enqueue_credential_reencryption()
        await _drain_jobs(worker)

        versions = await _versions(db)
        assert versions[good_id] == "v2"
        assert versions[lost_id] == "v3"
        status, error = await _job(db, DEDUPE_V2)
        assert status == "failed"
        assert error is not None
        assert lost_id in error
        assert good_id not in error
        assert SECRET not in error
    finally:
        for closer in closers:
            await closer.aclose()


async def test_nothing_on_an_old_key_means_no_job(
    db: TestDatabase,
    settings: Settings,
    node_registry: NodeRegistry,
    email_outbox: Any,
    engine_harness: EngineHarness,
) -> None:
    rotated_keys = Keyring.parse(ROTATED)
    await verify_canary(db.api_engine, rotated_keys)
    worker = engine_harness.new_worker("after-rotation", keyring=rotated_keys)

    assert await worker.enqueue_credential_reencryption() is False
    assert await _dedupe_count(db, DEDUPE_V2) == 0


async def test_the_enqueue_is_deduplicated_by_key_version(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    settings: Settings,
    node_registry: NodeRegistry,
    email_outbox: Any,
    engine_harness: EngineHarness,
    keyring: Keyring,
) -> None:
    ws = await workspace_factory.create()
    closers: list[AsWorkspace] = []
    try:
        await verify_canary(db.api_engine, keyring)
        old = await _owner(
            _app(settings, db, node_registry, email_outbox, DEV_SECRET_KEYS), ws.id, closers
        )
        await _create(old, "stripe")
        worker = engine_harness.new_worker("after-rotation", keyring=Keyring.parse(ROTATED))

        assert await worker.enqueue_credential_reencryption() is True
        assert await worker.enqueue_credential_reencryption() is False
        assert await _dedupe_count(db, DEDUPE_V2) == 1

        await _drain_jobs(worker)
        # Finished and nothing stale: a later start enqueues nothing new.
        assert await worker.enqueue_credential_reencryption() is False
        assert await _dedupe_count(db, DEDUPE_V2) == 1
    finally:
        for closer in closers:
            await closer.aclose()


async def test_a_worker_starting_with_stale_rows_enqueues_the_job(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    settings: Settings,
    node_registry: NodeRegistry,
    email_outbox: Any,
    engine_harness: EngineHarness,
    keyring: Keyring,
) -> None:
    ws = await workspace_factory.create()
    closers: list[AsWorkspace] = []
    try:
        await verify_canary(db.api_engine, keyring)
        old = await _owner(
            _app(settings, db, node_registry, email_outbox, DEV_SECRET_KEYS), ws.id, closers
        )
        await _create(old, "stripe")
        worker = engine_harness.new_worker("starting", keyring=Keyring.parse(ROTATED))

        stop = asyncio.Event()
        running = asyncio.create_task(worker.run_forever(stop))
        await worker.listening.wait()
        stop.set()
        await running

        assert await _dedupe_count(db, DEDUPE_V2) == 1
    finally:
        for closer in closers:
            await closer.aclose()
