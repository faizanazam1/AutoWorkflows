# 08: Guest Workspace and claiming it

**What to build:** A recruiter clicks "Try the demo" and gets a Guest Workspace, signed in with a session and no password. The last activity time is tracked so the Workspace can expire later (ticket 31). A guest can claim the Workspace by signing up, which keeps its data.

**Blocked by:** 06 (Sign-up, verification and sessions)

**Status:** resolved

- [x] One request creates a Guest Workspace and a guest session
- [x] Every authenticated request by a guest updates the Workspace's last activity time
- [x] Signing up from a guest session converts the Guest Workspace into a normal one owned by the new user, keeping all its data
- [x] Guest Workspaces can't be used as an email send target

## Comments

- Implemented. Guests are users with is_guest=true and no email/password. Claiming via signup converts the same user and Workspace in place. `seed_guest_workspace` is a no-op hook for ticket 47; `infra/email_targets.verified_send_target` is for the Email Node.
