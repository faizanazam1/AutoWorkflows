# 42: Frontend shell and auth screens

**What to build:** Users reach the product in the browser: sign up, log in, try the guest demo, and see their Workflows. The frontend uses a typed client generated from the API.

**Blocked by:** 06 (Sign-up, verification and sessions), 08 (Guest Workspace and claiming it), 10 (Workflow Drafts and graph validation)

**Status:** ready-for-agent

- [ ] The frontend uses Vite, React, TS strict, TanStack Query and Biome
- [ ] The TS client is generated from OpenAPI (`openapi-typescript` + `openapi-fetch`), and CI fails if it's out of date
- [ ] There are screens for sign-up, verification, login, password reset, log out everywhere, and "Try the demo"
- [ ] The Workflow list supports create, enable or disable, and archive
