"""Triggers start Runs without a person pressing Run (spec "Triggers").

Only webhook Triggers exist so far (`webhook.py`). The HTTP routes live in `api/`. This package
imports neither `api` nor `engine` (import-linter contract).
"""
