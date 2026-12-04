"""Results between Cloud Run Jobs and the gateway. Jobs push results/ (benchmark reports,
the trust table) and runs/ (voice runs) to gs://$SAATHI_BUCKET/; the gateway pulls the
small files it serves (report.json, trust_table.json) at start and every few minutes.
Locally (no bucket) both are no-ops."""
from __future__ import annotations

import os
import time

from . import config

SERVED = ("report.json", "trust_table.json", "summary.json")
_last_pull = 0.0


def _bucket():
    if config.STORE != "google" or not config.BUCKET:
        return None
    from google.cloud import storage
    return storage.Client(project=config.PROJECT or None).bucket(config.BUCKET)


def push(dirs=("results", "runs")) -> int:
    b = _bucket()
    if b is None:
        return 0
    n = 0
    for d in dirs:
        for root, _, files in os.walk(d):
            for f in files:
                p = os.path.join(root, f)
                b.blob(p.replace(os.sep, "/")).upload_from_filename(p)
                n += 1
    return n


def pull(every_s: float = 300) -> int:
    global _last_pull
    b = _bucket()
    if b is None or time.time() - _last_pull < every_s:
        return 0
    _last_pull = time.time()
    n = 0
    for prefix in ("results/", "runs/"):
        for blob in b.list_blobs(prefix=prefix):
            if os.path.basename(blob.name) in SERVED:
                os.makedirs(os.path.dirname(blob.name), exist_ok=True)
                blob.download_to_filename(blob.name)
                n += 1
    return n


if __name__ == "__main__":
    print("pushed", push())
