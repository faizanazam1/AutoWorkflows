"""The space guard's thresholds (spec "Data limits and storage", ticket 31). Pure: the database
size is measured in infra/storage.py and passed in.

Above 70 % of the budget, retention drops to 2 days and no Guest Workspace is created. Above 90 %,
new Runs are refused. The comparisons are integer arithmetic, so the boundaries are exact.
"""

from typing import Literal

StorageLevel = Literal["ok", "pressure", "full"]

NORMAL_RETENTION_DAYS = 7
PRESSURE_RETENTION_DAYS = 2


def storage_level(used_bytes: int, budget_bytes: int) -> StorageLevel:
    """`full` above 90 % of the budget, `pressure` above 70 %, otherwise `ok`. Exactly 70 % or
    90 % is not above."""
    if used_bytes * 10 > budget_bytes * 9:
        return "full"
    if used_bytes * 10 > budget_bytes * 7:
        return "pressure"
    return "ok"


def retention_days(level: StorageLevel) -> int:
    """How long a finished root Run is kept. Pressure and full both shorten it to 2 days."""
    return NORMAL_RETENTION_DAYS if level == "ok" else PRESSURE_RETENTION_DAYS
