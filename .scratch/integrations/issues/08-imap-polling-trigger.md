# 08: IMAP source for the polling Trigger (new email, Gmail included)

**What to build:** A Workflow starts when a new email arrives in a mailbox: Gmail with an app password, or any IMAP server. No OAuth.

**Blocked by:** none

**Status:** resolved

## Decisions (made at triage)

1. **A second source of the existing polling Trigger, not a new Trigger kind.** The poll config gains `source`: `"http"` (today's request; a stored config without `source` reads as `http`, so no data migration of existing configs) or `"imap"`. Everything that makes polling safe is reused as is: the Baseline, the seen-set (`poll_seen_keys`), `MAX_NEW_PER_POLL`, the 10-failure disable, the "config changed while the poll ran" check, Run creation in a savepoint. Only the fetch step differs.
2. **The IMAP connection obeys the same network policy as `ctx.http`.** Resolve the host, refuse it with the same `SsrfPolicy` (`infra/http.py`, `policy_for(settings.http_strict_network)`) that outbound HTTP uses, then connect to the checked address with the original hostname for TLS (SNI and certificate check). This closes a gap the SMTP sender has today; note that gap in the hand-off as a follow-up rather than fixing it here.
3. **Standard library only.** `imaplib` run in a worker thread (`asyncio.to_thread`), as `infra/email.py` runs `smtplib`. No new dependency.
4. **No cursor.** Each poll asks for UIDs only (`UID SEARCH ALL`, cheap), takes the highest 50, and fetches headers and text for those not already seen. The seen-set does the de-duplication.
5. **Dedupe key `"<UIDVALIDITY>:<UID>"`.** If the mailbox's UIDVALIDITY changes (the server renumbered it), the Trigger starts a new Baseline instead of firing for every message. The last UIDVALIDITY is stored in a new nullable `poll_state JSONB` column on `triggers` (migration), which a later source can reuse.
6. **Tests use GreenMail** (IMAP and SMTP test server) through `testcontainers`, which the suite already uses for Postgres. Seed messages over SMTP, poll over IMAP.

## Context for Gmail

Gmail IMAP is `imap.gmail.com:993` with SSL. An app password needs 2-Step Verification on the account, and a Google Workspace admin can turn app passwords off. The hand-off should confirm this against Google's current help pages; the UI hint should say it in one line.

## Acceptance criteria

Credential
- [x] An `imap` Credential kind `{host, port, username, password, security}` with `security` `ssl` (default) | `starttls` | `none`. Validation mirrors `smtp`. The password is secret and redacted.

Trigger config
- [x] `source: "imap"` config: `credential_id` (kind `imap`), `mailbox` (default `INBOX`), optional `search` (one of a small fixed set: `ALL`, `UNSEEN`, `FROM <address>`, `SUBJECT <text>`; validated and quoted by the code, never passed through raw), `interval_s` (the existing minimum applies). `items` and `dedupe_key` are not configurable for this source.
- [x] `fetch_identity` for `imap` covers credential, mailbox and search, so changing any of them starts a new Baseline, as a changed HTTP request does.
- [x] The editor's poll Trigger card offers the source choice and shows the IMAP fields; the HTTP form is unchanged.

Polling
- [x] Messages are read with `BODY.PEEK[...]`, so polling never marks mail as read.
- [x] Each new message starts one Run with trigger payload `{"uid", "uidvalidity", "message_id", "from", "to", "cc", "subject", "date" (ISO 8601), "text" (the text/plain part, or text/html with tags stripped; at most 20 000 characters), "has_attachments"}`. Header values are decoded (RFC 2047). No attachment content.
- [x] Baseline: the first poll records the latest 50 UIDs and starts nothing.
- [x] A UIDVALIDITY change resets to a new Baseline (no Runs), using the existing reset path (`baseline_done`, `poll_generation`).
- [x] Failures (refused host, login refused, mailbox missing, timeout, TLS error) are failed polls that count toward the 10-failure disable, with codes `imap_blocked`, `imap_auth_failed`, `imap_mailbox_missing`, `imap_connection`. Login refused is reported with a hint about app passwords.

Tests and checks
- [x] Against GreenMail: Baseline starts nothing; one new email starts exactly one Run with the expected payload; a repeat poll starts none; the message stays unread; UIDVALIDITY change re-baselines (delete and recreate the mailbox); bad password counts as a failed poll; a blocked address is refused before connecting (strict policy).
- [x] Existing HTTP polling tests pass unchanged, and a stored config without `source` still loads.
- [x] Password redacted from errors and logs.
- [x] All checks in `spec.md` pass, and the GreenMail tests skip cleanly only when Docker is unavailable, the same way the Postgres container would.

## Out of scope

IDLE / push, OAuth (XOAUTH2), attachments, moving or flagging messages, sending mail.

## Comments

- The IMAP source is `triggers/poll.py` (`ImapPollConfig`), `infra/imap.py` (stdlib `imaplib` in a thread, `BODY.PEEK[]`, `email` parsing) and `engine/poll_trigger.py` (a list session, then a fetch of the unseen UIDs). The host passes `infra/http.vet_host` with the job's own policy (`JobContext.policy`). The strict policy's web-port rule is skipped for IMAP ports; the address rules still apply. Migration `0038_imap_poll_source` adds `triggers.poll_state` and the `imap` kind.
- UIDVALIDITY changes are a Baseline in the same poll (no Runs, `poll_generation` not bumped). GreenMail's UIDVALIDITY is the creation second, so the test simulates a renumbering by clearing the seen-set and storing another value. GreenMail users are configured with a password (auth is not disabled), so a wrong password is refused.
- Hand-off follow-ups: the SMTP sender (`infra/email.py`) is not behind the guard; attachments are downloaded whole (`BODY.PEEK[]`) and only flagged, so a partial fetch by BODYSTRUCTURE is a later improvement.
