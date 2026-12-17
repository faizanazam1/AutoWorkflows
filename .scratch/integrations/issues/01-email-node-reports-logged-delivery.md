# 01: Email Node says when a message was only logged

**What to build:** A user can tell from the Step whether an email was really handed to a mail server or only written to the log.

**Blocked by:** none

**Status:** ready-for-agent

## Context

`nodes/email.py` sends through `ctx.email`. With no `smtp` Credential the engine's own sender is used (`infra/email.py`, `build_email_sender`): Brevo when `BREVO_API_KEY` is set, an SMTP server when `smtp_host` is set, otherwise a console sender that only logs. In the last case the Step completes with `{"message_id": ...}` and looks like a real send. An earlier manual test read this as "email sent" when nothing left the machine.

## Acceptance criteria

- [ ] The Email Node's output gains a `delivery` field: `"smtp"` (an `smtp` Credential or the engine's SMTP settings), `"brevo"` (the Brevo API) or `"logged"` (the console sender). The value comes from the sender that was used, not from guessing at the config.
- [ ] A Step whose delivery was `"logged"` still succeeds (the local default must keep working with no setup), and the output also carries `"note": "No mail server is configured; the message was written to the server log only."`
- [ ] The Node panel / Step view shows a visible warning badge for a `"logged"` delivery, so the user sees it without reading the JSON.
- [ ] The side-effect record stores the new output, so a Replay returns the same `delivery` value.
- [ ] Tests cover each of the three deliveries through the API, and a Replay of a logged send.
- [ ] All checks in `spec.md` pass.

## Notes

- Keep the change additive: existing outputs keep `message_id`.
- Documentation impact to report: `docs/local.md` should say how to configure real delivery.
