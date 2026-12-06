# 49: Wait-for-webhook Node

**What to build:** An external system continues a paused Run by calling a one-time resume URL.

**Blocked by:** 48 (Suspend and resume, and the Delay Node), 34 (Webhook Trigger and intake idempotency)

**Status:** resolved

- [x] The Wait Node suspends with a one-time Resume token (32 bytes, stored hashed) and exposes `steps.<key>.resume_url`
- [x] `POST /hooks/resume/{token}` with a body of up to 1 MB resumes the Step, and the body becomes its output; a second call returns 409
- [x] An optional timeout resumes the Step with `reason = timeout`, and it fails with `wait_timeout`, routable through the Error edge

## Comments

- Lead: the resume URL is sealed with the keyring while the Step waits, so `steps.<key>.resume_url` can be shown to the author without storing the raw token. Only the hash is used for lookup. The timeout goes through the scheduler with `reason = timeout`.
- Lead (code review): the engine wakes a due waiting Step with `resume.reason = timer`; the Wait node reads a timer wake as its timeout and fails `wait_timeout`. The spec's `reason = timeout` name is not used. The wake goes `waiting` → `running` directly (the claim takes it), not through `queued`.
