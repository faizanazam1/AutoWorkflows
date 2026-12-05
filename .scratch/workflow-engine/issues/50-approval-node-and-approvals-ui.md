# 50: Approval Node and the approvals UI

**What to build:** A person gates a risky step by approving or rejecting it in the UI.

**Blocked by:** 48 (Suspend and resume, and the Delay Node), 45 (Run history and the live timeline)

**Status:** ready-for-agent

- [ ] The Approval Node has `approved` and `rejected` ports
- [ ] A Pending approvals list in the UI and API; only editors can decide
- [ ] The decision, the approver and any comment are recorded as Run events and in the audit log
- [ ] Timeouts behave like the Wait Node
