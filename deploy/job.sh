#!/bin/sh
# Cloud Run Job entry: run a module's command, then push results/ and runs/ to Cloud Storage
# so the gateway (and the next job) can read them.   job pidfactory run --data data/levels ...
mod="$1"; shift
python -m "$mod" "$@"
status=$?
python -m saathi.sync
exit $status
