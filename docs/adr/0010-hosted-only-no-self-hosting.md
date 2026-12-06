# The only deployment target is the free hosted demo; self-hosting is not supported

AutoWorkflows is always deployed by its author on free tiers (an Oracle Cloud Always Free VM since [ADR-0011](0011-host-on-an-always-free-vm.md); Railway was the original plan). It is not supported as software for other people to run in production. This reverses the original brief, which planned self-hosting with relaxable settings. Dropping self-hosting removes a second configuration surface (SMTP, SSRF allowlists, "unlimited" limits, self-host docs and backup recipes) that would need building and testing but would never run in the real deployment.

## Consequences

- **There is no "demo mode".** The demo limits are the only limits. They live in settings with env-var overrides for tuning, and none of them can be set to unlimited. The values are: 7-day retention plus the 70% / 90% space guard, 3 concurrent Steps per Workspace, a 7-day maximum Run timeout, a 5-minute minimum cron and polling interval, and 100 Loop items.
- **Email is sent only through Brevo's HTTPS API.** `EmailSender` stays as an interface. Its only other implementation is a console / Mailpit sender, used in tests and local runs when no Brevo key is set.
- **The SSRF guard always uses the strict policy** (ports 80/443, no allowlist), and no configuration can loosen it. It takes a policy object only so that test fixtures can allow the local scripted HTTP server.
- **No backups.** Losing the database means the demo resets, and the README says so. The `SECRET_KEYS` canary check at startup stays, to catch a bad deploy config.
- **`AW_ROLE` stays.** Production runs `all`, and the fault-injection suite needs separate worker subprocesses.

## Licensing and local evaluation

The repository is public with **no license**, so all rights are reserved. The README grants exactly one thing: cloning and running it locally to evaluate it. `docker compose up` (Postgres 17, the app, and an optional observability profile) and `make test` (unit, integration and fault suites) must work with no setup, using a `.env.example` with dev-only defaults. This lets interviewers run the fault-injection suite themselves, gives a local fallback for live demos, and shows the observability stack that cannot fit on the free host. It is not a supported way to run the app in production.
