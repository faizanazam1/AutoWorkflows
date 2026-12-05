# 06: Sign-up, verification and sessions

**What to build:** A visitor signs up with email and password, verifies their email through a link, and logs in and out. Sessions are server-side, with an opaque cookie. Email goes through the `EmailSender` interface; this ticket builds only the console/recording backend.

**Blocked by:** 04 (Workspaces with RLS and tenant guards)

**Status:** ready-for-agent

- [ ] Sign-up hashes passwords with argon2id and creates the user with their own Workspace as owner
- [ ] A verification email is sent through `EmailSender`, and following its link marks the email verified
- [ ] Login sets an HttpOnly, Secure, SameSite=Lax cookie pointing at a sessions row; sessions last 14 days and renew on use
- [ ] Logout deletes the session
- [ ] Mutating routes require the `X-Requested-With` header
- [ ] The recording sender in the harness lets tests assert exactly what was sent
