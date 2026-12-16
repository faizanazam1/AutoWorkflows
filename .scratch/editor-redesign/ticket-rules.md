# Rules for every editor-redesign ticket

Read `spec.md` and `docs/agents/conventions.md` first. Vocabulary follows `GLOSSARY.md`. These tickets are built by subagents working at the same time, so the rules below keep their work from colliding.

## Isolation

- Work in your own git worktree on your own branch. Never edit the main working tree and never touch another subagent's worktree.
- Commit on your worktree branch as `faizanazam1 <faizanazam1@users.noreply.github.com>`, with no `Co-Authored-By` or `Claude-Session` trailers. Never push. The main agent merges your branch into `claude/friendly-thompson-eg1lpn`.
- This replaces the "do not commit" line in `docs/agents/conventions.md` for this effort only: a branch is the hand-off.

## Write sets

- Each ticket lists the directories it **owns**. Edit files only inside them, plus new files you create.
- The **must not touch** list is a hard rule. If you need a change there, do not make it: record it under "Needs from another ticket" in your hand-off report.
- A **shared file** (named in a ticket) may be edited only to add or delete the lines your ticket is about. Keep such edits minimal, so a merge is mechanical.
- Do not edit `GLOSSARY.md`, `docs/`, `README.md` or `CLAUDE.md`. The main agent updates documentation after it has verified your work.

## Done means

- **Backend tickets:** `uv run ruff check .`, `uv run ruff format --check .`, `uv run lint-imports`, `uv run pyright`, `uv run python scripts/lint_no_now.py` and `uv run pytest -q` all pass. Tests go through the HTTP API and database state, never mocks of the database, no sleeps.
- **Frontend tickets:** `npm run check`, `npm run build` (this includes `tsc`) and `npm test` pass in `frontend/`. Tests are behaviour-level (Testing Library), no snapshots. Old tests for components you replace are rewritten with the new components, not deleted without replacement.
- **UI tickets:** attach Chromium screenshots of what you built, desktop width, dark and light theme, saved in `.scratch/editor-redesign/screenshots/<ticket number>/`. Use the preinstalled Chromium through Playwright. Look at each screenshot yourself and fix what looks wrong before reporting.
- **Do not skip, disable or loosen a test to get green.**

## Hand-off report

End with a short report that lists:

1. What was built, against each acceptance criterion (met / not met, with a reason).
2. Commands you ran and their results.
3. Screenshots, with paths.
4. **Documentation impact**: anything the main agent should record in the glossary, ADRs, `docs/local.md` or the design doc.
5. **Needs from another ticket**: changes you wanted outside your write set.
6. Anything you were unsure about.
