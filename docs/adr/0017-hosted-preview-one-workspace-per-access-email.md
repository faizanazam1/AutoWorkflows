# On the hosted preview, Cloudflare Access names the person, and each email gets its own Workspace

Partly supersedes [ADR-0012](0012-no-accounts-single-local-owner.md), for the hosted preview ([ADR-0016](0016-hosted-preview-pages-render-neon.md)) only. Run locally, nothing changes: one local owner, one hidden Workspace, "local" as the actor.

On the hosted preview everyone Cloudflare Access let in shared the one local Workspace, so each person saw and could change everyone else's Workflows and Credentials. Access already knows who each person is. After sign-in it adds a signed JWT in the `Cf-Access-Jwt-Assertion` header to every request it lets through, and the Pages Function forwards every header to Render. The API now checks that token and gives each email its own Workspace.

## How

- **Settings.** `AW_ACCESS_TEAM_DOMAIN` (the team's `<team>.cloudflareaccess.com`) and `AW_ACCESS_AUD` (the Access application's AUD tag) switch on per-user mode. Both or neither must be set, and they need `AW_PROXY_SECRET`, or the app refuses to start. Without the proxy secret the `*.onrender.com` address would take any request, and a token copied from a browser would be the only thing between the internet and the app. Unset, which is the local default, the app runs as before.
- **The token** (`api/access.py`). The signature must be RS256 by one of the team's public keys from `https://<team>/cdn-cgi/access/certs`. Those keys are cached in the process and refetched when a token names a key id the cache does not hold, at most once every 10 seconds. The issuer must be `https://<team>`, the audience the AUD tag, and the token unexpired. Its `email` claim is lower-cased and used. Service tokens have no email and are refused. No plain header is trusted, `Cf-Access-Authenticated-User-Email` included. A request without a valid token gets a 401 problem response (`access_token_missing` or `access_token_invalid`), or 503 if the keys cannot be fetched.
- **Exempt paths** are those the proxy gate exempts: `/hooks/` (webhook intake and Wait resume URLs carry their own token, and Access bypasses them) and `GET /api/v1/health`. A webhook starts its Run in the Workspace that owns the Trigger, as it always did.
- **One Workspace per email** (`infra/tenancy.py`). The Workspace's id is derived from the email (UUIDv5 under a fixed namespace), and `workspaces.owner_email` (unique, nullable) records it. The API role sees a Workspace row only once its id is the transaction's tenant, so it could not look a row up by email. A derived id is known before the row is read. The first request inserts the row with `ON CONFLICT DO NOTHING`, so two first requests at once, even on two processes, end with one row. Each process caches the emails it has seen.
- **The actor** in audit rows and Approval decisions is the email. Locally it stays "local".
- Nothing else changed. Every other path already scoped by the Workspace on the row or in the request context, never by the local constant: webhook intake and Wait resume (found by token), the live Run stream, the engine, schedules and polling Triggers, per-Workspace rate limits, Credentials, starters, import and export.

## Consequences

- **Rows already in the local Workspace stay there, in no one's space.** The hosted database had Workflows, Runs and Credentials in the local Workspace from before this change. They are not moved, and no signed-in person sees them. Moving them to one email is a manual SQL step, if it is ever wanted.
- **Who gets in is still decided by the Access policy.** Anyone it lets in gets a fresh, empty Workspace on their first request. Letting more people in is a change to the policy, made in the Zero Trust dashboard ([docs/deploy.md](../deploy.md)). The free plan covers 50 seats.
- **A person cannot share a Workspace with someone else.** There are no invitations or roles. That is enough for a preview where each person tries the app on their own.
- **Workspaces are never deleted.** Someone removed from the policy can no longer reach theirs, but its rows stay.

## Considered

- **Trusting `Cf-Access-Authenticated-User-Email`.** Simpler, but it is a plain header. Anyone who reached the Render service, or a mistake in the proxy, could set it to any email.
- **Accounts in the app.** ADR-0012 removed them on purpose. Access already does sign-in, so the app needs only to read the result.
- **Looking the Workspace up by email through the engine role, or through a `SECURITY DEFINER` function.** The engine role is for the scheduling core only (ADR-0005), and a function would need a migration and a grant for one lookup that a derived id avoids.
