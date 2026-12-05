# 33: Key rotation Job

**What to build:** The operator rotates the encryption key without downtime.

**Blocked by:** 32 (Credentials: encryption, binding, redaction), 31 (Jobs queue, retention and space guard)

**Status:** ready-for-agent

- [ ] Adding a new first key to `SECRET_KEYS` makes new writes use it
- [ ] The `reencrypt_credentials` Job re-encrypts every row still on an older key version
- [ ] A check reports zero rows on the old version, after which the old key can be removed safely
