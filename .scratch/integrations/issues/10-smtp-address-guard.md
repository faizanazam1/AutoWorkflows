# 10: SMTP sends from a Credential go through the address guard

**What to build:** An Email Node with an `smtp` Credential connects only to addresses the network policy allows, like the HTTP client and the IMAP polling source already do.

**Blocked by:** none

**Status:** ready-for-agent

## Context

`infra/email.py` `SmtpEmailSender` opens its connection with `smtplib` directly. Its docstring says the server "is not behind the HTTP guard's address rules". Ticket 08 added `infra/http.vet_host(host, port, policy, standard_ports_only=...)`, which applies the guard to any protocol and returns the checked address, and the IMAP source connects to that address with the original hostname for TLS. SMTP should do the same.

## Decisions

- **Scope: sends that use an `smtp` Credential** (the per-Credential path, built in `engine/email.py`). The service's own SMTP settings (`smtp_*` in `infra/settings.py`) are operator configuration, like `BREVO_BASE_URL`, and stay exempt: with strict mode on, a compose file's private-address mail catcher must keep working.
- **Address rules only, not the web-port rule:** call `vet_host(..., standard_ports_only=False)`, as the IMAP source does (SMTP ports are 25, 465, 587, 2525).
- **Pin the connection to the checked address** and keep TLS verification against the Credential's hostname (SNI and certificate check). Follow how `infra/imap.py` does this for IMAP (a small `smtplib.SMTP` / `SMTP_SSL` subclass or an explicit socket). Do not resolve the name a second time.
- The policy is the worker's outbound policy (`policy_for(settings.http_strict_network)`); find how the email service is built in the worker / `main.py` and pass the policy in, as ticket 08 did for `JobContext.policy`.

## Acceptance criteria

- [ ] A refused host fails the Step before any connection, fatal, with error class `smtp_blocked` (or the existing guard code if one fits better) and a message that names the host but no secret.
- [ ] Under the default (non-strict) policy a `localhost` / `127.0.0.1` SMTP Credential still works (the existing mail-catcher tests stay green unchanged).
- [ ] Under the strict policy a Credential pointing at `127.0.0.1` or a private address is refused; a test proves it (the strict policy with a fake resolver, as the IMAP and HTTP guard tests do).
- [ ] A name that resolves to several addresses is refused if any of them is blocked (same rule as HTTP).
- [ ] `ssl` and `starttls` still verify the certificate against the Credential's hostname, not the IP. A unit test shows the hostname used for TLS is the configured name while the socket connects to the vetted IP.
- [ ] The service SMTP settings path is unchanged and documented as exempt in the module docstring; the old docstring sentence is updated.
- [ ] All checks in `spec.md` pass.
