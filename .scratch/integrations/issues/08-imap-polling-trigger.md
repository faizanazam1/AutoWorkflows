# 08: IMAP polling Trigger (Gmail with an app password)

**What to build:** A Workflow starts when a new email arrives in a mailbox, including Gmail through an app password, without OAuth.

**Blocked by:** none

**Status:** needs-triage

## Why needs-triage

The polling Trigger today makes one HTTP request through the HTTP Node's code. IMAP is a different protocol, so this is either a second poll source inside `engine/poll_trigger.py` or a new Trigger kind. Decide which, and whether the SSRF guard's address rules must apply to the IMAP connection too (they should). Also confirm that Gmail app passwords still work for IMAP for the accounts the user cares about (they need 2-Step Verification).

## Sketch

- An `imap` Credential kind: `{host, port, username, password, security}` (mirrors `smtp`), password redacted.
- Trigger config: `credential_id`, `mailbox` (default `INBOX`), optional search criteria.
- The dedupe key is `UIDVALIDITY:UID`, so the existing seen-set, Baseline and failure-disable logic apply unchanged. A change of `UIDVALIDITY` re-baselines instead of firing for every message.
- The trigger payload holds `from`, `to`, `subject`, `date`, `text` (truncated) and `message_id`; no attachments.
- Tests use a local IMAP test server, the same way the e2e flow uses the compose file's mail catcher.

## Acceptance criteria

To be written at triage.
