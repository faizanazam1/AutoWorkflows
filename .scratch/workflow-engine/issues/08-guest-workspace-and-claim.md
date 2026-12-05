# 08: Guest Workspace and claiming it

**What to build:** A recruiter clicks "Try the demo" and gets a Guest Workspace, signed in with a session and no password. The last activity time is tracked so the Workspace can expire later (ticket 31). A guest can claim the Workspace by signing up, which keeps its data.

**Blocked by:** 06 (Sign-up, verification and sessions)

**Status:** ready-for-agent

- [ ] One request creates a Guest Workspace and a guest session
- [ ] Every authenticated request by a guest updates the Workspace's last activity time
- [ ] Signing up from a guest session converts the Guest Workspace into a normal one owned by the new user, keeping all its data
- [ ] Guest Workspaces can't be used as an email send target
