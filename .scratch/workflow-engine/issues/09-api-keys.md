# 09: API keys

**What to build:** Workspace owners create API keys for scripts using the REST API. Each key has an editor or viewer role, is shown once, and can be revoked.

**Blocked by:** 06 (Sign-up, verification and sessions), 05 (Audit log)

**Status:** resolved

- [x] Keys have the format `aw_live_<prefix>_<secret>`; only the SHA-256 is stored, and the full key is returned once
- [x] A request with a valid key acts in that key's Workspace with that key's role; viewers can't mutate
- [x] Revoked keys are rejected immediately
- [x] Creating and revoking keys write audit entries

## Comments

- Implemented. Keys are looked up through a SELECT-only `api_key_lookup` policy keyed on `app.api_key_prefix`. Bearer-authenticated requests are exempt from the CSRF header. Keys can't use `/api/v1/auth/*` or manage keys.
