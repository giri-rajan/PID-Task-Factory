"""Cloud Run gateway (FastAPI).

  /ws/live          Gemini Live voice loop: ADK run_live with a LiveRequestQueue. Browser
                    sends 16 kHz 16-bit mono PCM in 20-40 ms binary frames and JSON control
                    messages; gets 24 kHz PCM back plus JSON events (transcripts, interrupted,
                    tool timeline with latency, highlights, read-backs, UI actions, turn timing).
  /api/...          drawings, workflows, permits (issuer decisions), exports, ingest, trust,
                    results, handovers, text questions (/api/ask), live sheet generation.
  /cmms/...         mock CMMS REST facade over work_orders (swap for the customer's CMMS).
  /chat/events      Google Chat app: permit approval card clicks.
  /                 the workspace web app (Firebase Hosting serves the same files in production).

Locally: `python -m pidfactory serve` (SAATHI_STORE=local). On Cloud Run: SAATHI_STORE=google."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import statistics
import time
import uuid

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import actions, config, drawings, events, workflow
from .audit_log import history, log
from .context import Ctx
from .store import get_store

APP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
app = FastAPI(title="P&ID Saathi gateway")


# ------------------------------------------------------------------ identity
def identity(request: Request | None = None, token: str | None = None) -> dict:
    """Signed-in user from an Identity Platform (Firebase Auth) ID token; role from the
    `users` collection. Local mode accepts X-Saathi-User / X-Saathi-Role headers for demos."""
    tok = token
    if request is not None and not tok:
        auth = request.headers.get("authorization", "")
        tok = auth[7:] if auth.lower().startswith("bearer ") else None
    if config.STORE == "google":
        if not tok:
            raise HTTPException(401, "sign in required")
        from google.auth.transport import requests as greq
        from google.oauth2 import id_token
        claims = id_token.verify_firebase_token(tok, greq.Request(), audience=config.PROJECT)
        email = claims.get("email") or claims["sub"]
        role = (get_store().get("users", email) or {}).get("role", "operator")
        return {"user": email, "role": role}
    h = request.headers if request is not None else {}
    user = h.get("x-saathi-user") or "demo-operator"
    role = h.get("x-saathi-role") or (get_store().get("users", user) or {}).get("role", "operator")
    return {"user": user, "role": role}


# ------------------------------------------------------------------ basic API
@app.get("/api/status")
def status():
    from . import gemini
    return {"live": True, "saathi": True, "store": config.STORE, "google": gemini.available(),
            "models": {"live": config.LIVE_MODEL, "pro": config.PRO_MODEL, "flash": config.FLASH_MODEL}}


@app.get("/api/generate")
def generate(request: Request):
    from pidfactory.server import make_sheet
    try:
        return make_sheet(dict(request.query_params))
    except Exception as e:
        return JSONResponse({"error": str(e)}, 400)


@app.get("/api/drawings")
def list_drawings(pending: bool = False):
    return [{k: d.get(k) for k in ("sheet_id", "title", "unit", "level", "source", "status", "image_size")}
            for d in drawings.list_drawings(include_pending=pending)]


@app.get("/api/drawings/{sheet_id}")
def get_drawing(sheet_id: str):
    d = drawings.get_drawing(sheet_id)
    if d is None:
        raise HTTPException(404)
    k = d.get("scale", 1.0)
    out = {kk: d.get(kk) for kk in ("sheet_id", "title", "unit", "level", "source", "status", "image_size",
                                     "scale", "rotation", "connectors", "width", "height")}
    out["nodes"] = [dict(n, px=round(n["x"] * k, 1), py=round(n["y"] * k, 1)) for n in d["nodes"]]
    out["edges"] = d["edges"]
    out["image"] = f"/api/drawings/{sheet_id}/image"
    return out


@app.get("/api/drawings/{sheet_id}/image")
def drawing_image(sheet_id: str):
    d = drawings.get_drawing(sheet_id)
    if d is None:
        raise HTTPException(404)
    path = d.get("image_path")
    if path and path.startswith("gs://"):
        from google.cloud import storage
        bucket, _, name = path[5:].partition("/")
        data = storage.Client().bucket(bucket).blob(name).download_as_bytes()
        from fastapi.responses import Response
        return Response(data, media_type="image/png")
    if not path or not os.path.exists(path):
        raise HTTPException(404, "image missing")
    return FileResponse(path, media_type="image/png")


@app.get("/api/export/{sheet_id}")
def export(sheet_id: str, fmt: str = "json"):
    from .tools.topology import export_components
    data = export_components(Ctx(sheet_id=sheet_id), sheet_id)
    if fmt == "csv":
        rows = ["tag,kind,line,sheet,upstream,downstream"] + [
            f"{c['tag']},{c['kind']},{c['line']},{c['sheet']},{' '.join(c['upstream'])},{' '.join(c['downstream'])}"
            for c in data["components"]]
        return PlainTextResponse("\n".join(rows), media_type="text/csv")
    return data


@app.get("/api/workflows")
def list_workflows(operator: str | None = None):
    items = get_store().list("workflows", **({"operator": operator} if operator else {}))
    return sorted(items, key=lambda w: -w["updated"])


@app.get("/api/workflows/{wid}")
def get_workflow(wid: str):
    try:
        wf = workflow.get(wid)
    except workflow.WorkflowError:
        raise HTTPException(404)
    wf["log"] = history(workflow_id=wid)
    return wf


@app.get("/api/permits")
def list_permits(status: str | None = None):
    items = get_store().list("permits", **({"status": status} if status else {}))
    return sorted(items, key=lambda p: -p["created"])


@app.get("/api/permits/{pid}/pdf")
def permit_pdf(pid: str):
    pm = get_store().get("permits", pid)
    if not pm or not os.path.exists(pm.get("pdf", "")):
        raise HTTPException(404)
    return FileResponse(pm["pdf"], media_type="application/pdf")


@app.post("/api/permits/{pid}/decide")
async def decide(pid: str, request: Request):
    who = identity(request)
    body = await request.json()
    try:
        r = actions.decide_permit(pid, body["decision"], who["user"], who["role"], body.get("comment", ""), "app")
    except actions.ActionError as e:
        raise HTTPException(403 if e.data["error"] in ("not_an_issuer", "issuer_cannot_approve_own_request") else 409,
                            e.data)
    return r


@app.get("/api/log")
def audit_log(workflow_id: str | None = None, session_id: str | None = None, operator: str | None = None):
    where = {k: v for k, v in dict(workflow_id=workflow_id, session_id=session_id, operator=operator).items() if v}
    return history(**where)[-500:]


@app.get("/api/handovers")
def handovers():
    return sorted(get_store().list("handovers"), key=lambda h: -h["t"])


@app.post("/api/handovers")
async def handover_prepare(request: Request):
    from .handover import prepare
    who = identity(request)
    body = await request.json()
    ctx = Ctx(operator=who["user"], role=who["role"], language=body.get("language", "en"))
    return await asyncio.to_thread(prepare, ctx, body.get("notes", ""))


@app.post("/api/handovers/{hid}/post")
def handover_post(hid: str, request: Request):
    from .handover import post
    who = identity(request)
    return post(Ctx(operator=who["user"], role=who["role"]), hid)


@app.get("/api/handovers/{hid}/audio/{audience}")
def handover_audio(hid: str, audience: str):
    h = get_store().get("handovers", hid)
    path = (h or {}).get("audio", {}).get(audience)
    if not path or not os.path.exists(path):
        raise HTTPException(404)
    return FileResponse(path, media_type="audio/mpeg")


# ------------------------------------------------------------------ benchmark runs (Run screen, voice "run Flash on level 5")
_runs: dict[str, dict] = {}


@app.post("/api/runs")
async def start_run(request: Request):
    identity(request)
    body = await request.json()
    rid = f"RUN-{uuid.uuid4().hex[:6]}"
    data = os.path.join("data", body.get("suite", "levels"))
    models = [m.strip() for m in str(body.get("models", "")).split(",") if m.strip()]
    if not models:
        raise HTTPException(400, "no models")
    levels = body.get("levels")
    run = {"id": rid, "status": "queued", "models": models, "data": data, "done": 0, "total": 0, "started": time.time(),
           "where": "Cloud Run Jobs" if config.BENCH_JOB else "this machine"}
    _runs[rid] = run
    if config.BENCH_JOB:
        busy = await asyncio.to_thread(_running_executions, data)
        if busy:
            raise HTTPException(409, f"a benchmark on {data} is already running ({', '.join(busy)}); "
                                     "two runs on one suite would overwrite each other's answers")
        # one Cloud Run Job execution per request (deploy/bench.sh): resumes from Cloud Storage,
        # pushes answers every minute, then scores and pushes the report and the app bundle
        from google.auth.transport.requests import AuthorizedSession
        tasks = _load_tasks(data, levels)
        run["total"] = min(len(tasks), body.get("limit") or len(tasks)) * len(models)
        args = ["--data", data, "--models", ",".join(models), "--workers", str(body.get("workers", 8))] \
            + (["--limit", str(body["limit"])] if body.get("limit") else []) \
            + (["--levels", ",".join(map(str, levels))] if levels else []) + (["--text-only"] if body.get("text_only") else [])
        url = (f"https://run.googleapis.com/v2/projects/{config.PROJECT}/locations/{config.LOCATION}/jobs/"
               f"{config.BENCH_JOB}:run")
        r = await asyncio.to_thread(lambda: AuthorizedSession(_creds()).post(
            url, json={"overrides": {"containerOverrides": [{"args": args}]}}, timeout=30))
        meta = (r.json().get("metadata") or {}) if r.ok else {}
        run.update(status="running" if r.ok else "failed", execution=meta.get("name"),
                   error=None if r.ok else r.text[:300])
        return run

    def work():
        from pidfactory.harness import run as hrun
        tasks = _load_tasks(data, levels)
        run["total"] = min(len(tasks), body.get("limit") or len(tasks)) * len(models)
        run["status"] = "running"
        for m in models:
            hrun(data, m, os.path.join("results", os.path.basename(data)), False, body.get("limit"), 4,
                 body.get("detail", "high"), levels=levels)
        run["status"] = "scoring"
        _score_suite(data)
        run["status"] = "done"

    async def bg():
        try:
            await asyncio.to_thread(work)
        except Exception as e:
            run.update(status="failed", error=str(e)[:300])
    asyncio.create_task(bg())
    return run


def _load_tasks(data, levels):
    from pidfactory.harness import load_jsonl
    tasks = load_jsonl(os.path.join(data, "tasks.jsonl"))
    return [t for t in tasks if t.get("level") in levels] if levels else tasks


def _score_suite(data):
    """Score a suite in process (report.json, report.md, charts) and refresh the app bundle."""
    from pidfactory.appdata import export
    from pidfactory.report import charts, markdown
    from pidfactory.score import score_run
    res = os.path.join("results", os.path.basename(data))
    rep = score_run(data, res, os.path.join(res, "report.json"), 0.8)
    rep["threshold"] = 0.8
    charts(rep, os.path.join(res, "charts"))
    with open(os.path.join(res, "report.md"), "w", encoding="utf-8") as f:
        f.write(markdown(rep))
    export([(d, os.path.join("results", os.path.basename(d))) for d in ("data/levels", "data/sweeps")
            if os.path.isdir(d)], threshold=0.8)


def _running_executions(data: str) -> list[str]:
    """Unfinished executions of the benchmark job on this suite (any client may have started them)."""
    from google.auth.transport.requests import AuthorizedSession
    url = (f"https://run.googleapis.com/v2/projects/{config.PROJECT}/locations/{config.LOCATION}/jobs/"
           f"{config.BENCH_JOB}/executions")
    r = AuthorizedSession(_creds()).get(url, timeout=15)
    busy = []
    for ex in (r.json().get("executions") or []) if r.ok else []:
        if ex.get("completionTime"):
            continue
        args = ((ex.get("template") or {}).get("containers") or [{}])[0].get("args") or []
        if data in args:
            busy.append(ex["name"].rsplit("/", 1)[-1])
    return busy


def _creds():
    import google.auth
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return creds


def _answers_path(run, m):
    safe = m.replace(":", "_").replace("/", "_").replace("@", "_")
    return f"results/{os.path.basename(run['data'])}/{safe}__image.jsonl"


@app.get("/api/runs/{rid}")
async def run_status(rid: str):
    run = _runs.get(rid)
    if run is None:
        raise HTTPException(404)
    if run["where"] == "this machine":
        done = 0
        for m in run["models"]:
            path = _answers_path(run, m)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    done += sum(1 for _ in f)
        run["done"] = min(done, run["total"]) if run["total"] else done
    elif run.get("execution") and run["status"] in ("running", "scoring"):
        from google.auth.transport.requests import AuthorizedSession
        from .sync import count_lines

        def poll():
            ex = AuthorizedSession(_creds()).get(f"https://run.googleapis.com/v2/{run['execution']}", timeout=15).json()
            done = sum(count_lines(_answers_path(run, m)) for m in run["models"])
            return ex, done
        ex, done = await asyncio.to_thread(poll)
        run["done"] = min(done, run["total"]) if run["total"] else done
        if ex.get("succeededCount"):
            run["status"] = "done"
        elif ex.get("failedCount") or ex.get("cancelledCount"):
            run["status"] = "failed"
        run["console"] = (f"https://console.cloud.google.com/run/jobs/executions/details/{config.LOCATION}/"
                          f"{run['execution'].rsplit('/', 1)[-1]}?project={config.PROJECT}")
    return run


@app.get("/api/results/files")
def result_files(prefix: str = "results/"):
    """Every stored result file (answers, scored runs, reports, charts) with a download link."""
    from .sync import list_files
    if not prefix.startswith(("results/", "runs/")):
        raise HTTPException(400, "prefix must start with results/ or runs/")
    files = list_files(prefix)
    if not files:   # no bucket: list the local folder
        for root, _, names in os.walk(prefix.rstrip("/") or "results"):
            for n in names:
                p = os.path.join(root, n).replace(os.sep, "/")
                files.append({"path": p, "bytes": os.path.getsize(p)})
    for f in files:
        f["url"] = f"/api/results/files/{f['path']}"
    return {"bucket": config.BUCKET or None, "files": sorted(files, key=lambda f: f["path"])}


@app.get("/api/results/files/{path:path}")
def result_file(path: str):
    if not path.startswith(("results/", "runs/")) or ".." in path.split("/"):
        raise HTTPException(400)
    from .sync import open_blob
    media = {".json": "application/json", ".md": "text/markdown; charset=utf-8", ".png": "image/png"}.get(
        os.path.splitext(path)[1], "application/x-ndjson" if path.endswith(".jsonl") else "application/octet-stream")
    got = open_blob(path)
    if got is not None:
        stream, size = got
        return StreamingResponse(stream, media_type=media, headers={
            "Content-Length": str(size), "Content-Disposition": f'inline; filename="{os.path.basename(path)}"'})
    if os.path.isfile(path):
        return FileResponse(path, media_type=media)
    raise HTTPException(404)


@app.get("/data/bundle.json")
def app_bundle():
    """The workspace screens' data: the newest bundle a benchmark job pushed, else the built-in one."""
    from .sync import bundle_path
    p = bundle_path() or os.path.join(APP_DIR, "data", "bundle.json")
    return FileResponse(p, media_type="application/json", headers={"Cache-Control": "no-store"})


@app.get("/api/chat/outbox")
def chat_outbox():
    return sorted(get_store().list("chat_outbox"), key=lambda m: -m["t"])[:50]


@app.get("/api/trust")
def trust_table():
    from .tools.trust import load_table
    return dict(load_table(), threshold=config.TRUST_THRESHOLD, min_n=config.TRUST_MIN_N)


@app.get("/api/results")
def results(family: str | None = None, level: int | None = None, model: str | None = None):
    from .results import query
    from .sync import pull
    pull()
    return query(family, level, model)


# ------------------------------------------------------------------ ingest and review
@app.post("/api/ingest")
async def ingest(request: Request, file: UploadFile = File(...), title: str = Form(""), level: int | None = Form(None)):
    who = identity(request)
    if who["role"] not in ("admin", "engineer"):
        raise HTTPException(403, "admins and engineers upload drawings")
    from .ingest import ingest_bytes
    data = await file.read()
    job = await asyncio.to_thread(ingest_bytes, data, file.filename, title, level, who["user"])
    return job


@app.post("/api/drawings/{sheet_id}/accept")
async def accept_drawing(sheet_id: str, request: Request):
    who = identity(request)
    if who["role"] not in ("admin", "engineer"):
        raise HTTPException(403)
    body = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
    d = drawings.get_drawing(sheet_id)
    if d is None:
        raise HTTPException(404)
    if body.get("nodes"):
        d["nodes"] = body["nodes"]
    if body.get("edges"):
        d["edges"] = body["edges"]
    d.update(status="accepted", reviewed_by=who["user"], reviewed_at=time.time())
    drawings.put_drawing(d)
    log("drawing_accepted", Ctx(operator=who["user"], role=who["role"]), sheet_id=sheet_id)
    return {"accepted": sheet_id}


# ------------------------------------------------------------------ mock CMMS
@app.get("/cmms/work_orders")
def wo_list():
    return get_store().list("work_orders")


@app.get("/cmms/work_orders/{wid}")
def wo_get(wid: str):
    wo = get_store().get("work_orders", wid)
    if wo is None:
        raise HTTPException(404)
    return wo


@app.patch("/cmms/work_orders/{wid}")
async def wo_patch(wid: str, request: Request):
    who = identity(request)
    body = await request.json()
    allowed = {k: v for k, v in body.items() if k in ("priority", "status")}
    if "priority" in allowed:
        if who["role"] not in ("engineer", "issuer"):
            raise HTTPException(403, "the shift engineer confirms priority")
        allowed["priority_confirmed_by"] = who["user"]
    wo = get_store().update("work_orders", wid, allowed)
    log("write_work_order_update", Ctx(operator=who["user"], role=who["role"]), work_order_id=wid, fields=allowed)
    return wo


# ------------------------------------------------------------------ Google Chat app
@app.post("/chat/events")
async def chat_events(request: Request):
    from .chat import handle_event
    if config.STORE == "google":
        # Chat signs requests with a Google-issued bearer token for the app's audience
        from google.auth.transport import requests as greq
        from google.oauth2 import id_token
        tok = request.headers.get("authorization", "")[7:]
        claims = id_token.verify_oauth2_token(tok, greq.Request(), audience=os.environ.get("SAATHI_CHAT_AUDIENCE"))
        if claims.get("email") != "chat@system.gserviceaccount.com":
            raise HTTPException(401, "not from Google Chat")
    return handle_event(await request.json())


# ------------------------------------------------------------------ Cloud Scheduler: approver timeout
@app.post("/tasks/approval-sweep")
def approval_sweep(request: Request):
    if config.STORE == "google":
        from google.auth.transport import requests as greq
        from google.oauth2 import id_token
        tok = request.headers.get("authorization", "")[7:]
        claims = id_token.verify_oauth2_token(tok, greq.Request(), audience=os.environ.get("SAATHI_GATEWAY_URL"))
        if claims.get("email") != os.environ.get("SAATHI_SCHEDULER_SA"):
            raise HTTPException(403, "scheduler only")
    from .reminders import sweep
    return sweep()


# ------------------------------------------------------------------ text questions (no voice)
_runner = None


def _text_runner():
    global _runner
    if _runner is None:
        from google.adk.runners import InMemoryRunner
        from .agents import root_agent
        _runner = InMemoryRunner(agent=root_agent, app_name="saathi")
    return _runner


@app.post("/api/ask")
async def ask(request: Request):
    """Text turn through the Coordinator (the same agent Gemini Enterprise uses)."""
    from google.genai import types
    who = identity(request)
    body = await request.json()
    runner = _text_runner()
    sid = body.get("session_id") or f"text-{uuid.uuid4().hex[:8]}"
    state = {"operator": who["user"], "role": who["role"], "session_id": sid, "sheet_id": body.get("sheet_id"),
             "language": body.get("language", "en"), "noise": "quiet"}
    sess = await runner.session_service.get_session(app_name="saathi", user_id=who["user"], session_id=sid)
    if sess is None:
        await runner.session_service.create_session(app_name="saathi", user_id=who["user"], session_id=sid, state=state)
    events.set_user_words(sid, body["text"])
    log("transcript", Ctx(operator=who["user"], session_id=sid), speaker="user", text=body["text"], channel="text")
    out, evs = [], []
    events.subscribe(sid, evs.append)
    try:
        async for ev in runner.run_async(user_id=who["user"], session_id=sid,
                                         new_message=types.Content(role="user", parts=[types.Part.from_text(text=body["text"])])):
            if ev.content and ev.content.parts and ev.author != "user":
                out += [p.text for p in ev.content.parts if getattr(p, "text", None)]
    finally:
        events.unsubscribe(sid, evs.append)
    reply = "\n".join(out[-1:]) if out else ""
    log("transcript", Ctx(operator=who["user"], session_id=sid), speaker="saathi", text=reply, channel="text")
    return {"session_id": sid, "reply": reply, "events": evs}


# ------------------------------------------------------------------ Gemini Live voice loop
class LiveSession:
    """One browser connection. Owns the ADK live run, the latency clock and the operator's
    words for the current turn (the only text confirm_action accepts)."""

    def __init__(self, ws: WebSocket, who: dict, params: dict):
        self.ws = ws
        self.who = who
        self.sid = params.get("session") or f"live-{uuid.uuid4().hex[:10]}"
        self.view = params.get("view", "field")
        self.lang = params.get("lang", "en")
        self.ptt = params.get("mode", "ptt") == "ptt"
        self.sheet = params.get("sheet")
        self.handle = params.get("resume")
        self.user_buf = ""
        self.speech_end: float | None = None
        self.first_audio_sent = False
        self.latencies: list[float] = []
        self.out_q: asyncio.Queue = asyncio.Queue()
        self.loop = asyncio.get_running_loop()

    def push(self, ev: dict):
        self.loop.call_soon_threadsafe(self.out_q.put_nowait, ("json", ev))

    async def sender(self):
        while True:
            kind, data = await self.out_q.get()
            if kind == "bytes":
                await self.ws.send_bytes(data)
            elif kind == "close":
                return
            else:
                await self.ws.send_text(json.dumps(data, default=str))

    def run_config(self):
        from google.adk.agents import RunConfig
        from google.adk.agents.run_config import StreamingMode
        from google.genai import types
        return RunConfig(
            streaming_mode=StreamingMode.BIDI,
            response_modalities=["AUDIO"],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            session_resumption=types.SessionResumptionConfig(handle=self.handle),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=self.ptt)),
        )

    async def run(self, model: str):
        from google.adk.agents import LiveRequestQueue
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService
        from .agents import build_live_agent
        agent = build_live_agent(config.LANGUAGES.get(self.lang, "English"), self.view, model)
        svc = _live_sessions()
        state = {"operator": self.who["user"], "role": self.who["role"], "session_id": self.sid,
                 "sheet_id": self.sheet, "language": self.lang, "noise": "quiet", "view": self.view}
        sess = await svc.get_session(app_name="saathi-live", user_id=self.who["user"], session_id=self.sid)
        if sess is None:
            sess = await svc.create_session(app_name="saathi-live", user_id=self.who["user"], session_id=self.sid,
                                            state=state)
        runner = Runner(agent=agent, app_name="saathi-live", session_service=svc)
        self.q = LiveRequestQueue()
        events.subscribe(self.sid, self.push)
        self.push({"type": "session", "session_id": self.sid, "model": model, "mode": "ptt" if self.ptt else "handsfree"})
        # resume an open workflow after a reconnect or on the next shift
        open_wf = workflow.active_for(Ctx(operator=self.who["user"]))
        if open_wf:
            events.set_context(self.sid, workflow_id=open_wf["id"])
            self.push({"type": "resume", "workflow": {k: open_wf[k] for k in ("id", "state", "slots")}})
        try:
            async for ev in runner.run_live(user_id=self.who["user"], session_id=self.sid,
                                            live_request_queue=self.q, run_config=self.run_config()):
                await self.on_event(ev)
        finally:
            events.unsubscribe(self.sid, self.push)

    async def on_event(self, ev):
        if ev.live_session_resumption_update and getattr(ev.live_session_resumption_update, "new_handle", None):
            self.handle = ev.live_session_resumption_update.new_handle
            self.push({"type": "resumption", "handle": self.handle})
        if ev.go_away:
            self.push({"type": "goaway", "time_left": str(getattr(ev.go_away, "time_left", ""))})
        if ev.input_transcription and ev.input_transcription.text:
            self.user_buf += ev.input_transcription.text
            events.set_user_words(self.sid, self.user_buf.strip())
            self.push({"type": "transcript", "speaker": "user", "text": self.user_buf.strip(),
                       "final": bool(ev.input_transcription.finished),
                       "language": ev.input_transcription.language_code})
            if ev.input_transcription.finished:
                log("transcript", Ctx(operator=self.who["user"], session_id=self.sid), speaker="user",
                    text=self.user_buf.strip(), language=ev.input_transcription.language_code)
                if not self.ptt:
                    self.mark_speech_end()
        if ev.output_transcription and ev.output_transcription.text:
            self.push({"type": "transcript", "speaker": "saathi", "text": ev.output_transcription.text,
                       "final": bool(ev.output_transcription.finished)})
            if ev.output_transcription.finished:
                log("transcript", Ctx(operator=self.who["user"], session_id=self.sid), speaker="saathi",
                    text=ev.output_transcription.text)
        if ev.content and ev.content.parts:
            for p in ev.content.parts:
                if p.inline_data and (p.inline_data.mime_type or "").startswith("audio/"):
                    if self.speech_end and not self.first_audio_sent:
                        ms = round((time.perf_counter() - self.speech_end) * 1000)
                        self.latencies.append(ms)
                        self.first_audio_sent = True
                        self.push({"type": "latency", "ms": ms, "median": round(statistics.median(self.latencies))})
                        log("latency", Ctx(operator=self.who["user"], session_id=self.sid), ms=ms)
                    self.out_q.put_nowait(("bytes", p.inline_data.data))
        if ev.interrupted:
            self.push({"type": "interrupted"})
        if ev.turn_complete:
            self.user_buf = ""
            self.push({"type": "turn_complete"})

    def mark_speech_end(self):
        self.speech_end = time.perf_counter()
        self.first_audio_sent = False

    async def receiver(self):
        from google.genai import types
        while True:
            msg = await self.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                self.q.close()
                return
            if msg.get("bytes"):
                self.q.send_realtime(types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
                continue
            data = json.loads(msg.get("text") or "{}")
            t = data.get("type")
            if t == "ptt_start":
                self.user_buf = ""
                events.set_user_words(self.sid, "")
                self.q.send_activity_start()
            elif t == "ptt_end":
                self.q.send_activity_end()
                self.mark_speech_end()
            elif t == "speech_end":           # client VAD in hands-free mode
                self.mark_speech_end()
            elif t == "text":                 # typed fallback when it is too loud to talk
                self.user_buf = data["text"]
                events.set_user_words(self.sid, data["text"])
                self.mark_speech_end()
                self.q.send_content(types.Content(role="user", parts=[types.Part.from_text(text=data["text"])]))
            elif t == "context":              # sheet, view or noise changed on the client
                events.set_context(self.sid, **{k: data[k] for k in ("sheet_id", "view", "noise", "language")
                                                 if k in data})
                if data.get("noise") in ("high", "extreme"):
                    self.q.send_content(types.Content(role="user", parts=[types.Part.from_text(
                        text=f"[system note, not the operator: background noise is {data['noise']}. If you miss "
                             "words, ask them to move somewhere quieter, use push-to-talk or type.]")]))
            elif t == "image":                # camera frame: "what is this symbol?"
                self.q.send_realtime(types.Blob(data=base64.b64decode(data["data"]), mime_type="image/jpeg"))


_svc = None


def _live_sessions():
    global _svc
    if _svc is None:
        from google.adk.sessions import InMemorySessionService
        _svc = InMemorySessionService()
    return _svc


@app.websocket("/ws/live")
async def live(ws: WebSocket):
    await ws.accept()
    params = dict(ws.query_params)
    try:
        who = identity(None, params.get("token")) if config.STORE == "google" else \
            {"user": params.get("user", "demo-operator"), "role": params.get("role", "operator")}
    except Exception:
        await ws.close(code=4401)
        return
    from .gemini import available
    if not available():
        await ws.send_json({"type": "error", "fatal": True,
                            "error": "Gemini is not configured on this gateway: set GOOGLE_CLOUD_PROJECT and run "
                                     "`gcloud auth application-default login`. Drawings, permits and the log still work."})
        await ws.close(code=4503)
        return
    s = LiveSession(ws, who, params)
    send = asyncio.create_task(s.sender())
    recv = asyncio.create_task(s.receiver())
    model = config.LIVE_MODEL
    try:
        for attempt in (config.LIVE_MODEL, config.LIVE_FALLBACK_MODEL):
            model = attempt
            run = asyncio.create_task(s.run(model))
            done, _ = await asyncio.wait({run, recv}, return_when=asyncio.FIRST_COMPLETED)
            if recv in done:
                run.cancel()
                break
            err = run.exception()
            if err is None:
                break
            log("live_model_failed", Ctx(operator=who["user"], session_id=s.sid), model=model, error=str(err)[:300])
            s.push({"type": "error", "model": model, "error": str(err)[:200]})
    except WebSocketDisconnect:
        pass
    finally:
        recv.cancel()
        s.out_q.put_nowait(("close", None))
        await asyncio.gather(send, return_exceptions=True)


# ------------------------------------------------------------------ static app (last)
if os.path.isdir(APP_DIR):
    app.mount("/", StaticFiles(directory=APP_DIR, html=True), name="app")
