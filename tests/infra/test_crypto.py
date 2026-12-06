"""Credential encryption: AES-256-GCM, the keyring, AAD binding and the startup canary."""

import base64
import uuid

import pytest
from sqlalchemy import text

from autoworkflows.infra.crypto import (
    CanaryError,
    DecryptionError,
    Keyring,
    KeyringError,
    credential_aad,
    verify_canary,
)
from autoworkflows.infra.settings import Settings
from tests.harness.database import TestDatabase

KEY_A = base64.b64encode(b"A" * 32).decode()
KEY_B = base64.b64encode(b"B" * 32).decode()


def _ids() -> tuple[uuid.UUID, uuid.UUID]:
    return uuid.uuid4(), uuid.uuid4()


def test_round_trip_and_the_plaintext_is_not_in_the_ciphertext() -> None:
    ring = Keyring.parse(f"v1:{KEY_A}")
    workspace_id, credential_id = _ids()
    aad = credential_aad(workspace_id, credential_id)

    version, nonce, ciphertext = ring.encrypt(b"tok3n-value", aad)

    assert version == "v1"
    assert len(nonce) == 12
    assert b"tok3n-value" not in ciphertext
    assert ring.decrypt(version, nonce, ciphertext, aad) == b"tok3n-value"


def test_each_encryption_uses_a_fresh_nonce() -> None:
    ring = Keyring.parse(f"v1:{KEY_A}")
    aad = credential_aad(*_ids())

    first = ring.encrypt(b"same plaintext", aad)
    second = ring.encrypt(b"same plaintext", aad)

    assert first[1] != second[1]
    assert first[2] != second[2]


def test_wrong_workspace_in_the_aad_fails() -> None:
    ring = Keyring.parse(f"v1:{KEY_A}")
    workspace_id, credential_id = _ids()
    version, nonce, ciphertext = ring.encrypt(
        b"secret", credential_aad(workspace_id, credential_id)
    )

    with pytest.raises(DecryptionError):
        ring.decrypt(version, nonce, ciphertext, credential_aad(uuid.uuid4(), credential_id))


def test_ciphertext_moved_to_another_credential_id_fails() -> None:
    ring = Keyring.parse(f"v1:{KEY_A}")
    workspace_id, credential_id = _ids()
    version, nonce, ciphertext = ring.encrypt(
        b"secret", credential_aad(workspace_id, credential_id)
    )

    other_id = uuid.uuid4()
    with pytest.raises(DecryptionError):
        ring.decrypt(version, nonce, ciphertext, credential_aad(workspace_id, other_id))


def test_tampered_ciphertext_and_unknown_version_fail() -> None:
    ring = Keyring.parse(f"v1:{KEY_A}")
    aad = credential_aad(*_ids())
    version, nonce, ciphertext = ring.encrypt(b"secret", aad)
    flipped = bytes([ciphertext[0] ^ 1]) + ciphertext[1:]

    with pytest.raises(DecryptionError):
        ring.decrypt(version, nonce, flipped, aad)
    with pytest.raises(DecryptionError):
        ring.decrypt("v9", nonce, ciphertext, aad)


def test_the_first_key_encrypts_and_older_keys_still_decrypt() -> None:
    old = Keyring.parse(f"v1:{KEY_A}")
    rotated = Keyring.parse(f"v2:{KEY_B},v1:{KEY_A}")
    aad = credential_aad(*_ids())
    old_version, old_nonce, old_ciphertext = old.encrypt(b"stored before rotation", aad)

    assert rotated.current_version == "v2"
    assert rotated.decrypt(old_version, old_nonce, old_ciphertext, aad) == (
        b"stored before rotation"
    )
    new_version, _nonce, _ciphertext = rotated.encrypt(b"after", aad)
    assert new_version == "v2"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        f"v1{KEY_A}",  # no separator
        "x1:" + KEY_A,  # version without the v prefix
        "v1:not base64!!",
        "v1:" + base64.b64encode(b"short").decode(),  # 5 bytes
        f"v1:{KEY_A},v1:{KEY_B}",  # the same version twice
        f"v1:{KEY_A},",  # an empty entry
    ],
)
def test_malformed_keyrings_are_refused_without_echoing_the_key(text: str) -> None:
    with pytest.raises(KeyringError) as info:
        Keyring.parse(text)
    assert KEY_A not in str(info.value)
    assert KEY_B not in str(info.value)


def test_the_repr_of_a_keyring_holds_no_key_material() -> None:
    ring = Keyring.parse(f"v1:{KEY_A}")
    assert KEY_A not in repr(ring)


async def test_the_canary_is_created_on_a_fresh_database(db: TestDatabase) -> None:
    ring = Keyring.parse(f"v1:{KEY_A}")

    await verify_canary(db.api_engine, ring)
    await verify_canary(db.api_engine, ring)  # a second start finds the row and decrypts it

    async with db.owner_engine.connect() as conn:
        count = (await conn.execute(text("SELECT count(*) FROM crypto_canary"))).scalar_one()
    assert count == 1


async def test_a_keyring_that_cannot_decrypt_the_canary_refuses_to_start(db: TestDatabase) -> None:
    await verify_canary(db.api_engine, Keyring.parse(f"v1:{KEY_A}"))

    with pytest.raises(CanaryError):
        await verify_canary(db.api_engine, Keyring.parse(f"v1:{KEY_B}"))


async def test_a_rotated_keyring_that_keeps_the_old_key_passes_the_canary(db: TestDatabase) -> None:
    await verify_canary(db.api_engine, Keyring.parse(f"v1:{KEY_A}"))

    await verify_canary(db.api_engine, Keyring.parse(f"v2:{KEY_B},v1:{KEY_A}"))


def test_an_unset_secret_keys_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """No default keyring: a deploy that forgets SECRET_KEYS must not fall back to a public key."""
    monkeypatch.delenv("SECRET_KEYS", raising=False)
    settings = Settings(_env_file=None, database_url="postgresql+asyncpg://x/y")  # type: ignore[call-arg]
    with pytest.raises(KeyringError, match="empty"):
        Keyring.parse(settings.secret_keys)
