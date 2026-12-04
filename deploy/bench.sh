#!/bin/sh
# Cloud Run Job 'pidfactory-bench': run the benchmark durably and hand the results back.
#   args: the `pidfactory run` arguments, e.g. --data data/levels --models gemini:gemini-3.8-flash
# 1. pull results/ from Cloud Storage (baselines, and earlier answers so a retry resumes)
# 2. run, pushing the answers every minute (progress for the app; nothing lost on a stop)
# 3. score (report.json, report.md, charts), rebuild the app bundle, push both back
data=data/levels; prev=""
for a in "$@"; do [ "$prev" = "--data" ] && data="$a"; prev="$a"; done
suite=$(basename "$data")

python -m saathi.sync pull-all results/levels/ results/sweeps/
# answers only: the report pulled at start must not overwrite a newer one in the bucket
( while sleep 60; do python -m saathi.sync push results/"$suite"/*.jsonl >/dev/null 2>&1; done ) &
ticker=$!

python -m pidfactory run "$@"
status=$?
kill "$ticker" 2>/dev/null

python -m pidfactory score --data "$data" || status=1
# the app bundle covers both suites: refresh the other one, which may have changed meanwhile
other=$([ "$suite" = levels ] && echo sweeps || echo levels)
python -m saathi.sync pull-all "results/$other/"
python -m pidfactory app --suite data/levels --suite data/sweeps || status=1
python -m saathi.sync push "results/$suite" app/data/bundle.json
exit $status
