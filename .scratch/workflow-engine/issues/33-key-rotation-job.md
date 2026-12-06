# 33: Key rotation Job

**What to build:** The operator rotates the encryption key without downtime.

**Blocked by:** 32 (Credentials: encryption, binding, redaction), 31 (Jobs queue, retention and space guard)

**Status:** resolved

- [x] Adding a new first key to `SECRET_KEYS` makes new writes use it
- [x] The `reencrypt_credentials` Job re-encrypts every row still on an older key version
- [x] A check reports zero rows on the old version, after which the old key can be removed safely

## Comments

- Lead: `ops/key_status.py` reports rows per key version; the job re-encrypts in batches with SKIP LOCKED and bumps `updated_at`. The job is not re-armed for rows written on an old key by a straggler process mid-rotation; run it again, or check key status before removing the old key.
