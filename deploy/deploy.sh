#!/usr/bin/env bash
# P&ID Saathi on Google Cloud. Run from the repo root:
#   PROJECT=my-project BILLING_ACCOUNT=XXXXXX-XXXXXX-XXXXXX ./deploy/deploy.sh
# BILLING_ACCOUNT is optional: when set, the project is linked to it first (this starts billing).
# Steps are idempotent; re-run after code changes. Every service is Google's.
set -euo pipefail
PROJECT=${PROJECT:?set PROJECT}
REGION=${REGION:-us-central1}
BUCKET=${BUCKET:-$PROJECT-saathi}
REPO=$REGION-docker.pkg.dev/$PROJECT/saathi
IMAGE=$REPO/saathi:$(date +%Y%m%d-%H%M%S)
SA=saathi-gateway@$PROJECT.iam.gserviceaccount.com
JOB_SA=saathi-jobs@$PROJECT.iam.gserviceaccount.com
SCHED_SA=saathi-scheduler@$PROJECT.iam.gserviceaccount.com
gc() { echo "+ gcloud $*"; gcloud --project "$PROJECT" "$@"; }

if [ -n "${BILLING_ACCOUNT:-}" ]; then
  echo "== billing: link $PROJECT to $BILLING_ACCOUNT"
  gcloud billing projects link "$PROJECT" --billing-account "$BILLING_ACCOUNT"
fi

echo "== APIs"
gc services enable aiplatform.googleapis.com run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  firestore.googleapis.com storage.googleapis.com texttospeech.googleapis.com discoveryengine.googleapis.com \
  chat.googleapis.com bigquery.googleapis.com logging.googleapis.com secretmanager.googleapis.com \
  cloudscheduler.googleapis.com identitytoolkit.googleapis.com firebase.googleapis.com

echo "== service accounts and roles (least privilege)"
for a in saathi-gateway saathi-jobs saathi-scheduler; do
  gc iam service-accounts describe "$a@$PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1 || gc iam service-accounts create "$a"
done
for r in roles/aiplatform.user roles/datastore.user roles/storage.objectAdmin roles/logging.logWriter \
         roles/discoveryengine.viewer roles/run.developer roles/iam.serviceAccountUser; do
  gc projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role "$r" --condition=None >/dev/null
done
for r in roles/aiplatform.user roles/datastore.user roles/storage.objectAdmin roles/logging.logWriter \
         roles/bigquery.dataEditor roles/bigquery.jobUser roles/discoveryengine.editor; do
  gc projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$JOB_SA" --role "$r" --condition=None >/dev/null
done
# Gemini-TTS through Cloud TTS needs no extra role beyond an enabled API for the job's identity.

echo "== storage, Firestore, BigQuery"
gcloud storage buckets describe "gs://$BUCKET" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud storage buckets create "gs://$BUCKET" --project "$PROJECT" --location "$REGION" --uniform-bucket-level-access
gc firestore databases describe >/dev/null 2>&1 || gc firestore databases create --location "$REGION"
bq --project_id "$PROJECT" show saathi >/dev/null 2>&1 || bq --project_id "$PROJECT" mk --location US saathi

echo "== image"
gc artifacts repositories describe saathi --location "$REGION" >/dev/null 2>&1 || \
  gc artifacts repositories create saathi --repository-format docker --location "$REGION"
.venv/bin/python -m pidfactory app >/dev/null      # app/data bundle for the workspace screens
BUILD=$(mktemp)
printf 'steps:\n- name: gcr.io/cloud-builders/docker\n  args: [build, -f, deploy/Dockerfile, -t, "%s", .]\nimages: ["%s"]\n' "$IMAGE" "$IMAGE" > "$BUILD"
gc builds submit --region "$REGION" --config "$BUILD" .

ENVS="GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_LOCATION=$REGION,SAATHI_BUCKET=$BUCKET,SAATHI_STORE=google,SAATHI_BENCH_JOB=pidfactory-bench"
ENVS="$ENVS,SAATHI_CHAT_SPACE=${CHAT_SPACE:-},SAATHI_SEARCH_DATASTORE=${SEARCH_DATASTORE:-},SAATHI_SCHEDULER_SA=$SCHED_SA"

echo "== gateway (Cloud Run service; WebSockets need a long request timeout)"
gc run deploy saathi-gateway --image "$IMAGE" --region "$REGION" --service-account "$SA" \
  --set-env-vars "$ENVS" --timeout 3600 --session-affinity --min-instances 1 --cpu 2 --memory 2Gi \
  --allow-unauthenticated   # app users are checked by Identity Platform tokens inside the gateway
URL=$(gcloud run services describe saathi-gateway --project "$PROJECT" --region "$REGION" --format 'value(status.url)')
gc run services update saathi-gateway --region "$REGION" \
  --update-env-vars "SAATHI_GATEWAY_URL=$URL/tasks/approval-sweep,SAATHI_CHAT_AUDIENCE=$URL/chat/events"

echo "== jobs (benchmark, voice factory, ingest)"
for j in pidfactory-bench voicefactory saathi-ingest; do
  mod=$( [ "$j" = pidfactory-bench ] && echo pidfactory || ([ "$j" = voicefactory ] && echo voicefactory || echo saathi) )
  if [ "$j" = pidfactory-bench ]; then cmd=(--command bench); else cmd=(--command job --args "$mod"); fi
  gc run jobs deploy "$j" --image "$IMAGE" --region "$REGION" --service-account "$JOB_SA" \
    --set-env-vars "$ENVS" "${cmd[@]}" --task-timeout 6h --max-retries 1 --cpu 2 --memory 4Gi
done

echo "== approver timeout: Cloud Scheduler every 5 minutes"
gc run services add-iam-policy-binding saathi-gateway --region "$REGION" \
  --member "serviceAccount:$SCHED_SA" --role roles/run.invoker >/dev/null
gc scheduler jobs describe saathi-approval-sweep --location "$REGION" >/dev/null 2>&1 && \
  gc scheduler jobs delete saathi-approval-sweep --location "$REGION" --quiet
gc scheduler jobs create http saathi-approval-sweep --location "$REGION" --schedule "*/5 * * * *" \
  --uri "$URL/tasks/approval-sweep" --http-method POST \
  --oidc-service-account-email "$SCHED_SA" --oidc-token-audience "$URL/tasks/approval-sweep"

echo "== web app (Firebase Hosting); WebSockets go straight to Cloud Run"
cat > app/saathi-config.js <<JS
window.SAATHI = { gateway: "$URL", firebase: ${FIREBASE_WEB_CONFIG:-null} };
JS
(cd deploy && firebase deploy --project "$PROJECT" --only hosting,firestore)

echo "== seed demo drawings and users into Firestore, index the SOPs"
GOOGLE_CLOUD_PROJECT=$PROJECT SAATHI_STORE=google SAATHI_BUCKET=$BUCKET .venv/bin/python -m saathi seed-demo
[ -n "${SEARCH_DATASTORE:-}" ] && GOOGLE_CLOUD_PROJECT=$PROJECT SAATHI_SEARCH_DATASTORE=$SEARCH_DATASTORE .venv/bin/python -m saathi index-sops

echo "== text agent: Agent Engine (+ Gemini Enterprise if GE_APP is set)"
GOOGLE_CLOUD_PROJECT=$PROJECT GOOGLE_CLOUD_LOCATION=$REGION .venv/bin/python -m saathi deploy-agent ${GE_APP:+--register $GE_APP}

echo "Gateway: $URL"
echo "Chat app: see deploy/chat-app.json (endpoint $URL/chat/events)"
