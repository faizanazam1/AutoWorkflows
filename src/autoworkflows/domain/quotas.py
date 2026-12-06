"""Per-Workspace quota values (spec "Outbound integrations and protection", ticket 37).

Pure data: the values come from settings (infra.settings) and are passed to the code that
enforces them. Every field is a positive int. None of them can be unlimited (ADR-0010).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Quotas:
    workflows: int
    nodes_per_workflow: int
    runs_per_day: int
    steps_per_day: int
    http_per_min: int
    emails_per_day: int
    discord_per_min: int
    webhook_per_min: int
    loop_items: int
    min_schedule_interval_s: int
    max_run_timeout_s: int
