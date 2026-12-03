"""Local server: serves the web app and a live generation API for the Generator Studio.

  python -m pidfactory serve     then open http://localhost:8765
"""
from __future__ import annotations

import base64
import io
import json
import os
import random
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from .appdata import APP_DIR
from .dials import Dials, LEVELS
from .factory import check_sheet
from .plant import generate
from .render import render
from .tasks import generate_tasks, ABSENT

NUM = {"rows": int, "transfer_lines": int, "tag_font_px": int, "resolution": float, "noise": float,
       "rotation_deg": float, "max_equipment_per_row": int, "control_station_prob": float, "gauge_prob": float}


def make_sheet(q: dict) -> dict:
    level = int(q.get("level", 2))
    d = LEVELS.get(level, LEVELS[2])
    kw = {}
    for k, cast in NUM.items():
        if k in q:
            kw[k] = cast(q[k])
    if q.get("crossing_style") in ("hop", "plain"):
        kw["crossing_style"] = q["crossing_style"]
    d = d.with_(**kw)
    d = d.with_(rows=max(1, min(8, d.rows)), transfer_lines=max(0, min(10, d.transfer_lines)),
                tag_font_px=max(6, min(24, d.tag_font_px)), resolution=max(0.25, min(1.5, d.resolution)),
                noise=max(0.0, min(1.0, d.noise)), rotation_deg=max(0.0, min(5.0, d.rotation_deg)))
    seed = int(q.get("seed", random.randint(1, 10**6)))
    plant = generate(seed, d)
    img, meta = render(plant)
    issue = check_sheet(plant, meta)
    tasks = generate_tasks(plant, random.Random(seed))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return {
        "seed": seed, "dials": d.to_dict(), "issue": issue,
        "image": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
        "size": img.size, "sheet": [plant.width, plant.height], "scale": meta["scale"],
        "rotation": meta.get("rotation", 0.0),
        "nodes": [[n.tag, n.kind, round(n.x, 1), round(n.y, 1)] for n in plant.nodes.values() if n.tag],
        "crossings": [(round(x, 1), round(y, 1)) for x, y, *_ in plant.crossings],
        "tasks": [{k: t[k] for k in ("family", "question", "answer", "answer_type", "risk", "evidence")} for t in tasks],
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=APP_DIR, **kw)

    def log_message(self, fmt, *args):
        pass

    def end_headers(self):
        # results and code change while the app is open: always revalidate
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/api/status":
            return self._json({"live": True})
        if u.path == "/api/generate":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                return self._json(make_sheet(q))
            except Exception as e:  # report bad input clearly instead of a blank screen
                return self._json({"error": str(e)}, 400)
        return super().do_GET()


def serve(port=8765, host="127.0.0.1"):
    os.makedirs(os.path.join(APP_DIR, "data"), exist_ok=True)
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"P&ID Task Factory app on http://{host}:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
