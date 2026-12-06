# 50: Approval Node and the approvals UI

**What to build:** A person gates a risky step by approving or rejecting it in the UI.

**Blocked by:** 48 (Suspend and resume, and the Delay Node), 45 (Run history and the live timeline)

**Status:** resolved

- [x] The Approval Node has `approved` and `rejected` ports
- [x] A Pending approvals list in the UI and API; only editors can decide
- [x] The decision, the approver and any comment are recorded as Run events and in the audit log
- [x] Timeouts behave like the Wait Node

## Comments

- Lead: an `approvals` table (migration 0031) holds one row per suspend; `Suspend.approval` in the node SDK lets the engine open it without knowing the node type. Decisions lock Run, then approval, then Step; two concurrent decisions give one 200 and one 409 `approval_decided`. A pending approval whose Step is no longer waiting is 409 `approval_closed`.
- A cancelled Run leaves its approval row `pending`; the pending list hides it because its Step is not waiting. Timeouts set it `timed_out` and the Step fails `approval_timeout`.
- Lead (code review): an Approval timeout fails `approval_timeout`, not `wait_timeout`: same mechanism as Wait, a more specific class.
