#!/usr/bin/env bash
# Every Claude Code session in this repo (local or cloud) commits as the repo owner, and the
# commit-msg hook in .githooks strips any Claude co-author or session trailer.
set -e
cd "$(git rev-parse --show-toplevel)"
git config user.name "faizanazam1"
git config user.email "faizanazam1@users.noreply.github.com"
git config core.hooksPath .githooks
