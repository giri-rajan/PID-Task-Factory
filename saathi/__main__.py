"""P&ID Saathi command line.

  python -m saathi seed-demo [--demo-envelope]   register demo drawings and users (local or Firestore)
  python -m saathi ingest FILE [--title T]       read a scanned drawing with the Vision agent (pending review)
  python -m saathi index-sops                    load saathi/sops into Vertex AI Search
  python -m saathi sweep                         approver-timeout sweep (Cloud Scheduler calls the gateway)
  python -m saathi deploy-agent [--register APP] Agent Engine deploy (+ Gemini Enterprise registration)
  python -m saathi ask "what feeds P-101?"       one text question through the coordinator
"""
from __future__ import annotations

import argparse
import json
import sys

from . import config

# Demo drawings: generated sheets with pump drains and gauges (suite "demo"), registered under
# plant-style drawing titles. D2-002 is the sheet the demo script uses (P-101, DV-602, PI-503).
DEMO_DRAWINGS = [
    ("D2-002", "PID-03 Pump area", "Unit 3 · feed pumps"),
    ("D3-002", "PID-04 Tank farm", "Unit 3 · storage"),
    ("D4-001", "PID-05 Transfer header", "Unit 4 · transfer"),
]
DEMO_USERS = [
    {"id": "demo-operator", "role": "operator", "name": "Field operator (demo)", "language": "ta", "audience": "operator"},
    {"id": "shift-engineer", "role": "engineer", "name": "Shift engineer (demo)", "language": "en", "audience": "engineer"},
    {"id": "issuer-1", "role": "issuer", "name": "Permit issuer (demo)", "language": "en"},
    {"id": "issuer-2", "role": "issuer", "name": "Backup permit issuer (demo)", "language": "hi", "backup": True},
    {"id": "plant-manager", "role": "manager", "name": "Plant manager (demo)", "language": "en", "audience": "manager"},
    {"id": "admin", "role": "admin", "name": "Drawing admin (demo)", "language": "en"},
]
FAMILIES = ["count", "tag_lookup", "line_connected", "flow_path", "next_equipment", "loop_measured", "isolation", "absent"]


def demo_envelope(path: str) -> dict:
    """Placeholder trust cells so the demo can run before the Voice Task Factory has.
    Every cell is marked simulated with source 'demo placeholder (not measured)', and the app
    shows that label. Hindi at level 4 and high/extreme noise are left outside on purpose,
    so the refusal path is demonstrable. Replace with `python -m voicefactory score`."""
    from .trust_table import merge_cells
    cells = {}
    for fam in FAMILIES:
        for level in (2, 3, 4):
            for lang in ("en", "ta", "hi"):
                for noise in ("quiet", "low", "medium", "high", "extreme"):
                    inside = noise in ("quiet", "low", "medium") and not (lang == "hi" and level == 4)
                    lo = 0.93 if inside else 0.71
                    cells[f"{fam}|{level}|{lang}|{noise}"] = {
                        "n": 40, "accuracy": round(lo + 0.05, 2), "ci": [lo, min(1.0, lo + 0.09)],
                        "simulated": True, "source": "demo placeholder (not measured)"}
    return merge_cells(path, cells, simulated=True)


def seed_demo(data_dir: str, envelope: bool) -> None:
    from .drawings import register
    from .store import get_store
    st = get_store()
    for sid, title, unit in DEMO_DRAWINGS:
        d = register(sid, data_dir, title=title, unit=unit)
        print(f"drawing  {sid:8} {title}  ({len(d['nodes'])} items)")
    for u in DEMO_USERS:
        st.put("users", u["id"], u)
        print(f"user     {u['id']:15} {u['role']}{' (backup)' if u.get('backup') else ''}")
    st.put("equipment_status", "P-101", {"state": "stopped", "since": "shift start", "source": "demo seed"})
    if envelope:
        from .tools.trust import demo_table_path
        t = demo_envelope(demo_table_path())
        print(f"trust    {len(t['cells'])} placeholder cells in {demo_table_path()}, all labelled "
              f"'demo placeholder (not measured)'; measured cells in {config.TRUST_TABLE} take precedence")
    else:
        print("trust    no envelope written: isolation will be refused as 'unmeasured' until the Voice Task "
              "Factory runs (or pass --demo-envelope for labelled placeholder cells)")
    print(f"store    {config.STORE}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m saathi", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seed-demo")
    s.add_argument("--data", default="data/demo")
    s.add_argument("--demo-envelope", action="store_true", help="write labelled placeholder trust cells")
    s = sub.add_parser("ingest")
    s.add_argument("file")
    s.add_argument("--title", default="")
    s.add_argument("--level", type=int)
    sub.add_parser("index-sops")
    sub.add_parser("sweep")
    s = sub.add_parser("deploy-agent")
    s.add_argument("--register", metavar="GEMINI_ENTERPRISE_APP_ID")
    s.add_argument("--engine", help="skip the deploy and only register this reasoning engine")
    s = sub.add_parser("ask")
    s.add_argument("question")
    s.add_argument("--sheet")
    a = ap.parse_args(argv)

    if a.cmd == "seed-demo":
        seed_demo(a.data, a.demo_envelope)
    elif a.cmd == "ingest":
        from .ingest import ingest_bytes
        with open(a.file, "rb") as f:
            print(json.dumps(ingest_bytes(f.read(), a.file, a.title, a.level), indent=1))
    elif a.cmd == "index-sops":
        print(json.dumps(__import__("saathi.ingest", fromlist=["index_sops"]).index_sops(), indent=1))
    elif a.cmd == "sweep":
        from .reminders import sweep
        print(json.dumps(sweep(), indent=1))
    elif a.cmd == "deploy-agent":
        from .deploy_agent import deploy, register
        engine = a.engine or deploy()
        print("engine", engine)
        if a.register:
            print(json.dumps(register(engine, a.register), indent=1))
    elif a.cmd == "ask":
        from fastapi.testclient import TestClient
        from .gateway import app
        r = TestClient(app).post("/api/ask", json={"text": a.question, "sheet_id": a.sheet})
        print(json.dumps(r.json(), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
