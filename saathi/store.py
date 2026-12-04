"""Document store: Firestore in production, JSON files for tests and the offline demo.

Collections: drawings, workflows, permits, work_orders, rounds, handovers, sessions,
undo, log. Documents are plain dicts."""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

from . import config


class LocalStore:
    def __init__(self, root: str | None = None):
        self.root = root or config.LOCAL_DIR
        self.lock = threading.Lock()

    def _path(self, coll: str) -> str:
        return os.path.join(self.root, f"{coll}.json")

    def _load(self, coll: str) -> dict:
        p = self._path(coll)
        if not os.path.exists(p):
            return {}
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def _save(self, coll: str, docs: dict):
        os.makedirs(self.root, exist_ok=True)
        tmp = self._path(coll) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(docs, f, indent=1, default=str)
        os.replace(tmp, self._path(coll))

    def get(self, coll: str, doc_id: str) -> dict | None:
        with self.lock:
            d = self._load(coll).get(doc_id)
        return dict(d) if d else None

    def put(self, coll: str, doc_id: str, doc: dict) -> dict:
        with self.lock:
            docs = self._load(coll)
            docs[doc_id] = doc
            self._save(coll, docs)
        return doc

    def update(self, coll: str, doc_id: str, fields: dict) -> dict:
        with self.lock:
            docs = self._load(coll)
            d = docs.get(doc_id, {})
            d.update(fields)
            docs[doc_id] = d
            self._save(coll, docs)
        return dict(d)

    def delete(self, coll: str, doc_id: str):
        with self.lock:
            docs = self._load(coll)
            docs.pop(doc_id, None)
            self._save(coll, docs)

    def list(self, coll: str, **where) -> list[dict]:
        with self.lock:
            docs = list(self._load(coll).values())
        return [d for d in docs if all(d.get(k) == v for k, v in where.items())]


class FirestoreStore:
    def __init__(self, client=None):
        from google.cloud import firestore
        self.db = client or firestore.Client(project=config.PROJECT or None)

    def get(self, coll, doc_id):
        s = self.db.collection(coll).document(doc_id).get()
        return s.to_dict() if s.exists else None

    def put(self, coll, doc_id, doc):
        self.db.collection(coll).document(doc_id).set(doc)
        return doc

    def update(self, coll, doc_id, fields):
        ref = self.db.collection(coll).document(doc_id)
        ref.set(fields, merge=True)
        return ref.get().to_dict()

    def delete(self, coll, doc_id):
        self.db.collection(coll).document(doc_id).delete()

    def list(self, coll, **where):
        from google.cloud.firestore_v1.base_query import FieldFilter
        q = self.db.collection(coll)
        for k, v in where.items():
            q = q.where(filter=FieldFilter(k, "==", v))
        return [d.to_dict() for d in q.stream()]


_store = None


def get_store():
    global _store
    if _store is None:
        _store = FirestoreStore() if config.STORE == "google" else LocalStore()
    return _store


def set_store(store):
    """Tests and the offline demo swap the backend."""
    global _store
    _store = store


def new_id(prefix: str) -> str:
    return f"{prefix}-{time.strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"


def now() -> float:
    return round(time.time(), 3)
