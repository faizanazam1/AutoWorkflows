# 06: Sign-up, verification and sessions

**What to build:** A visitor signs up with email and password, verifies their email through a link, and logs in and out. Sessions are server-side, with an opaque cookie. Email goes through the `EmailSender` interface; this ticket builds only the console/recording backend.

**Blocked by:** 04 (Workspaces with RLS and tenant guards)

**Status:** resolved

- [x] Sign-up hashes passwords with argon2id and creates the user with their own Workspace as owner
- [x] A verification email is sent through `EmailSender`, and following its link marks the email verified
- [x] Login sets an HttpOnly, Secure, SameSite=Lax cookie pointing at a sessions row; sessions last 14 days and renew on use
- [x] Logout deletes the session
- [x] Mutating routes require the `X-Requested-With` header
- [x] The recording sender in the harness lets tests assert exactly what was sent

## Comments

- Implemented. Login finds the user's Workspace through a SELECT-only `membership_self_read` policy on memberships keyed on `app.user_id` (fail-closed when unset). Sessions renew on every authenticated request.
