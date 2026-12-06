# 47: Guest demo samples and smoke test (MVP)

**What to build:** The MVP. A recruiter clicks "Try the demo", gets sample Workflows, runs one, and watches it finish live. The public link is shared from this point.

**Blocked by:** 44 (Generated config forms and the Template widget), 45 (Run history and the live timeline), 46 (Test Runs), 08 (Guest Workspace and claiming it), 31 (Jobs queue, retention and space guard), 39 (Email Node via Brevo)

**Status:** ready-for-human

- [x] Every new Guest Workspace gets a set of sample Workflows that run without any setup (no credentials or email needed)
- [x] A Playwright smoke test against the composed app: create a Guest Workspace, open a sample, start a Test Run, see it succeed live
- [x] The smoke test runs in CI
- [ ] The deployed demo passes the smoke flow by hand, and the link is added to the README

## Comments

- Lead: four samples seeded into every Guest Workspace (Hello, Order router, Slow and steady, Parent and child), validated and published like a real publish. The Playwright smoke test passed locally against uvicorn and the compose database. The Docker image could not be built in this sandbox (proxy CA). The first CI run failed: the image build lacked `tests/corpus` for the corpus test; fixed in the Dockerfile, and the `smoke` job then passed.
- Held for the human: the deployed-demo check and the README link need the deployment (ticket 02, now an Oracle Cloud VM, ADR-0011).
