#!/usr/bin/env bash
# Extract ./ai (with its full git history) into a standalone repository.
#   scripts/split_ai_repo.sh ../federalapp-ai
# `ai/` has its own pyproject.toml, README, evals and never imports from `app/`, so the split is lossless.
set -euo pipefail
dest="${1:?usage: split_ai_repo.sh <new-repo-dir>}"
branch="ai-split-$(date +%s)"
git subtree split --prefix=ai -b "$branch"
mkdir -p "$dest" && cd "$dest" && git init -q && git pull -q "$OLDPWD" "$branch"
cd "$OLDPWD" && git branch -D "$branch" -q
echo "standalone AI repo created at $dest  (add a remote and push)"
