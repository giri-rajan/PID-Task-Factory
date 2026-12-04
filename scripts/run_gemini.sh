#!/usr/bin/env bash
# Runs every Gemini benchmark the Innodata deck needs, then rebuilds reports and evidence.
# Usage (from the repo root, after `gcloud auth application-default login`):
#   bash scripts/run_gemini.sh            # full runs
#   bash scripts/run_gemini.sh smoke      # 40-task check only
# Output is also written to logs/run_gemini.log. Re-run the same command to retry failures:
# successful answers are cached.
set -uo pipefail
cd "$(dirname "$0")/.."
[ -f .venv/bin/activate ] && source .venv/bin/activate
mkdir -p logs
exec > >(tee -a logs/run_gemini.log) 2>&1
FLASH=gemini:gemini-3.8-flash
PRO=gemini:gemini-3.1-pro-preview
step() { echo; echo "=== $(date '+%H:%M:%S') $*"; "$@" || echo "!!! step failed: $*"; }

step python -m pidfactory run --data data/levels --models "$FLASH" --limit 40
[ "${1:-}" = "smoke" ] && exit 0

step python -m pidfactory run --data data/levels --models "$FLASH,$PRO" --text-only --workers 4
step python -m pidfactory run --data data/levels --models "$FLASH@low,$FLASH@tiles" --levels 4,5 --workers 4
step python -m pidfactory run --data data/sweeps --models "$FLASH" --workers 4
step python -m pidfactory extract-score --data data/levels --limit 20

step python -m pidfactory score --data data/levels
step python -m pidfactory score --data data/sweeps
step python -m pidfactory samples  --suite data/levels --suite data/sweeps
step python -m pidfactory validate --suite data/levels --suite data/sweeps
echo; echo "=== done $(date '+%H:%M:%S'). Check above for 'errors' or '!!! step failed'; re-run to retry."
