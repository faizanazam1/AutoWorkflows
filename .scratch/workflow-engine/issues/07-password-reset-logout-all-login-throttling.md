# 07: Password reset, log out everywhere, login throttling

**What to build:** Users can recover access and kill stolen sessions, and accounts can't be brute-forced or enumerated.

**Blocked by:** 06 (Sign-up, verification and sessions)

**Status:** resolved

- [x] A password reset email contains a one-time token, stored hashed and valid for 30 minutes; it works once
- [x] Resetting or changing the password deletes all of the user's sessions
- [x] "Log out everywhere" deletes all of the user's sessions
- [x] After 5 failed logins per (IP, email) in 15 minutes, further attempts get 429
- [x] Login and reset messages are identical whether or not the email exists

## Comments

- Implemented. Failed logins are recorded per (IP, email); reset emails go to any existing account (account emails don't need a verified address). Uvicorn runs with proxy headers so the real client IP is used.
