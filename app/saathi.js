/* P&ID Saathi in the browser: the Gemini Live voice client, the voice bar on every workspace
   screen, and the Saathi screens (#/field, #/permits, #/ingest, #/handover).
   Talks only to the Saathi gateway (Cloud Run): /ws/live for voice, /api for everything else.
   No build step, no dependencies. Follows DESIGN.md. */
(() => {
  "use strict";
  const { h, s, S, header, makeStage, ROUTES, route } = window.PID;
  const CFG = Object.assign({ gateway: "", firebase: null }, window.SAATHI || {});
  const LANGS = [["en", "EN"], ["ta", "TA"], ["hi", "HI"]];
  const store = {
    get: (k, d) => { try { return localStorage.getItem(`saathi.${k}`) ?? d; } catch (_) { return d; } },
    set: (k, v) => { try { localStorage.setItem(`saathi.${k}`, v); } catch (_) { /* blocked */ } },
  };

  // ================================================================ identity
  // Production: Identity Platform (Firebase Auth, Google sign-in). Local demo: a name and role
  // picked on the permit desk, sent as headers the local gateway accepts.
  const Auth = {
    user: null, token: null,
    async init() {
      if (!CFG.firebase) return;
      await loadScript("https://www.gstatic.com/firebasejs/10.12.2/firebase-app-compat.js");
      await loadScript("https://www.gstatic.com/firebasejs/10.12.2/firebase-auth-compat.js");
      firebase.initializeApp(CFG.firebase);
      firebase.auth().onAuthStateChanged(async (u) => { Auth.user = u; Auth.token = u ? await u.getIdToken() : null; });
    },
    async signIn() { if (CFG.firebase) await firebase.auth().signInWithPopup(new firebase.auth.GoogleAuthProvider()); },
    async fresh() { if (Auth.user) Auth.token = await Auth.user.getIdToken(); return Auth.token; },
    headers() {
      if (Auth.token) return { authorization: `Bearer ${Auth.token}` };
      return { "x-saathi-user": store.get("user", "demo-operator"), "x-saathi-role": store.get("role", "operator") };
    },
  };
  window.SaathiAuth = Auth;
  function loadScript(src) { return new Promise((ok, no) => { const e = document.createElement("script"); e.src = src; e.onload = ok; e.onerror = no; document.head.append(e); }); }
  const api = async (path, opts = {}) => {
    await Auth.fresh();
    const r = await fetch(`${CFG.gateway}${path}`, { ...opts, headers: { ...(opts.body && !(opts.body instanceof FormData) ? { "content-type": "application/json" } : {}), ...Auth.headers(), ...(opts.headers || {}) } });
    const ct = r.headers.get("content-type") || "";
    const d = ct.includes("json") ? await r.json() : await r.text();
    if (!r.ok) throw new Error((d && d.detail && (d.detail.error || d.detail)) || r.statusText);
    return d;
  };

  // ================================================================ voice client
  const WORKLET = `class Cap extends AudioWorkletProcessor { process(i) { const c = i[0] && i[0][0]; if (c) this.port.postMessage(c.slice(0)); return true; } } registerProcessor("cap", Cap);`;
  const NOISE = [[-52, "quiet"], [-42, "low"], [-34, "medium"], [-26, "high"], [0, "extreme"]];

  class Voice extends EventTarget {
    constructor() {
      super();
      this.ws = null; this.session = store.get("session", null); this.handle = null;
      this.lang = store.get("lang", "en"); this.mode = store.get("mode", "ptt");
      this.view = "field"; this.sheet = null; this.talking = false; this.closing = false;
      this.playCtx = null; this.nextT = 0; this.sources = new Set(); this.buf = []; this.noise = "quiet"; this.noiseAt = 0;
    }
    emit(type, detail) { this.dispatchEvent(new CustomEvent(type, { detail })); this.dispatchEvent(new CustomEvent("any", { detail: { type, ...detail } })); }
    get connected() { return this.ws && this.ws.readyState === 1; }

    async connect(view, sheet) {
      this.view = view; this.sheet = sheet || this.sheet;
      if (this.connected && this.wsView === (view === "field" ? "field" : "workspace")) { this.context({ view, sheet_id: this.sheet }); return; }
      this.disconnect();
      await Auth.fresh();
      const p = new URLSearchParams({ view, lang: this.lang, mode: this.mode });
      if (this.sheet) p.set("sheet", this.sheet);
      if (this.session) p.set("session", this.session);
      if (this.handle) p.set("resume", this.handle);
      if (Auth.token) p.set("token", Auth.token); else { p.set("user", store.get("user", "demo-operator")); p.set("role", store.get("role", "operator")); }
      const base = CFG.gateway ? CFG.gateway.replace(/^http/, "ws") : `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}`;
      const ws = new WebSocket(`${base}/ws/live?${p}`);
      ws.binaryType = "arraybuffer";
      this.ws = ws; this.wsView = view === "field" ? "field" : "workspace"; this.closing = false;
      ws.onopen = () => { this.retry = 0; this.emit("status", { state: "connected" }); };
      ws.onclose = (e) => {
        // 4401 sign-in needed, 4503 Gemini not configured: retrying will not help
        if (e.code === 4401 || e.code === 4503) { this.closing = true; this.emit("status", { state: "unavailable", code: e.code }); return; }
        this.emit("status", { state: "closed" });
        if (!this.closing) {
          this.retry = (this.retry || 0) + 1;
          setTimeout(() => this.connect(this.view, this.sheet).catch(() => {}), Math.min(30000, 1500 * 2 ** (this.retry - 1)));   // resume
        }
      };
      ws.onmessage = (e) => {
        if (typeof e.data !== "string") { this.play(e.data); return; }
        const m = JSON.parse(e.data);
        if (m.type === "session") { this.session = m.session_id; store.set("session", m.session_id); }
        if (m.type === "resumption") this.handle = m.handle;
        if (m.type === "interrupted") this.stopPlayback();
        if (m.type === "goaway") { this.closing = true; ws.close(); this.closing = false; setTimeout(() => this.connect(this.view, this.sheet), 200); }
        this.emit(m.type, m);
      };
    }
    // workspace screens connect on first use, so an idle tab holds no Live session
    async ready() {
      if (this.connected) return;
      await this.connect(this.view, this.sheet);
      await new Promise((ok, no) => { const t = setTimeout(() => no(new Error("voice connection timed out")), 8000); this.ws.addEventListener("open", () => { clearTimeout(t); ok(); }, { once: true }); });
    }
    disconnect() { if (this.ws) { this.closing = true; try { this.ws.close(); } catch (_) { /* gone */ } this.ws = null; } }
    send(obj) { if (this.connected) this.ws.send(JSON.stringify(obj)); }
    context(c) { this.send({ type: "context", ...c }); }
    async text(t) { await this.ready(); this.send({ type: "text", text: t }); this.emit("transcript", { speaker: "user", text: t, final: true, typed: true }); }
    setLang(l) { this.lang = l; store.set("lang", l); this.context({ language: l }); }
    setMode(m) { this.mode = m; store.set("mode", m); this.handle = null; this.disconnect(); this.connect(this.view, this.sheet); if (m === "handsfree") this.startMic(); }

    async startMic() {
      if (this.mic) return;
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      const ctx = new AudioContext();
      await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" })));
      const src = ctx.createMediaStreamSource(stream);
      const node = new AudioWorkletNode(ctx, "cap");
      src.connect(node);
      const ratio = ctx.sampleRate / 16000;
      let carry = new Float32Array(0), pos = 0;
      node.port.onmessage = (e) => {
        const x = e.data;
        // background level between utterances -> noise category for the trust gate
        let sum = 0; for (let i = 0; i < x.length; i++) sum += x[i] * x[i];
        const db = 10 * Math.log10(sum / x.length + 1e-12);
        if (!this.talking) this.meter(db);
        this.emit("level", { db });
        const live = this.mode === "handsfree" || this.talking || performance.now() < (this.tailUntil || 0);
        if (!live || !this.connected) return;
        const all = new Float32Array(carry.length + x.length); all.set(carry); all.set(x, carry.length);
        const out = [];
        while (pos + 1 < all.length) { const i = Math.floor(pos), f = pos - i; out.push(all[i] * (1 - f) + all[i + 1] * f); pos += ratio; }
        const used = Math.floor(pos); carry = all.slice(used); pos -= used;
        for (const v of out) this.buf.push(v);
        while (this.buf.length >= 640) {   // 40 ms at 16 kHz
          const chunk = this.buf.splice(0, 640), pcm = new Int16Array(640);
          for (let i = 0; i < 640; i++) pcm[i] = Math.max(-1, Math.min(1, chunk[i])) * 0x7fff;
          this.ws.send(pcm.buffer);
        }
      };
      this.mic = { stream, ctx, node };
    }
    meter(db) {
      const cat = NOISE.find(([lim]) => db < lim)?.[1] || "extreme";
      const now = performance.now();
      if (cat !== this.noise && now - this.noiseAt > 3000) { this.noise = cat; this.noiseAt = now; this.context({ noise: cat }); this.emit("noise", { noise: cat }); }
    }
    async pttDown() {
      if (this.talking) return;
      await this.ready();
      await this.startMic();
      if (this.mic.ctx.state === "suspended") await this.mic.ctx.resume();
      this.stopPlayback();                 // barge-in: Saathi stops the moment you talk
      this.talking = true; this.buf = [];
      this.send({ type: "ptt_start" });
      this.emit("talking", { on: true });
    }
    pttUp() {
      if (!this.talking) return;
      this.talking = false; this.tailUntil = performance.now() + 200;
      setTimeout(() => this.send({ type: "ptt_end" }), 220);
      this.emit("talking", { on: false });
    }
    play(ab) {
      if (!this.playCtx) this.playCtx = new AudioContext({ sampleRate: 24000 });
      const pcm = new Int16Array(ab), f = new Float32Array(pcm.length);
      for (let i = 0; i < pcm.length; i++) f[i] = pcm[i] / 0x8000;
      const b = this.playCtx.createBuffer(1, f.length, 24000); b.copyToChannel(f, 0);
      const src = this.playCtx.createBufferSource(); src.buffer = b; src.connect(this.playCtx.destination);
      this.nextT = Math.max(this.nextT, this.playCtx.currentTime + 0.02);
      src.start(this.nextT); this.nextT += b.duration;
      this.sources.add(src); src.onended = () => this.sources.delete(src);
      this.emit("speaking", { on: true });
    }
    stopPlayback() {
      for (const x of this.sources) { try { x.stop(); } catch (_) { /* done */ } }
      this.sources.clear(); if (this.playCtx) this.nextT = this.playCtx.currentTime;
      this.emit("speaking", { on: false });
    }
  }
  const voice = new Voice();
  window.SaathiVoice = voice;

  // headset button and space bar map to the same push-to-talk action
  try {
    navigator.mediaSession.setActionHandler("play", () => (voice.talking ? voice.pttUp() : voice.pttDown()));
    navigator.mediaSession.setActionHandler("pause", () => (voice.talking ? voice.pttUp() : voice.pttDown()));
  } catch (_) { /* no media session */ }
  const typing = (e) => /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
  document.addEventListener("keydown", (e) => { if (e.code === "Space" && !e.repeat && !typing(e)) { e.preventDefault(); voice.pttDown(); } });
  document.addEventListener("keyup", (e) => { if (e.code === "Space" && !typing(e)) { e.preventDefault(); voice.pttUp(); } });

  // ================================================================ shared bits
  const ICON_MIC = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>';
  function micButton(big) {
    const label = h("span", { class: "mic-label" }, voice.mode === "ptt" ? "Hold to talk" : "Listening (hands-free)");
    const b = h("button", { class: `mic${big ? " big" : ""}`, type: "button", "aria-label": "Hold to talk to Saathi", html: ICON_MIC });
    const down = (e) => { e.preventDefault(); b.setPointerCapture?.(e.pointerId); voice.pttDown(); };
    const up = () => voice.pttUp();
    b.addEventListener("pointerdown", down); b.addEventListener("pointerup", up); b.addEventListener("pointercancel", up);
    b.addEventListener("contextmenu", (e) => e.preventDefault());
    const on = (e) => { b.classList.toggle("live", e.detail.on); label.textContent = e.detail.on ? "Listening…" : voice.mode === "ptt" ? "Hold to talk" : "Listening (hands-free)"; };
    voice.addEventListener("talking", on);
    S.viewCleanup.push(() => voice.removeEventListener("talking", on));
    return h("div", { class: "mic-wrap" }, b, label);
  }
  function langToggle() {
    const g = h("div", { class: "seg-ctl", role: "group", "aria-label": "Answer language" });
    const draw = () => g.replaceChildren(...LANGS.map(([c, l]) => h("button", { type: "button", "aria-pressed": String(voice.lang === c), onclick: () => { voice.setLang(c); draw(); } }, l)));
    draw();
    return g;
  }
  function modeToggle() {
    return h("label", { class: "toggle", "data-tip": "Hands-free listens all the time (voice activity detection). Push-to-talk is the default in plant noise." },
      h("input", { type: "checkbox", checked: voice.mode === "handsfree", onchange: (e) => { voice.setMode(e.target.checked ? "handsfree" : "ptt"); route(); } }), "Hands-free");
  }
  function latencyReadout() {
    const el = h("span", { class: "latency", "aria-live": "off" }, "–");
    const on = (e) => { el.textContent = `${e.detail.ms} ms to first audio · median ${e.detail.median} ms`; };
    voice.addEventListener("latency", on);
    S.viewCleanup.push(() => voice.removeEventListener("latency", on));
    return el;
  }
  const ago = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  // ================================================================ voice bar (workspace screens)
  const bar = h("div", { class: "vbar", role: "region", "aria-label": "Voice commands" });
  document.body.append(bar);
  function drawBar(view) {
    S.viewCleanup.push(() => {});
    const said = h("div", { class: "vbar-text", "aria-live": "polite" }, h("span", { class: "quiet" }, "Ask about this screen: “which question types are safe at level 3?”, “open sheet L3-004”, “zoom to HV-401”."));
    const typed = h("form", { class: "vbar-type", onsubmit: (e) => { e.preventDefault(); const i = e.target.elements.q; if (i.value.trim()) { voice.text(i.value.trim()); i.value = ""; } } },
      h("input", { name: "q", type: "text", placeholder: "or type", "aria-label": "Type a command" }));
    const lat = latencyReadout();
    bar.replaceChildren(micButton(false), said, typed, langToggle(), lat);
    const on = (e) => {
      const m = e.detail;
      if (m.type === "transcript") said.replaceChildren(h("span", { class: "who" }, m.speaker === "user" ? "You" : "Saathi"), " ", h("span", { class: m.final ? "" : "quiet" }, m.text));
      if (m.type === "readback") said.replaceChildren(h("span", { class: "who warn" }, "Read-back"), " ", m.text, " ", h("button", { class: "btn small", type: "button", onclick: () => voice.text("confirm") }, "Confirm"), h("button", { class: "btn small", type: "button", onclick: () => voice.text("cancel") }, "Cancel"));
      if (m.type === "error") said.replaceChildren(h("span", { class: "who bad" }, "Voice"), ` ${m.error}`);
    };
    voice.addEventListener("any", on);
    S.viewCleanup.push(() => voice.removeEventListener("any", on));
  }

  // UI actions from voice (only what a click could do)
  voice.addEventListener("ui", (e) => {
    const { action, target, value } = e.detail;
    const st = S.stage;
    if (action === "open_view") location.hash = `#/${target === "board" ? "" : target}`;
    else if (action === "open_sheet") {
      const hit = window.PID.suites().map(([n, su]) => [n, su.sheets.find((x) => x.id.toLowerCase() === String(target).toLowerCase())]).find(([, x]) => x);
      if (hit) location.hash = `#/sheet/${encodeURIComponent(hit[0])}/${encodeURIComponent(hit[1].id)}`;
      else location.hash = `#/field?sheet=${encodeURIComponent(target)}`;
    } else if ((action === "zoom_to" || action === "highlight_tag") && st) {
      const p = st.pos(target);
      if (p) { st.highlight([target]); if (action === "zoom_to") st.zoomTo(p[2], p[3]); }
    } else if (action === "show_answer_key" && st) st.showTags(value !== "off");
    else if (action === "set_dial" && S.studio) S.studio.set(target, value);
    else if (action === "generate_sheet" && S.studio) S.studio.gen();
    else if (action === "start_run") {
      if (!S.runForm) location.hash = "#/run";
      setTimeout(() => { if (!S.runForm) return; if (target) S.runForm.set("models", target); if (value) S.runForm.set("levels", value.split(",").map(Number)); S.runForm.start(); }, 300);
    } else if (action === "play_twins") location.hash = "#/twins";
    else if (action === "read_task") document.querySelectorAll(".q")[Number(value || target) - 1]?.click();
  });
  window.addEventListener("pid:run-progress", (e) => {
    const p = e.detail;
    if (p.status === "done" || p.status === "failed" || p.done % 25 === 0)
      voice.send({ type: "text", text: `[system note, not the user: benchmark run ${p.id} is ${p.status}, ${p.done} of ${p.total} answered. Tell the user briefly.]` });
  });

  // ================================================================ field view (operator tablet)
  async function viewField(_, q) {
    const wrap = h("div", { class: "field-view" });
    let drawings = [];
    try { drawings = await api("/api/drawings"); } catch (_) { /* offline */ }
    const sheet = q.sheet || store.get("sheet", drawings[0] && drawings[0].sheet_id);
    if (!drawings.length) {
      wrap.append(header("Saathi", null), h("div", { class: "empty" }, h("h2", null, "No drawings in the register"),
        h("p", null, "Add the demo drawings, then reload:"), h("pre", { class: "code", style: { display: "inline-block", textAlign: "left" } }, "python -m saathi seed-demo")));
      return wrap;
    }
    store.set("sheet", sheet);
    const doc = await api(`/api/drawings/${encodeURIComponent(sheet)}`);
    const [iw, ih] = doc.image_size;
    const sw = doc.width || iw / (doc.scale || 1), sh = doc.height || ih / (doc.scale || 1);
    const x = { id: doc.sheet_id, size: [iw, ih], sheet: [sw, sh], image: `${CFG.gateway}${doc.image}`, rotation: doc.rotation || 0,
      nodes: doc.nodes.filter((n) => n.tag).map((n) => [n.tag, n.kind, n.x, n.y]), crossings: [] };
    const byId = Object.fromEntries(doc.nodes.map((n) => [n.id, n]));
    const stage = makeStage(x);
    const cite = h("div", { class: "cite", "aria-live": "polite" }, h("span", { class: "quiet" }, "Highlights and citations appear here."));
    const legend = h("div", { class: "legend small" },
      [["target", "Target"], ["close", "Close and lock"], ["drain", "Open to drain"], ["verify", "Prove zero"], ["done", "Done"]].map(([c, l]) => h("span", null, h("i", { class: `hl-key ${c}` }), l)));
    const drawHL = (hl) => {
      if (!hl || hl.sheet_id !== doc.sheet_id) return;
      stage.layer.replaceChildren();
      for (const [u, v] of hl.edges || []) {
        const a = byId[u], b = byId[v];
        if (a && b) stage.layer.append(s("line", { class: `hl-edge ${hl.role}`, x1: a.x, y1: a.y, x2: b.x, y2: b.y }));
      }
      for (const n of hl.nodes) {
        if (!n.tag && n.role !== "target") continue;
        stage.layer.append(s("circle", { class: `hl ${n.role}${doneTags.has(n.tag) ? " done" : ""}`, cx: n.sx, cy: n.sy, r: n.role === "target" ? 34 : 24 }, s("title", null, `${n.tag || n.kind}: ${n.role}`)));
      }
    };
    let lastHL = null;
    const doneTags = new Set();

    // trust badge: last trust-gate decision, with its evidence and a label when it is not real data
    const trustBadge = h("span", { class: "trust unmeasured", "data-tip": "No trust check yet in this session." }, "Trust: not checked");
    const showTrust = (m) => {
      const ci = m.ci ? ` · 95% CI ${Math.round(m.ci[0] * 100)}–${Math.round(m.ci[1] * 100)}%, n=${m.n}` : "";
      const label = m.status === "inside" ? "Inside envelope" : m.allowed ? "Please verify" : m.status === "unmeasured" ? "Unmeasured: escalated" : "Outside: escalated";
      trustBadge.className = `trust ${m.status === "inside" ? "inside" : m.status === "unmeasured" ? "unmeasured" : "outside"}`;
      trustBadge.replaceChildren(label, m.simulated ? h("span", { class: "sim-tag" }, m.source || "simulated") : null);
      trustBadge.dataset.tip = `${m.key}${ci}${m.reasons && m.reasons.length ? ` · ${m.reasons.join("; ")}` : ""}`;
    };

    // right column
    const title = h("div", { class: "field-head" },
      h("div", null, h("h1", null, "Saathi"), h("p", { class: "quiet small" }, `${doc.title || doc.sheet_id}${doc.unit ? ` · ${doc.unit}` : ""} · advisory only: the permit issuer decides`)),
      h("div", { class: "field-ctl" },
        h("select", { "aria-label": "Drawing", onchange: (e) => { store.set("sheet", e.target.value); voice.context({ sheet_id: e.target.value }); location.hash = `#/field?sheet=${encodeURIComponent(e.target.value)}`; } },
          drawings.map((d) => h("option", { value: d.sheet_id, selected: d.sheet_id === sheet }, d.title || d.sheet_id))),
        trustBadge, langToggle(), modeToggle()));
    const stepCard = h("div", { class: "step-card", hidden: true });
    const readCard = h("div", { class: "readback", hidden: true });
    const clarify = h("div", { class: "clarify", hidden: true });
    const banner = h("div", { class: "field-banner", hidden: true });
    const convo = h("ol", { class: "convo", "aria-live": "polite", "aria-label": "Conversation" });
    const timeline = h("ol", { class: "timeline", "aria-label": "Action timeline" });
    const typed = h("form", { class: "type-row", onsubmit: (e) => { e.preventDefault(); const i = e.target.elements.q; if (i.value.trim()) { voice.text(i.value.trim()); i.value = ""; } } },
      h("input", { name: "q", type: "text", placeholder: "Too loud? Type instead", "aria-label": "Type to Saathi" }), h("button", { class: "btn", type: "submit" }, "Send"));
    const noiseChip = h("span", { class: "chip small" }, "Noise: quiet");

    wrap.append(title, banner, h("div", { class: "field-grid" },
      h("section", { class: "panel field-draw" }, stage.el, h("div", { class: "stage-tools" }, ...stage.tools.childNodes), legend, cite),
      h("section", { class: "field-side" }, stepCard, readCard, clarify,
        h("div", { class: "panel convo-panel" }, h("h2", null, "Conversation"), convo),
        h("div", { class: "panel" }, h("h2", null, "Action timeline"), timeline),
        h("div", { class: "talk" }, micButton(true), h("div", { class: "talk-meta" }, latencyReadout(), noiseChip, typed)))));

    // conversation rendering
    let userLi = null, saathiLi = null;
    const addTurn = (who, text, final) => {
      if (who === "user") {
        if (!userLi) { userLi = h("li", { class: "turn you" }, h("span", { class: "who" }, "You (spoken)"), h("p")); convo.append(userLi); }
        userLi.querySelector("p").textContent = text; userLi.classList.toggle("partial", !final);
        if (final) userLi = null; saathiLi = null;
      } else {
        if (!saathiLi) { saathiLi = h("li", { class: "turn saathi" }, h("span", { class: "who" }, "Saathi (spoken)"), h("p")); convo.append(saathiLi); userLi = null; }
        saathiLi.querySelector("p").textContent += text;
      }
      convo.scrollTop = convo.scrollHeight;
    };
    const tlRow = (status, name, detail, ms, hl) => {
      const li = h("li", { class: `tl ${status}`, tabindex: hl ? "0" : null, onclick: hl ? () => drawHL(hl) : null },
        h("span", { class: "dot", "aria-hidden": "true" }), h("span", { class: "tl-name" }, name),
        h("span", { class: "quiet small tl-detail", title: detail || "" }, detail || ""),
        h("span", { class: "tl-ms" }, ms != null ? `${ms} ms` : ""), h("span", { class: "quiet small" }, new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })));
      timeline.append(li); timeline.scrollTop = timeline.scrollHeight;
    };
    const STEP_LABEL = { requested: "Request heard", located: "Tag located", boundary_traced: "Boundary traced", rules_checked: "Rules checked", read_back: "Plan read back",
      draft_created: "Draft permit sent to issuer", approved: "Issuer approved", valves_isolated: "All valves isolated", verified: "Zero energy proven", complete: "Isolation complete",
      blocked: "Blocked by a rule", escalated: "Escalated to engineer", rejected: "Issuer rejected", cancelled: "Cancelled", corrected: "Corrected", undo: "Undone", approval_reminder: "Issuer reminded (15 min)" };

    let wfId = null, poller = null;
    const refreshWf = async () => {
      if (!wfId) return;
      try {
        const wf = await api(`/api/workflows/${wfId}`);
        for (const st of wf.steps || []) if (st.status === "done") doneTags.add(st.tag); else doneTags.delete(st.tag);
        const next = (wf.steps || []).find((st) => st.status === "pending");
        if (["approved", "valves_isolated"].includes(wf.state) && next) {
          const n = wf.steps.indexOf(next) + 1;
          stepCard.hidden = false;
          stepCard.replaceChildren(h("span", { class: "who" }, `Step ${n} of ${wf.steps.length}`),
            h("p", { class: "step-big" }, next.action === "close_lock" ? "Close and lock " : "Open to drain ", h("span", { class: "tag" }, next.tag)),
            h("p", { class: "quiet small" }, "Say “", next.tag, " closed and locked” when done."));
        } else if (wf.state === "draft_created") {
          stepCard.hidden = false;
          stepCard.replaceChildren(h("span", { class: "who warn" }, "Waiting for the permit issuer"), h("p", { class: "step-mid" }, `Permit ${wf.permit_id}`), h("p", { class: "quiet small" }, "Approval comes from Google Chat or the permit desk."));
        } else if (wf.state === "valves_isolated") {
          const v = wf.plan && wf.plan.verify_zero;
          stepCard.hidden = false;
          stepCard.replaceChildren(h("span", { class: "who" }, "Prove zero energy"), h("p", { class: "step-big" }, "Read ", h("span", { class: "tag" }, v ? v.tag : "portable gauge")));
        } else if (wf.state === "complete") {
          stepCard.hidden = false; stepCard.replaceChildren(h("span", { class: "who ok" }, "Isolation complete"), h("p", { class: "step-mid" }, wf.plan.tag));
        } else stepCard.hidden = true;
        if (lastHL) drawHL(lastHL);
      } catch (_) { /* transient */ }
    };
    const watch = (id) => { if (id && id !== wfId) { wfId = id; clearInterval(poller); poller = setInterval(refreshWf, 5000); } refreshWf(); };
    S.viewCleanup.push(() => clearInterval(poller));

    const on = (e) => {
      const m = e.detail;
      switch (m.type) {
        case "transcript": addTurn(m.speaker, m.text, m.final); break;
        case "turn_complete": saathiLi = null; break;
        case "highlight": lastHL = m; drawHL(m); cite.replaceChildren(h("span", { class: "quiet" }, "Highlighted on "), h("strong", null, doc.title || doc.sheet_id), ": ", m.nodes.filter((n) => n.tag).map((n) => n.tag).slice(0, 12).join(", ")); break;
        case "timeline": tlRow(m.status, STEP_LABEL[m.step] || m.step, m.detail ? (typeof m.detail === "string" ? m.detail : JSON.stringify(m.detail)) : m.tool, m.ms, lastHL); if (m.workflow_id) watch(m.workflow_id); break;
        case "tool": tlRow(m.status === "error" ? "error" : m.status === "blocked" ? "needs_you" : "tool", m.tool.replace(/_/g, " "), null, m.ms, lastHL); if (m.workflow_id) watch(m.workflow_id); break;
        case "readback":
          readCard.hidden = false;
          readCard.replaceChildren(h("span", { class: "who warn" }, "Read-back: say “confirm” or “cancel”"), h("p", null, m.text),
            h("div", { class: "row-btns" }, h("button", { class: "btn primary", type: "button", onclick: () => { voice.text("confirm"); readCard.hidden = true; } }, "Confirm"),
              h("button", { class: "btn", type: "button", onclick: () => { voice.text("cancel"); readCard.hidden = true; } }, "Cancel")));
          break;
        case "permit": readCard.hidden = true; watch(m.permit.workflow_id); break;
        case "permit_decided": refreshWf(); break;
        case "valve": if (m.state === "pending") doneTags.delete(m.tag); else doneTags.add(m.tag); refreshWf(); break;
        case "clarify":
          clarify.hidden = false;
          clarify.replaceChildren(h("span", { class: "who warn" }, "Saathi asks"), h("p", null, m.question),
            h("div", { class: "row-btns" }, (m.options || []).map((o) => h("button", { class: "btn big", type: "button", onclick: () => { voice.text(o); clarify.hidden = true; } }, o))));
          break;
        case "resume": banner.hidden = false; banner.className = "field-banner warn"; banner.textContent = `Resumed your open workflow for ${m.workflow.slots.tag || "?"} at “${STEP_LABEL[m.workflow.state] || m.workflow.state}”.`; watch(m.workflow.id); break;
        case "trust": showTrust(m); break;
        case "noise": noiseChip.textContent = `Noise: ${m.noise}`; noiseChip.classList.toggle("warn", ["high", "extreme"].includes(m.noise)); break;
        case "error": banner.hidden = false; banner.className = "field-banner"; banner.textContent = `Voice: ${m.error}`; break;
        case "status":
          if (m.state === "closed") { banner.hidden = false; banner.className = "field-banner warn"; banner.textContent = "Reconnecting… your workflow is saved."; }
          else if (m.state === "unavailable") { banner.hidden = false; if (m.code === 4401) banner.textContent = "Voice needs you to sign in (Permit desk → Sign in with Google)."; }
          else banner.hidden = true;
          break;
        default: break;
      }
    };
    voice.addEventListener("any", on);
    S.viewCleanup.push(() => voice.removeEventListener("any", on));
    voice.connect("field", sheet).catch((err) => { banner.hidden = false; banner.textContent = `Voice not connected: ${err.message}`; });
    return wrap;
  }

  // ================================================================ permit desk (issuer, engineer)
  function whoPanel(onChange) {
    if (CFG.firebase) {
      return h("div", { class: "panel who-panel" }, Auth.user ? `Signed in as ${Auth.user.email}` : h("button", { class: "btn primary", type: "button", onclick: async () => { await Auth.signIn(); onChange(); } }, "Sign in with Google"));
    }
    return h("div", { class: "panel who-panel" }, h("span", { class: "quiet small" }, "Local demo identity (production uses Google sign-in):"),
      h("input", { type: "text", value: store.get("user", "demo-operator"), "aria-label": "Name", onchange: (e) => { store.set("user", e.target.value); onChange(); } }),
      h("select", { "aria-label": "Role", onchange: (e) => { store.set("role", e.target.value); onChange(); } },
        ["operator", "issuer", "engineer", "admin"].map((r) => h("option", { value: r, selected: store.get("role", "operator") === r }, r))));
  }
  function viewPermits() {
    const wrap = h("div", null, header("Permit desk", "Draft permits wait here for the permit issuer. Saathi drafts; only an issuer approves."));
    const list = h("div", { class: "stack" });
    const load = async () => {
      let permits = [];
      try { permits = await api("/api/permits"); } catch (err) { list.replaceChildren(h("div", { class: "empty" }, err.message)); return; }
      const issuer = store.get("role", "operator") === "issuer" || Auth.user;
      if (!permits.length) { list.replaceChildren(h("div", { class: "empty" }, h("h2", null, "No permits yet"), h("p", null, "Ask Saathi on the field screen: “isolate P-101 for seal replacement”."))); return; }
      list.replaceChildren(...permits.map((p) => {
        const rules = p.rules || {};
        return h("article", { class: `panel permit ${p.status}` },
          h("div", { class: "panel-head" }, h("h2", null, `${p.equipment} · ${p.work_type}`), h("span", { class: `badge st-${p.status}` }, p.status.replace(/_/g, " "))),
          h("p", { class: "quiet small" }, `${p.id} · ${p.sheet_title} · requested by ${p.requester} at ${ago(p.created)}${p.decided_by ? ` · ${p.status} by ${p.decided_by}` : ""}`),
          h("ol", { class: "iso-list" }, p.isolation.map((c) => h("li", null, "Close and lock ", h("strong", null, c.tag), h("span", { class: "quiet" }, ` (${c.side})`))),
            (p.open_to_drain || []).map((t) => h("li", null, "Open ", h("strong", null, t), " to drain"))),
          h("p", null, "Zero-energy check: ", h("strong", null, p.verify_zero ? `${p.verify_zero.tag} reads ${p.verify_zero.expect}` : "portable gauge")),
          h("p", { class: "small" }, "Rule checks: ", rules.ok ? "no active permit · equipment stopped · boundary closed · no passing valve" : "see log"),
          p.read_back ? h("blockquote", { class: "small" }, "Read back to the operator: ", p.read_back) : null,
          h("div", { class: "row-btns" },
            p.status === "pending_approval" && issuer ? [
              h("button", { class: "btn ok", type: "button", onclick: async () => { try { await api(`/api/permits/${p.id}/decide`, { method: "POST", body: JSON.stringify({ decision: "approve" }) }); load(); } catch (err) { alert(err.message); } } }, "Approve"),
              h("button", { class: "btn danger", type: "button", onclick: async () => { const c = prompt("Reason for rejecting?") || ""; try { await api(`/api/permits/${p.id}/decide`, { method: "POST", body: JSON.stringify({ decision: "reject", comment: c }) }); load(); } catch (err) { alert(err.message); } } }, "Reject")] : null,
            p.status === "pending_approval" && !issuer ? h("span", { class: "quiet small" }, "Switch the role to issuer to approve.") : null,
            h("a", { class: "btn", href: `${CFG.gateway}/api/permits/${p.id}/pdf`, target: "_blank" }, "Permit PDF"),
            h("a", { class: "btn", href: `#/field` }, "Open field view")));
      }));
    };
    wrap.append(whoPanel(load), list);
    load();
    const t = setInterval(load, 6000);
    S.viewCleanup.push(() => clearInterval(t));
    return wrap;
  }

  // ================================================================ upload and review (admin)
  function viewIngest() {
    const wrap = h("div", null, header("Upload and review drawings", "Gemini reads a scanned P&ID into a graph. Nothing is used until an admin or engineer accepts it."));
    const msg = h("p", { class: "small", "aria-live": "polite" });
    const form = h("form", { class: "panel", onsubmit: async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      msg.textContent = "Reading the drawing with Gemini… this takes a minute per page.";
      try { const r = await api("/api/ingest", { method: "POST", body: fd }); msg.textContent = `Parsed ${r.sheets.map((x) => `${x.sheet_id} (${x.nodes} items, ${x.edges} connections)`).join(", ")}. Review below.`; load(); } catch (err) { msg.textContent = `Failed: ${err.message}`; }
    } },
      h("div", { class: "field" }, h("label", { for: "f-file" }, "Drawing (PDF, PNG or JPG)"), h("input", { id: "f-file", name: "file", type: "file", accept: ".pdf,.png,.jpg,.jpeg", required: true })),
      h("div", { class: "field" }, h("label", { for: "f-title" }, "Title, e.g. PID-07 Cooling water"), h("input", { id: "f-title", name: "title", type: "text" })),
      h("div", { class: "field" }, h("label", { for: "f-level" }, "Difficulty (sets the trust envelope; unknown = 5)"),
        h("select", { id: "f-level", name: "level" }, [5, 4, 3, 2, 1].map((l) => h("option", { value: l }, `Level ${l}`)))),
      h("div", { class: "row-btns" }, h("button", { class: "btn primary", type: "submit" }, "Upload and read")), msg);
    const pending = h("div", { class: "stack" });
    const load = async () => {
      const all = await api("/api/drawings?pending=true").catch(() => []);
      const todo = all.filter((d) => d.status === "pending_review");
      if (!todo.length) { pending.replaceChildren(h("div", { class: "empty" }, "Nothing waiting for review.")); return; }
      pending.replaceChildren(...await Promise.all(todo.map(async (d0) => {
        const d = await api(`/api/drawings/${encodeURIComponent(d0.sheet_id)}`);
        const [iw, ih] = d.image_size;
        const stage = makeStage({ id: d.sheet_id, size: [iw, ih], sheet: [iw, ih], image: `${CFG.gateway}${d.image}`, rotation: 0, nodes: d.nodes.filter((n) => n.tag).map((n) => [n.tag, n.kind, n.x, n.y]), crossings: [] });
        stage.showTags(true);
        const rows = d.nodes.map((n) => ({ ...n }));
        const table = h("table", { class: "plain small" }, h("thead", null, h("tr", null, ["Tag", "Kind", "Remove"].map((c) => h("th", null, c)))),
          h("tbody", null, rows.map((n) => h("tr", null,
            h("td", null, h("input", { type: "text", value: n.tag || "", "aria-label": `Tag of ${n.id}`, oninput: (e) => { n.tag = e.target.value || null; } })),
            h("td", null, n.kind), h("td", null, h("input", { type: "checkbox", "aria-label": `Remove ${n.id}`, onchange: (e) => { n.removed = e.target.checked; } }))))));
        return h("article", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, d.title), h("span", { class: "badge sim" }, "Pending review")),
          stage.el, h("p", { class: "quiet small" }, `${d.nodes.length} items, ${d.edges.length} connections read by ${d.parsed_by || "Gemini"}. Rings show every tag it read; check them against the drawing.`),
          h("details", null, h("summary", null, "Fix tags"), h("div", { class: "scroll-x" }, table)),
          h("div", { class: "row-btns" }, h("button", { class: "btn primary", type: "button", onclick: async () => {
            const keep = rows.filter((n) => !n.removed), ids = new Set(keep.map((n) => n.id));
            await api(`/api/drawings/${encodeURIComponent(d.sheet_id)}/accept`, { method: "POST", body: JSON.stringify({ nodes: keep.map(({ px, py, removed, ...n }) => n), edges: d.edges.filter((e) => ids.has(e.src) && ids.has(e.dst)) }) });
            load();
          } }, "Accept graph")));
      })));
    };
    wrap.append(whoPanel(load), h("div", { class: "grid-2" }, form, h("div", null, h("h2", null, "Waiting for review"), pending)));
    load();
    return wrap;
  }

  // ================================================================ shift handover
  function viewHandover() {
    const wrap = h("div", null, header("Shift handover", "The shift's actions and spoken notes, rewritten for the incoming operator, the engineer and the plant manager, in their languages."));
    const msg = h("p", { class: "small", "aria-live": "polite" });
    const notes = h("textarea", { rows: 4, placeholder: "Notes from the outgoing operator (or say them to Saathi: “prepare the handover”)", "aria-label": "Handover notes" });
    const list = h("div", { class: "stack" });
    const load = async () => {
      const hs = await api("/api/handovers").catch(() => []);
      list.replaceChildren(...(hs.length ? hs : []).map((x) => h("article", { class: "panel" },
        h("div", { class: "panel-head" }, h("h2", null, `Handover by ${x.by} · ${ago(x.t)}`), h("span", { class: "badge" }, x.status)),
        x.source.startsWith("template") ? h("p", { class: "small warn" }, "Written from a template: no Gemini model configured.") : null,
        h("div", { class: "grid-3" }, Object.entries(x.versions).map(([a, v]) => h("div", null,
          h("h3", null, { operator: "Incoming operator", engineer: "Shift engineer", manager: "Plant manager" }[a], h("span", { class: "quiet small" }, ` · ${x.languages[a]}`)),
          h("p", null, v), x.audio && x.audio[a] ? h("audio", { controls: true, src: `${CFG.gateway}/api/handovers/${x.id}/audio/${a}` }) : null))),
        x.status === "draft" ? h("div", { class: "row-btns" }, h("button", { class: "btn primary", type: "button", onclick: async () => { await api(`/api/handovers/${x.id}/post`, { method: "POST" }); load(); } }, "I listened: post to the shift space")) : null)));
      if (!hs.length) list.replaceChildren(h("div", { class: "empty" }, "No handovers yet."));
    };
    wrap.append(h("div", { class: "panel" }, notes, h("div", { class: "row-btns", style: { marginTop: "10px" } },
      h("button", { class: "btn primary", type: "button", onclick: async () => { msg.textContent = "Preparing…"; try { await api("/api/handovers", { method: "POST", body: JSON.stringify({ notes: notes.value, language: voice.lang }) }); msg.textContent = ""; load(); } catch (err) { msg.textContent = err.message; } } }, "Prepare handover")), msg), list);
    load();
    return wrap;
  }

  // ================================================================ trust board: spoken-question dials
  // Language x noise for one family and level, from the trust table the gate reads.
  async function voicePanel() {
    const t = await api("/api/trust").catch(() => null);
    const cells = (t && t.cells) || {};
    const keys = Object.keys(cells).filter((k) => k.split("|").length === 4);
    const panel = h("section", { class: "panel vdials" }, h("div", { class: "panel-head" }, h("h2", null, "Spoken questions: language × noise"),
      h("span", { class: "quiet small" }, "What the trust gate reads before Saathi answers or acts")));
    if (!keys.length) {
      panel.append(h("p", { class: "quiet" }, "No spoken-question results yet. Run the Voice Task Factory: ", h("code", null, "python -m voicefactory build … synth … run … score"), ". Until then Saathi refuses isolation as unmeasured."));
      return panel;
    }
    const fams = [...new Set(keys.map((k) => k.split("|")[0]))].sort();
    const levels = [...new Set(keys.map((k) => k.split("|")[1]))].sort();
    const LANGS = [["en", "English"], ["ta", "Tamil + Tanglish"], ["hi", "Hindi + Hinglish"]];
    const NOISE = ["quiet", "low", "medium", "high", "extreme"];
    const sel = { fam: fams.includes("isolation") ? "isolation" : fams[0], level: levels[0] };
    const mk = (name, opts) => h("select", { "aria-label": name, onchange: (e) => { sel[name === "Question family" ? "fam" : "level"] = e.target.value; draw(); } },
      opts.map((o) => h("option", { value: o, selected: o === sel.fam || o === sel.level }, name === "Level" ? `Level ${o}` : o.replace(/_/g, " "))));
    const grid = h("div", { class: "scroll-x" });
    const sources = h("p", { class: "small" });
    const draw = () => {
      const used = new Set();
      grid.replaceChildren(h("table", { class: "vgrid" },
        h("thead", null, h("tr", null, h("th", null, ""), NOISE.map((n) => h("th", { scope: "col" }, n)))),
        h("tbody", null, LANGS.map(([l, name]) => h("tr", null, h("th", { scope: "row" }, name), NOISE.map((n) => {
          const c = cells[`${sel.fam}|${sel.level}|${l}|${n}`];
          if (!c) return h("td", { class: "vc unmeasured" }, "unmeasured");
          if (c.source) used.add(c.source);
          const st = c.n < t.min_n ? "few" : c.ci[0] >= t.threshold ? "inside" : "outside";
          return h("td", { class: `vc ${st}`, "data-tip": `${c.source || "measured"} · n=${c.n} · 95% CI ${Math.round(c.ci[0] * 100)}–${Math.round(c.ci[1] * 100)}%${c.unsafe ? ` · ${c.unsafe} unsafe` : ""}` },
            h("strong", null, `${Math.round((c.accuracy ?? 0) * 100)}%`), h("span", { class: "small" }, st === "inside" ? " inside" : st === "few" ? " too few" : " outside"));
        }))))));
      sources.replaceChildren(...[...used].map((s) => h("span", { class: `badge ${/placeholder|synthetic/.test(s) ? "sim" : ""}` }, s)));
    };
    panel.append(h("div", { class: "row-btns" }, mk("Question family", fams), mk("Level", levels)), grid,
      h("p", { class: "quiet small" }, `Inside = lower 95% bound at least ${Math.round(t.threshold * 100)}% with n ≥ ${t.min_n}. Safety questions outside are refused and escalated.`), sources);
    draw();
    return panel;
  }

  // ================================================================ wiring
  const asyncView = (fn) => (parts, q) => {
    const holder = h("div", { "aria-busy": "true" }, h("div", { class: "empty" }, "Loading…"));
    fn(parts, q).then((n) => { holder.replaceChildren(n); holder.removeAttribute("aria-busy"); }).catch((err) => holder.replaceChildren(h("div", { class: "empty" }, h("h2", null, "Could not load"), h("p", null, err.message))));
    return holder;
  };
  Object.assign(ROUTES, { field: asyncView(viewField), permits: viewPermits, ingest: viewIngest, handover: viewHandover });
  const showWho = () => { const wc = document.getElementById("who-chip"); if (wc) wc.textContent = Auth.user ? Auth.user.email : `${store.get("user", "demo-operator")} · ${store.get("role", "operator")}`; };
  window.addEventListener("pid:route", (e) => {
    showWho();
    const v = e.detail.view;
    document.body.classList.toggle("on-field", v === "field");
    if (v === "board") queueMicrotask(async () => { const view = document.getElementById("view"); const p = await voicePanel(); if (S.view === "board") view.append(p); });
    if (v !== "field") {
      drawBar(v);
      voice.view = v;
      if (voice.connected) voice.connect(v, null).catch(() => {});   // same socket: context only; field -> workspace: reconnect
    }
  });
  Auth.init().catch(() => {});
  if ("serviceWorker" in navigator && location.protocol !== "file:") navigator.serviceWorker.register("sw.js").catch(() => {});
})();
