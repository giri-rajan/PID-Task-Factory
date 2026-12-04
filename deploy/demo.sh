#!/usr/bin/env bash
# Public hackathon demo: one Cloud Run service that serves the app and the voice gateway.
# No sign-in (anyone with the URL can use it and spends Gemini credit on this project).
# State (permits, log) lives on the one instance's disk and resets when it restarts;
# demo drawings, users and the labelled placeholder trust envelope are seeded at start.
# For the full production setup (Firestore, Chat approvals, sign-in) use deploy.sh.
#
#   PROJECT=eastern-thinker-239711 ./deploy/demo.sh
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT=${PROJECT:-$(gcloud config get-value project 2>/dev/null)}
REGION=${REGION:-us-central1}
SERVICE=${SERVICE:-saathi-demo}
SA_NAME=saathi-demo
SA=$SA_NAME@$PROJECT.iam.gserviceaccount.com
REPO=$REGION-docker.pkg.dev/$PROJECT/saathi
IMAGE=$REPO/saathi:demo-$(date +%Y%m%d-%H%M%S)
gc() { gcloud --project "$PROJECT" --quiet "$@"; }

echo "== APIs"
gc services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  aiplatform.googleapis.com logging.googleapis.com

echo "== service account (Vertex AI user, log writer)"
gc iam service-accounts describe "$SA" >/dev/null 2>&1 || \
  gc iam service-accounts create "$SA_NAME" --display-name "Saathi demo gateway"
for r in roles/aiplatform.user roles/logging.logWriter; do
  gc projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role "$r" --condition=None >/dev/null
done

echo "== image"
gc artifacts repositories describe saathi --location "$REGION" >/dev/null 2>&1 || \
  gc artifacts repositories create saathi --repository-format docker --location "$REGION"
BUILD=$(mktemp)
cat > "$BUILD" <<EOF
steps:
- name: gcr.io/cloud-builders/docker
  args: [build, -f, deploy/Dockerfile, -t, "$IMAGE", .]
images: ["$IMAGE"]
options: {logging: CLOUD_LOGGING_ONLY}
EOF
gc builds submit --region "$REGION" --config "$BUILD" .
rm -f "$BUILD"

echo "== Cloud Run (public, one warm instance, WebSockets up to 60 min)"
gc run deploy "$SERVICE" --image "$IMAGE" --region "$REGION" --service-account "$SA" \
  --allow-unauthenticated --min-instances 1 --max-instances 1 --session-affinity \
  --no-cpu-throttling --cpu 2 --memory 2Gi --timeout 3600 --concurrency 40 \
  --set-env-vars "GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_LOCATION=$REGION,SAATHI_MODEL_LOCATION=global,SAATHI_STORE=local,SAATHI_LOCAL_DIR=/tmp/saathi" \
  --command sh --args "-c,python -m saathi seed-demo --demo-envelope && exec uvicorn saathi.gateway:app --host 0.0.0.0 --port \${PORT:-8080} --ws-ping-interval 20"

URL=$(gc run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')
echo
echo "Live: $URL/#/field"
