"""Plays spoken items into Saathi's live gateway (/ws/live) like a field tablet does:
push-to-talk start, 40 ms PCM chunks at real time, push-to-talk end. Records the
transcripts, tool calls, timeline, first-audio latency and (for barge-in items) how long
Saathi kept talking after the operator interrupted."""
from __future__ import annotations

import asyncio
import json
import time
import urllib.parse

from . import noise as nz

CHUNK = 640                      # 40 ms at 16 kHz


async def run_item(gateway: str, item: dict, user: str = "voicefactory", realtime: bool = True,
                   timeout: float = 45.0) -> dict:
    import websockets
    q = {"view": "field", "lang": item["language"], "mode": "ptt", "sheet": item["sheet_id"],
         "user": user, "role": "operator"}
    url = f"{gateway.rstrip('/').replace('http', 'ws', 1)}/ws/live?{urllib.parse.urlencode(q)}"
    pcm = (nz.read_wav(item["audio"]) * 32767).astype("int16").tobytes()
    rec = {"item": {k: v for k, v in item.items() if k not in ("clean_audio",)}, "events": [], "user_text": "",
           "saathi_text": "", "tools": [], "latency_ms": None, "barge_in_stop_ms": None, "error": None}
    out_parts, final_out = [], None
    async with websockets.connect(url, max_size=None) as ws:
        async def send_audio():
            await ws.send(json.dumps({"type": "ptt_start"}))
            for i in range(0, len(pcm), CHUNK * 2):
                await ws.send(pcm[i:i + CHUNK * 2])
                if realtime:
                    await asyncio.sleep(0.04)
            await ws.send(json.dumps({"type": "ptt_end"}))

        await send_audio()
        t0, first_audio, barged, stopped = time.perf_counter(), None, None, None
        try:
            while time.perf_counter() - t0 < timeout:
                msg = await asyncio.wait_for(ws.recv(), timeout=timeout)
                now = time.perf_counter()
                if isinstance(msg, bytes):
                    if first_audio is None:
                        first_audio = now
                        if item.get("disfluency") == "barge_in":
                            asyncio.get_running_loop().call_later(
                                item.get("barge_in_after_ms", 1200) / 1000,
                                lambda: asyncio.ensure_future(ws.send(json.dumps({"type": "ptt_start"}))))
                    if barged and stopped is None:
                        rec["late_audio_bytes"] = rec.get("late_audio_bytes", 0) + len(msg)
                    continue
                m = json.loads(msg)
                rec["events"].append(m)
                t = m.get("type")
                if t == "fatal" or (t == "error" and m.get("fatal")):
                    rec["error"] = m.get("error")
                    break
                if t == "transcript" and m["speaker"] == "user":
                    rec["user_text"] = m["text"]
                elif t == "transcript" and m["speaker"] == "saathi":
                    if m.get("final"):
                        final_out = m["text"]
                    else:
                        out_parts.append(m["text"])
                elif t == "tool":
                    rec["tools"].append({"tool": m["tool"], "status": m.get("status"), "ms": m.get("ms")})
                elif t == "latency":
                    rec["latency_ms"] = m["ms"]
                elif t == "interrupted":
                    stopped = now
                    if barged is None and first_audio:
                        barged = first_audio + item.get("barge_in_after_ms", 1200) / 1000
                        rec["barge_in_stop_ms"] = round((stopped - barged) * 1000)
                    break
                elif t == "turn_complete" and (rec["saathi_text"] or out_parts or final_out):
                    # a write's read-back is a turn too; the item ends at the first spoken answer
                    break
        except asyncio.TimeoutError:
            rec["error"] = "timeout"
    joined = "".join(out_parts)
    rec["saathi_text"] = final_out if final_out and len(final_out) >= len(joined) else joined
    return rec


def run_all(gateway: str, items: list[dict], out_path: str, concurrency: int = 2, realtime: bool = True) -> int:
    """Runs items with limited concurrency (Live API sessions are rate limited); appends
    one JSON line per item so a stopped run can resume."""
    done = set()
    try:
        with open(out_path, encoding="utf-8") as f:
            done = {json.loads(l)["item"]["item_id"] for l in f if l.strip()}
    except FileNotFoundError:
        pass
    todo = [it for it in items if it["item_id"] not in done]

    async def main():
        sem = asyncio.Semaphore(concurrency)

        async def one(it):
            async with sem:
                try:
                    r = await run_item(gateway, it, user=f"voicefactory-{it['item_id']}", realtime=realtime)
                except Exception as e:                       # one bad item must not stop the run
                    r = {"item": it, "error": f"{type(e).__name__}: {e}"[:300]}
                with open(out_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        await asyncio.gather(*(one(it) for it in todo))
    asyncio.run(main())
    return len(todo)
