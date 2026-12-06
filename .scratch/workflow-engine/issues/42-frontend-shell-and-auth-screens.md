# 42: Frontend shell and auth screens

**What to build:** Users reach the product in the browser: sign up, log in, try the guest demo, and see their Workflows. The frontend uses a typed client generated from the API.

**Blocked by:** 06 (Sign-up, verification and sessions), 08 (Guest Workspace and claiming it), 10 (Workflow Drafts and graph validation)

**Status:** resolved

- [x] The frontend uses Vite, React, TS strict, TanStack Query and Biome
- [x] The TS client is generated from OpenAPI (`openapi-typescript` + `openapi-fetch`), and CI fails if it's out of date
- [x] There are screens for sign-up, verification, login, password reset, log out everywhere, and "Try the demo"
- [x] The Workflow list supports create, enable or disable, and archive

## Comments

- TanStack Query and generated OpenAPI types (`npm run gen:api`; `check:api` in CI; `tests/test_openapi_fresh.py`). No workspace switcher (the backend binds a session to one Workspace). Client uses `/api/v1`. Follow-up: Workflow routes return untyped dicts, so Workflow types in `types.ts` are hand-written until those routes get response models.
