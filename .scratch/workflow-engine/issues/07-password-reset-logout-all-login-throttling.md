# 07: Password reset, log out everywhere, login throttling

**What to build:** Users can recover access and kill stolen sessions, and accounts can't be brute-forced or enumerated.

**Blocked by:** 06 (Sign-up, verification and sessions)

**Status:** ready-for-agent

- [ ] A password reset email contains a one-time token, stored hashed and valid for 30 minutes; it works once
- [ ] Resetting or changing the password deletes all of the user's sessions
- [ ] "Log out everywhere" deletes all of the user's sessions
- [ ] After 5 failed logins per (IP, email) in 15 minutes, further attempts get 429
- [ ] Login and reset messages are identical whether or not the email exists
