"""Error classification for retries (spec "Retries and error classification"). Pure.

Which failures a retry can fix. The engine retries a Step only when its executor marks the
failure retryable and attempts remain; this module decides the HTTP Node's marks. Backoff itself
is computed in SQL from app_now() (engine/transitions.py), so the clock stays in the database.
"""

from typing import Final

# Retry-After longer than this fails the Step as rate_limited_too_long, not after a wait.
RATE_LIMIT_MAX_WAIT_S: Final = 900.0

_TRANSIENT_CLIENT_STATUSES: Final = frozenset({408, 425, 429})
# 501 Not Implemented and 505 HTTP Version Not Supported say the same thing on every retry.
_PERMANENT_SERVER_STATUSES: Final = frozenset({501, 505})

# Transport failures that a retry cannot fix. Every other transport kind is retryable: a
# connection refused or reset, a timeout, a DNS server failure, or an unclassified error.
_FATAL_TRANSPORT_KINDS: Final = frozenset({"dns_nxdomain", "tls_invalid"})


def http_status_retryable(status: int) -> bool:
    """HTTP 408, 425, 429 and 5xx other than 501 and 505 are retryable. Other 4xx are not."""
    if status in _TRANSIENT_CLIENT_STATUSES:
        return True
    return 500 <= status <= 599 and status not in _PERMANENT_SERVER_STATUSES


def transport_error_retryable(kind: str) -> bool:
    """Whether a failed connection of this kind (connect_refused, dns_nxdomain, ...) may be
    retried. A name that does not exist and a certificate that does not verify stay failed."""
    return kind not in _FATAL_TRANSPORT_KINDS


def parse_retry_after(value: str | None) -> float | None:
    """The seconds in a Retry-After header, or None when absent or not a number of seconds.

    Only the delta-seconds form is read. An HTTP-date would need the current time, and executors
    have no clock, so a date is treated as absent and the backoff applies alone.
    """
    if value is None:
        return None
    text = value.strip()
    if not text.isdigit():
        return None
    return float(text)


def retry_after_within_limit(seconds: float) -> bool:
    """True when a server's Retry-After is short enough to wait for."""
    return seconds <= RATE_LIMIT_MAX_WAIT_S
