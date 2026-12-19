## Agent skills

### Issue tracker

Issues are tracked as local markdown files under `.scratch/<feature>/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Five canonical roles, using the default label strings: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## Commits

Commit as `faizanazam1 <faizanazam1@users.noreply.github.com>`. Do not add `Co-Authored-By` or `Claude-Session` trailers to commit messages.

This is enforced: `.claude/settings.json` turns off attribution and sets the git identity (also in cloud sessions), its SessionStart hook points `core.hooksPath` at `.githooks` (whose `commit-msg` strips Claude trailers), and the CI `authorship` job fails on any commit authored by Claude or carrying a Claude trailer. Push and open PRs only through the user's connected GitHub account (`gh` / the GitHub app), never with another identity.

## Running

The project runs locally with `docker compose up` (`docs/adr/0010-local-only-no-deployment.md`). It also has a hosted preview for checking the UI: Cloudflare Pages (SPA plus a forwarding Function, behind Cloudflare Access), Render (`render.yaml`) and Neon (`docs/adr/0016-hosted-preview-pages-render-neon.md`, `docs/deploy.md`). Keep local defaults working with no setup; hosted-only behaviour is switched on by settings such as `AW_PROXY_SECRET`.
