"""Results between Cloud Run Jobs, the gateway and you, through gs://$SAATHI_BUCKET/.

- A benchmark job pulls results/<suite>/ (baselines and any earlier answers, so a rerun
  resumes), pushes its answers every minute while it runs, then pushes the scored report and
  the rebuilt app bundle (app/data/bundle.json).
- The gateway pulls the small files it serves (reports, trust table, bundle) at most every
  few minutes, and streams any result file on request (/api/results/files/...).
- With no bucket configured (local runs) every function is a no-op.

    python -m saathi.sync push [dir ...]        default: results runs
    python -m saathi.sync pull-all PREFIX       e.g. results/levels/
"""
from __future__ import annotations

import os
import sys
import time

from . import config

SERVED = ("report.json", "report.md", "trust_table.json", "summary.json")
BUNDLE = "app/data/bundle.json"
_last_pull = 0.0
_bucket_obj = None


def _bucket():
    global _bucket_obj
    if not config.BUCKET:
        return None
    if _bucket_obj is None:
        from google.cloud import storage
        _bucket_obj = storage.Client(project=config.PROJECT or None).bucket(config.BUCKET)
    return _bucket_obj


def push(dirs=("results", "runs")) -> int:
    b = _bucket()
    if b is None:
        return 0
    n = 0
    for d in dirs:
        if os.path.isfile(d):
            b.blob(d.replace(os.sep, "/")).upload_from_filename(d)
            n += 1
            continue
        for root, _, files in os.walk(d):
            for f in files:
                p = os.path.join(root, f)
                if os.path.getmtime(p) < 1:
                    continue   # pulled at job start and not changed here: another job may own it
                b.blob(p.replace(os.sep, "/")).upload_from_filename(p)
                n += 1
    return n


def pull_all(prefix: str) -> int:
    """Download every object under prefix into the working directory (job start)."""
    b = _bucket()
    if b is None:
        return 0
    n = 0
    for blob in b.list_blobs(prefix=prefix):
        if blob.name.endswith("/"):
            continue
        os.makedirs(os.path.dirname(blob.name) or ".", exist_ok=True)
        blob.download_to_filename(blob.name)
        os.utime(blob.name, (0, 0))   # mark as pulled: push() skips it unless this job rewrites it
        n += 1
    return n


def pull(every_s: float = 60) -> int:
    """Refresh the small served files (reports, trust table, the app bundle)."""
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


def bundle_path() -> str | None:
    """Local copy of the latest bundle the jobs pushed, or None (serve the one in the image)."""
    b = _bucket()
    if b is None:
        return None
    pull()
    local = os.path.join(config.LOCAL_DIR, "bundle.json")
    blob = b.get_blob(BUNDLE)
    if blob is None:
        return None
    if not os.path.exists(local) or os.path.getmtime(local) < blob.updated.timestamp():
        os.makedirs(config.LOCAL_DIR, exist_ok=True)
        blob.download_to_filename(local)
    return local


def open_blob(path: str):
    """(stream, size) for a stored object, or None. Used for result downloads."""
    b = _bucket()
    if b is None:
        return None
    blob = b.get_blob(path)
    if blob is None:
        return None
    return blob.open("rb"), blob.size


def list_files(prefix: str) -> list[dict]:
    b = _bucket()
    if b is None:
        return []
    return [{"path": x.name, "bytes": x.size, "updated": x.updated.isoformat()}
            for x in b.list_blobs(prefix=prefix) if not x.name.endswith("/")]


_count_cache: dict[str, tuple[float, int]] = {}


def count_lines(path: str, every_s: float = 30) -> int:
    """Answers written so far by a running job (its jsonl in the bucket), cached briefly."""
    t, n = _count_cache.get(path, (0.0, 0))
    if time.time() - t < every_s:
        return n
    b = _bucket()
    blob = b.get_blob(path) if b is not None else None
    n = blob.download_as_bytes().count(b"\n") if blob is not None else 0
    _count_cache[path] = (time.time(), n)
    return n


if __name__ == "__main__":
    cmd, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("push", [])
    if cmd == "pull-all":
        print("pulled", sum(pull_all(p) for p in args))
    else:
        print("pushed", push(tuple(args) or ("results", "runs")))
