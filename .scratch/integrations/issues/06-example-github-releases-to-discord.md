# 06: Example: GitHub releases to Discord with a polling Trigger

**What to build:** A working, importable example that shows the polling Trigger end to end, and a test that proves it, so the feature is visible and not only present in the API.

**Blocked by:** none

**Status:** resolved

## Context

The polling Trigger is complete (`triggers/poll.py`, `engine/poll_trigger.py`, editor UI in `frontend/src/editor/triggers/`), but nothing shows it in use. Starter workflows can't: they must run with no credentials and no network (`api/starters.py`), and a Workflow export never carries Triggers or Credentials (`api/routes/workflow_transfer.py`).

## Acceptance criteria

- [x] `examples/github-releases-to-discord.json`: a Workflow export (`format_version` 1) whose Draft has a Transform Node that shapes a release into a message and a Discord Node that refers to a Credential by name (`{"$credential": {"name": "Discord", "kind": "discord_webhook"}}`).
- [x] `examples/README.md` gives the three manual steps: create a `discord_webhook` Credential named "Discord", import the file, add a polling Trigger on `GET https://api.github.com/repos/<owner>/<repo>/releases` with items `$` and key `id`, then publish and enable. It shows the exact Trigger config JSON.
- [x] An integration test does the same through the API against scripted servers (GitHub and Discord): import, add the Trigger, run the Baseline poll (no Run), add one release on the scripted server, poll again, assert exactly one Run and one Discord post, poll again, assert no new Run.
- [x] All checks in `spec.md` pass.

## Open question for the reviewer

Whether `examples/` should also be offered in the UI (for example an "Import example" item). Not part of this ticket.

## Comments

- Poll Runs receive `{"item", "key"}`, so the Transform reads `trigger.item.*`. The README's Trigger config adds GitHub's `Accept` and `X-GitHub-Api-Version` headers; the test uses the same config pointed at the scripted server and imports the committed JSON from disk. Reuses the Discord origin seam by importing its autouse fixture. GitHub returns at most the 30 newest releases per poll.
