# The React app is served by the API process, on the same origin

The built frontend is served by FastAPI (static files plus an SPA fallback) from the same service and origin as `/api`, `/hooks` and SSE. We did not use Vercel, Netlify or Cloudflare Pages.

Reason: free frontend hosts and free API hosts sit on different registrable domains (`pages.dev`, `vercel.app` and `up.railway.app` are each on the Public Suffix List). That makes every API call cross-site. The `SameSite=Lax` session cookie would not be sent, and `SameSite=None` becomes a third-party cookie that Safari blocks and Firefox partitions. Serving from one origin also means no CORS and one image.

> **Hosted plan.** The reason above came from free hosting. The project now runs locally only ([ADR-0010](0010-local-only-no-deployment.md)); one origin still means no CORS and one image, so the decision is unchanged.
