#!/usr/bin/env bash
# Full evaluation, before and after each change release (needs OpenAI credits).
#
#   r0  all 117 questions, no releases applied
#   r1  change-sensitive questions after release-01
#   r2  change-sensitive questions after release-02
#   r3  all 117 questions after release-03  -> submission/predictions.jsonl
#
# Resumable: re-running continues unfinished runs (var/eval/<run>/details.partial.jsonl).
# Start over with FRESH=1.
set -euo pipefail
cd "$(dirname "$0")/.."
CONC="${CONCURRENCY:-6}"
pp() { uv run policy-pilot "$@"; }

if [ "${FRESH:-0}" = "1" ]; then rm -rf var/eval/r0 var/eval/r1 var/eval/r2 var/eval/r3; fi

echo "== reset to the pre-release state (store + working corpus; graph is date-filtered)"
pp ingest --no-graph --no-verbose
pp index --no-verbose                       # no-op when the graph is complete

pp eval --run r0 --concurrency "$CONC" --no-verbose

pp apply-changes --release release-01 --no-verbose
pp eval --run r1 --subset change --concurrency "$CONC" --no-verbose

pp apply-changes --release release-02 --no-verbose
pp eval --run r2 --subset change --concurrency "$CONC" --no-verbose

pp apply-changes --release release-03 --no-verbose
pp eval --run r3 --concurrency "$CONC" --no-verbose

mkdir -p submission
cp var/eval/r3/predictions.jsonl submission/predictions.jsonl
pp changes-log
pp report --runs r0,r1,r2,r3
echo "done: submission/predictions.jsonl, submission/eval_runs.md"
