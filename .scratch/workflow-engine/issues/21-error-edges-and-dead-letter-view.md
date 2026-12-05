# 21: Error edges and the Dead-letter queue view

**What to build:** Authors handle failures by connecting a Node's `error` port. Owners see the Dead-letter queue of Unhandled failures.

**Blocked by:** 19 (Edge states and trigger rules)

**Status:** ready-for-agent

- [ ] A failure with the `error` port connected emits `{error_class, message, attempt}` on `error`; the Step is `failed` but handled, and the Run can still succeed
- [ ] Without an Error edge, the failure is Unhandled: downstream Steps become Upstream failed and the Run fails
- [ ] The Dead-letter queue API lists Unhandled failures in failed Runs that haven't been replayed
