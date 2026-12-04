"""Drawing ingestion (Cloud Run Job `saathi-ingest`, or inline for a single upload).

PDF or image -> page PNGs in Cloud Storage -> Vision agent (Gemini Pro on tiles) -> draft
graph in the register with status 'pending_review'. An admin reviews the overlay in the
app and accepts it before Saathi uses it. SOPs are indexed into Vertex AI Search."""
from __future__ import annotations

import io
import os
import re

from PIL import Image

from . import config
from .audit_log import log
from .context import Ctx
from .drawings import put_drawing
from .store import new_id


def pages(data: bytes, filename: str, dpi: int = 200) -> list[Image.Image]:
    if filename.lower().endswith(".pdf") or data[:4] == b"%PDF":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        return [pdf[i].render(scale=dpi / 72).to_pil().convert("RGB") for i in range(len(pdf))]
    return [Image.open(io.BytesIO(data)).convert("RGB")]


def _save_png(im: Image.Image, name: str) -> str:
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    if config.STORE == "google" and config.BUCKET:
        from google.cloud import storage
        blob = storage.Client(project=config.PROJECT or None).bucket(config.BUCKET).blob(f"drawings/{name}")
        blob.upload_from_string(buf.getvalue(), content_type="image/png")
        return f"gs://{config.BUCKET}/drawings/{name}"
    folder = os.path.join(config.LOCAL_DIR, "drawings")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "wb") as f:
        f.write(buf.getvalue())
    return path


def ingest_bytes(data: bytes, filename: str, title: str = "", level: int | None = None,
                 user: str = "admin") -> dict:
    from .tools.vision import parse_sheet
    base = re.sub(r"[^A-Za-z0-9-]+", "-", os.path.splitext(filename)[0]).strip("-")[:30] or "drawing"
    out = []
    for i, im in enumerate(pages(data, filename), 1):
        sid = f"{base}-p{i}" if i > 1 else base
        local = os.path.join(config.LOCAL_DIR, "drawings", f"{sid}.png")
        os.makedirs(os.path.dirname(local), exist_ok=True)
        im.save(local)
        stored = _save_png(im, f"{sid}.png")
        rec = parse_sheet(local, sid, title=title or sid, level=level)
        rec.update(image_path=stored, uploaded_by=user, filename=filename, page=i)
        put_drawing(rec)
        log("drawing_parsed", Ctx(operator=user, role="admin"), sheet_id=sid, nodes=len(rec["nodes"]),
            edges=len(rec["edges"]), status=rec["status"])
        out.append({"sheet_id": sid, "nodes": len(rec["nodes"]), "edges": len(rec["edges"]),
                    "status": rec["status"]})
    return {"job": new_id("ING"), "sheets": out}


def index_sops(sop_dir: str | None = None) -> dict:
    """Load the SOP files into the Vertex AI Search datastore (unstructured documents)."""
    from google.cloud import discoveryengine_v1 as de
    from .tools.knowledge import SOP_DIR
    sop_dir = sop_dir or SOP_DIR
    client = de.DocumentServiceClient()
    parent = (f"projects/{config.PROJECT}/locations/global/collections/default_collection/"
              f"dataStores/{config.SEARCH_DATASTORE}/branches/default_branch")
    done = []
    for name in sorted(os.listdir(sop_dir)):
        if not name.endswith(".md"):
            continue
        text = open(os.path.join(sop_dir, name), encoding="utf-8").read()
        doc = de.Document(id=name[:-3].lower(), struct_data={"title": text.splitlines()[0].lstrip("# ")},
                          content=de.Document.Content(raw_bytes=text.encode(), mime_type="text/plain"))
        try:
            client.create_document(parent=parent, document=doc, document_id=doc.id)
        except Exception as e:
            if "already exists" not in str(e).lower():
                raise
            client.update_document(document=de.Document(name=f"{parent}/documents/{doc.id}", **{
                "struct_data": doc.struct_data, "content": doc.content}))
        done.append(doc.id)
    return {"indexed": done}
