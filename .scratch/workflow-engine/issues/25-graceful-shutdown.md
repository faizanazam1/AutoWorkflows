# 25: Graceful shutdown

**What to build:** Restarts are safe. On SIGTERM a worker stops claiming, waits up to 25 seconds for in-flight Steps, and exits; anything left is recovered through lease expiry.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite)

**Status:** resolved

- [x] After SIGTERM no new Steps are claimed
- [x] Steps that finish within 25 s commit normally
- [x] Steps still running at 25 s are recovered by another worker after their lease expires, and a seam B test proves it

## Comments

- Lead: `shutdown_grace_s` (default 25) in Settings. At the deadline in-flight Step and Job tasks are cancelled with no write; their leases lapse and another worker recovers them (seam B: `tests/faults/test_graceful_shutdown.py`).
- Lead: uvicorn runs lifespan shutdown only after its HTTP connections close, and SSE streams can stay open for minutes. `infra/shutdown.py` chains a handler in front of uvicorn's so SIGTERM sets `stop` at once (role `all`).
- Whatever stops the process must wait longer than the grace between SIGTERM and SIGKILL (`docker compose stop -t`).
