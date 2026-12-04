# One image for the Saathi gateway (Cloud Run service) and the batch jobs (Cloud Run Jobs).
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 GOOGLE_GENAI_USE_VERTEXAI=true SAATHI_STORE=google
WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY pidfactory pidfactory
COPY saathi saathi
COPY voicefactory voicefactory
COPY app app
COPY data/levels data/levels
COPY data/sweeps data/sweeps
COPY data/demo data/demo
COPY deploy/job.sh /usr/local/bin/job
COPY deploy/bench.sh /usr/local/bin/bench
# Service: the gateway. Jobs override the command with `job <module> <args>`.
CMD exec uvicorn saathi.gateway:app --host 0.0.0.0 --port ${PORT:-8080} --ws-ping-interval 20
