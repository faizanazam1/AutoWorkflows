# 23: Retries and error classification

**What to build:** Transient failures retry with backoff, and permanent failures fail at once, following the spec's classification table.

**Blocked by:** 16 (HTTP Node with the SSRF guard), 21 (Error edges and the Dead-letter queue view)

**Status:** resolved

- [x] The default retry policy is 4 attempts, 2 s base, 5 min cap, full jitter; Nodes can override up to 10 attempts; Delay, Condition and Transform default to 1
- [x] Backoff is computed in SQL from `app_now()`, and `advance_time()` tests show the timing
- [x] Every row of the classification table is tested against the scripted HTTP server (status codes, timeouts, resets, DNS, TLS, redirects)
- [x] `Retry-After` is honoured as the larger of its value and the backoff; above 15 min the Step fails with `rate_limited_too_long`
- [x] Exhausted retries follow the Error edge if there is one, and otherwise are Unhandled
- [x] Attempts are recorded and readable through the API, with timings, outcome and error class

## Comments

- Classification lives in `domain/retries.py`; retries are scheduled in the completion transaction (Run lock first, fenced on the lease) with SQL jitter. Retry-After as an HTTP-date is ignored (executors have no clock). Node execution timeouts, `lease_expired` (ticket 24) and SMTP transient errors have no producer yet; the engine retries them once they exist. `connect_timeout` surfaces as `read_timeout` (both retryable).
