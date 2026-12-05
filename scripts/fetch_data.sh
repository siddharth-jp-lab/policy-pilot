#!/usr/bin/env bash
# Fetch the P1-POLICYPILOT challenge data (corpus, registry, case DB, real regs,
# change releases, eval questions) into ./data/challenge. Idempotent.
set -euo pipefail
REPO_URL="${CHALLENGE_REPO_URL:-https://github.com/fnusatvik07/p1-policypilot.git}"
DEST="${1:-$(cd "$(dirname "$0")/.." && pwd)/data/challenge}"
if [ -f "$DEST/eval/questions_public.jsonl" ] && [ -f "$DEST/data/db/harborline_disputes.sqlite" ]; then
  echo "challenge data already present at $DEST"; exit 0
fi
rm -rf "$DEST"
mkdir -p "$(dirname "$DEST")"
git clone --depth 1 --filter=blob:none --sparse "$REPO_URL" "$DEST"
git -C "$DEST" sparse-checkout set data changes eval
echo "challenge data fetched into $DEST"
