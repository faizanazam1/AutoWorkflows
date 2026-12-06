"""The credentials port of one Attempt: read under RLS, decrypt, and register with the redactor.

ADR-0005: an executor that reads tenant data uses the aw_api engine with the Step's Workspace
set, so RLS applies. The decryption uses the keyring, and the AAD binds the ciphertext to its
row. Before a secret is handed to the executor, its values go to the Attempt's redactor, so
nothing the executor does with it can reach a log, error, input or output unscrubbed.
"""

import json
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.domain.credentials import SecretError, parse_secret, secret_values
from autoworkflows.engine.redaction import Redactor
from autoworkflows.infra.crypto import DecryptionError, Keyring, credential_aad
from autoworkflows.infra.schema import credentials
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.sdk import Credential, CredentialUnreadable, MissingCredential


class EngineCredentials:
    """CredentialsPort for one Attempt. Built per Attempt, so its redactor is the Attempt's."""

    def __init__(
        self,
        api_engine: AsyncEngine,
        keyring: Keyring,
        redactor: Redactor,
        workspace_id: uuid.UUID,
    ) -> None:
        self._api_engine = api_engine
        self._keyring = keyring
        self._redactor = redactor
        self._workspace_id = workspace_id

    async def get(self, credential_id: uuid.UUID) -> Credential:
        async with tenant_transaction(self._api_engine, self._workspace_id) as conn:
            row = (
                await conn.execute(
                    select(
                        credentials.c.kind,
                        credentials.c.key_version,
                        credentials.c.nonce,
                        credentials.c.ciphertext,
                    ).where(
                        credentials.c.id == credential_id,
                        credentials.c.workspace_id == self._workspace_id,
                    )
                )
            ).one_or_none()
        if row is None:
            raise MissingCredential(str(credential_id))

        aad = credential_aad(self._workspace_id, credential_id)
        try:
            plaintext = self._keyring.decrypt(row.key_version, row.nonce, row.ciphertext, aad)
            secret = parse_secret(row.kind, json.loads(plaintext))
            values = secret_values(row.kind, secret)
        except (DecryptionError, SecretError, ValueError):
            # The message names no value: a decryption failure must not hint at the plaintext.
            raise CredentialUnreadable(str(credential_id)) from None
        # Registered before the executor sees the secret, so every later output is scrubbed.
        self._redactor.register(values)
        return Credential(kind=row.kind, secret=secret)
