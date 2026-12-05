# The database owns the clock: every query uses app_now()

Leases, `available_at`, deadlines, backoff and cron all compare times in SQL against `app_now()`, never `now()` and never a timestamp computed in Python. `app_now()` returns `clock_timestamp()` unless the connection sets `app.fake_now`, which tests use to control time without sleeping. With one clock source, a worker host whose clock is off can't steal leases. A CI lint check rejects `now()` and `CURRENT_TIMESTAMP` in queries.
