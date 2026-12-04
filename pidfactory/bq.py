"""BigQuery writer for benchmark and Voice Task Factory results (dataset SAATHI_BQ_DATASET).
Tables are created on first write with an autodetected schema; rows are appended."""
from __future__ import annotations

import json
import os


def write(table: str, rows: list[dict], dataset: str | None = None, project: str | None = None) -> str:
    from google.cloud import bigquery
    project = project or os.environ.get("GOOGLE_CLOUD_PROJECT")
    dataset = dataset or os.environ.get("SAATHI_BQ_DATASET", "saathi")
    client = bigquery.Client(project=project)
    client.create_dataset(bigquery.Dataset(f"{client.project}.{dataset}"), exists_ok=True)
    ref = f"{client.project}.{dataset}.{table}"
    # nested values as JSON strings keep the schema stable across runs
    flat = [{k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in r.items()}
            for r in rows]
    job = client.load_table_from_json(flat, ref, job_config=bigquery.LoadJobConfig(
        autodetect=True, write_disposition="WRITE_APPEND",
        schema_update_options=[bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION]))
    job.result()
    return ref
