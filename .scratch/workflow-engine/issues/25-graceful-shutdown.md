# 25: Graceful shutdown

**What to build:** Redeploys are safe. On SIGTERM a worker stops claiming, waits up to 25 seconds for in-flight Steps, and exits; anything left is recovered through lease expiry.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite)

**Status:** ready-for-agent

- [ ] After SIGTERM no new Steps are claimed
- [ ] Steps that finish within 25 s commit normally
- [ ] Steps still running at 25 s are recovered by another worker after their lease expires, and a seam B test proves it
