/* P&ID Saathi workspace (Task Factory screens). Static: reads data/bundle.json. Live features use /api
   when served by the Saathi gateway (`python -m pidfactory serve` locally, Cloud Run in production).
   Voice and the Saathi screens live in saathi.js. No build step, no dependencies. */
(() => {
  "use strict";

  // ------------------------------------------------------------------ constants
  const FAMILIES = ["count", "tag_lookup", "line_connected", "flow_path", "next_equipment", "loop_measured", "isolation", "absent"];
  const FAM = {
    count: ["Counting", 1], tag_lookup: ["Tag reading", 2], line_connected: ["Line connectivity", 3],
    flow_path: ["Flow path", 3], next_equipment: ["Next equipment", 3], loop_measured: ["Control loop", 3],
    isolation: ["Isolation", 5], absent: ["Absent items", 4],
  };
  const DIAL_LABEL = {
    rows: "Process lines", transfer_lines: "Transfer lines", tag_font_px: "Tag text size (px)",
    resolution: "Scan resolution", noise: "Scan noise", rotation_deg: "Skew (degrees)", crossing_style: "Crossing style",
  };
  const MODEL_COLORS = ["--m1", "--m2", "--m3", "--m4"];

  // ------------------------------------------------------------------ state
  const S = { bundle: null, live: false, models: [], threshold: 0.8, viewCleanup: [] };

  // ------------------------------------------------------------------ dom helpers
  function h(tag, attrs, ...kids) {
    const el = tag === "frag" ? document.createDocumentFragment() : document.createElement(tag);
    if (attrs) for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (k === "html") el.innerHTML = v; // only ever used with our own static SVG markup
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids.flat(Infinity)) {
      if (c == null || c === false) continue;
      el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  }
  const svgNS = "http://www.w3.org/2000/svg";
  function s(tag, attrs, ...kids) {
    const el = document.createElementNS(svgNS, tag);
    if (attrs) for (const [k, v] of Object.entries(attrs)) if (v != null) el.setAttribute(k, v);
    for (const c of kids.flat(Infinity)) if (c != null) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    return el;
  }
  const pct = (v, d = 0) => (v == null ? "–" : `${(v * 100).toFixed(d)}%`);
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const ICON = {
    ok: '<svg viewBox="0 0 20 20" class="mark ok" aria-hidden="true"><path d="M4 10.5l4 4 8-9"/></svg>',
    bad: '<svg viewBox="0 0 20 20" class="mark bad" aria-hidden="true"><path d="M5 5l10 10M15 5L5 15"/></svg>',
    na: '<svg viewBox="0 0 20 20" class="mark na" aria-hidden="true"><path d="M5 10h10"/></svg>',
    valve: '<svg viewBox="0 0 26 22" aria-hidden="true"><path class="fill" d="M3 3v16l10-8zM23 3v16l-10-8z"/></svg>',
  };
  const mark = (state, label) => h("span", { html: ICON[state], role: "img", "aria-label": label });

  // ------------------------------------------------------------------ tooltip
  const tip = document.getElementById("tip");
  document.addEventListener("pointerover", (e) => {
    const t = e.target.closest("[data-tip]");
    if (!t) return;
    tip.textContent = t.dataset.tip; tip.hidden = false;
  });
  document.addEventListener("pointermove", (e) => {
    if (tip.hidden) return;
    const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
    const y = Math.min(e.clientY + 16, window.innerHeight - tip.offsetHeight - 8);
    tip.style.left = `${x}px`; tip.style.top = `${y}px`;
  });
  document.addEventListener("pointerout", (e) => { if (e.target.closest("[data-tip]")) tip.hidden = true; });
  document.addEventListener("pointerdown", () => { tip.hidden = true; });
  window.addEventListener("scroll", () => { tip.hidden = true; }, { passive: true });

  // ------------------------------------------------------------------ theme
  function setTheme(t) {
    if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
    try { t ? localStorage.setItem("theme", t) : localStorage.removeItem("theme"); } catch (_) { /* storage blocked */ }
  }
  try { const t = localStorage.getItem("theme"); if (t) document.documentElement.dataset.theme = t; } catch (_) { /* ignore */ }
  function toggleTheme() {
    const dark = document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    setTheme(dark ? "light" : "dark");
    route();
  }
  document.getElementById("theme-toggle").addEventListener("click", toggleTheme);
  document.getElementById("theme-toggle-2").addEventListener("click", () => { document.querySelector(".more").open = false; toggleTheme(); });

  // ------------------------------------------------------------------ data model
  const suites = () => (S.bundle ? Object.entries(S.bundle.suites) : []);
  const suite = (name) => S.bundle && S.bundle.suites[name];
  function modelLabel(key) {
    const b = key.replace(/__(image|text_only)$/, "");
    if (b.startsWith("gemini_")) {
      const n = b.slice(b.indexOf("_") + 1);
      if (n.endsWith("_low")) return `${n.slice(0, -4)} · low resolution`;
      if (n.endsWith("_medium")) return `${n.slice(0, -7)} · medium resolution`;
      if (n.endsWith("_tiles")) return `${n.slice(0, -6)} · zoom tiles`;
      return `${n} · high resolution`;
    }
    if (b === "random") return "Random guess";
    if (b === "template") return "Wording only";
    if (b === "human") return "Human reader (40 tasks)";
    if (b === "oracle") return "Oracle";
    if (b.startsWith("simulated_")) return `Simulated ${b.slice(10)}`;
    return b;
  }
  function modelKind(key) {
    const b = key.replace(/__(image|text_only)$/, "");
    if (S.bundle.simulated_runs.some((r) => r.startsWith(b))) return "sim";
    if (b === "random" || b === "oracle" || b === "template" || b === "human") return "base";
    return "real";
  }
  function collectModels() {
    const keys = new Set();
    for (const [, su] of suites()) for (const k of Object.keys(su.results)) if (k.endsWith("__image")) keys.add(k);
    const order = { real: 0, sim: 1, base: 2 };
    const list = [...keys].sort((a, b) => order[modelKind(a)] - order[modelKind(b)] || a.localeCompare(b));
    let ci = 0;
    S.models = list.map((key) => ({
      key, label: modelLabel(key), kind: modelKind(key),
      color: modelKind(key) === "base" ? "--m5" : MODEL_COLORS[ci++ % MODEL_COLORS.length],
    }));
  }
  const runOf = (su, key) => su && su.report && su.report.runs[key];
  const levelsSuite = () => suites().map(([n, su]) => [n, su]).find(([, su]) => su.sheets.some((x) => x.level != null)) || [];
  const sweepsSuite = () => suites().map(([n, su]) => [n, su]).find(([, su]) => su.sheets.some((x) => x.sweep_dial)) || [];
  const ciText = (ci, n) => (ci ? `95% interval ${pct(ci[0])}–${pct(ci[1])}${n ? `, ${n} tasks` : ""}` : "");
  const straddles = (ci) => !!ci && ci[0] < S.threshold && ci[1] >= S.threshold;
  const stateOf = (acc) => (acc == null ? "na" : acc >= S.threshold ? "ok" : acc >= S.threshold - 0.15 ? "warn" : "bad");
  const modelBadge = (m) => m.kind === "sim" ? h("span", { class: "badge sim", "data-tip": "Simulated results for testing the app. Not a real model." }, "Simulated")
    : m.kind === "base" ? h("span", { class: "badge base" }, "Baseline") : null;
  const swatch = (m) => h("span", { class: "model-swatch", style: { background: `var(${m.color})` }, "aria-hidden": "true" });

  // ------------------------------------------------------------------ router
  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [path, qs] = raw.split("?");
    const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
    return { parts, q: Object.fromEntries(new URLSearchParams(qs || "")) };
  }
  const NO_BUNDLE = new Set(["studio", "field", "permits", "ingest", "handover"]);
  const ROUTES = { "": viewBoard, breaks: viewBreaks, sheets: viewSheets, sheet: viewSheet, twins: viewTwins, studio: viewStudio, run: viewRun, method: viewMethod };
  function route() {
    S.viewCleanup.forEach((f) => f()); S.viewCleanup = [];
    const { parts, q } = parseHash();
    const name = parts[0] || "";
    const fn = ROUTES[name] || viewBoard;
    const nav = name === "sheet" ? "sheets" : name || "board";
    document.querySelectorAll("[data-route]").forEach((a) => a.toggleAttribute("aria-current", false));
    document.querySelectorAll(`[data-route="${nav}"]`).forEach((a) => a.setAttribute("aria-current", "page"));
    document.querySelector(".more") && (document.querySelector(".more").open = false);
    const view = document.getElementById("view");
    view.replaceChildren();
    const node = S.bundle || NO_BUNDLE.has(name) ? fn(parts.slice(1), q) : viewNoData();
    S.view = name || "board";
    window.dispatchEvent(new CustomEvent("pid:route", { detail: { view: S.view, parts, q } }));
    view.append(h("div", { class: "view-enter" }, node));
    tip.hidden = true;
  }
  window.addEventListener("hashchange", () => { route(); document.getElementById("main").focus({ preventScroll: false }); window.scrollTo(0, 0); });

  // ------------------------------------------------------------------ views
  function header(title, lede) {
    return h("frag", null, h("h1", null, title), lede ? h("p", { class: "lede" }, lede) : null);
  }

  function viewNoData() {
    return h("div", null, header("No results loaded yet", null),
      h("div", { class: "empty" },
        h("h2", null, "Export a suite to see results here"),
        h("p", null, "Run these from the project folder, then reload this page."),
        h("pre", { class: "code", style: { textAlign: "left", maxWidth: "640px", margin: "12px auto 0" } },
          "python -m pidfactory generate --suite levels --n 8 --out data/levels\n" +
          "python -m pidfactory run --data data/levels --models gemini:gemini-3.8-flash --text-only\n" +
          "python -m pidfactory app --suite data/levels\n" +
          "python -m pidfactory serve")));
  }

  // ---------- Trust board
  function viewBoard() {
    const [lname, lsu] = levelsSuite();
    if (!lsu || !lsu.report) return viewNoData();
    // the human check has 8 tasks per level, far too few for per-family cells: chart only
    // runs without a full envelope (the 40-task human check, L4-L5-only experiments) are charted, not carded
    const models = S.models.filter((m) => runOf(lsu, m.key) && runOf(lsu, m.key).trust_envelope.max_safe_level);
    const wrap = h("div", null, header("Which model can you trust, and for what?",
      `Each card shows where a model stays at or above ${pct(S.threshold)} accuracy as P&ID sheets get denser, smaller and noisier (levels L1 to L5). A closed valve marks where trust ends.`));
    const grid = h("div", { class: "models" });
    for (const m of models) grid.append(modelCard(m, lname, lsu));
    wrap.append(grid, h("div", { class: "legend", "aria-label": "Legend" },
      h("span", null, h("i", { style: { background: "color-mix(in srgb, var(--ok) 35%, var(--surface-2))" } }), `Trusted (≥ ${pct(S.threshold)})`),
      h("span", null, h("i", { style: { background: "color-mix(in srgb, var(--warn) 35%, var(--surface-2))" } }), "Caution (within 15 points)"),
      h("span", null, h("i", { style: { background: "color-mix(in srgb, var(--bad) 30%, var(--surface-2))" } }), "Unsafe"),
      h("span", null, h("i", { style: { outline: "1.5px dashed var(--quiet)", outlineOffset: "-2px", background: "var(--surface-2)" } }), "Dashed: 95% interval crosses the threshold"),
      h("span", null, h("span", { class: "valve", style: { position: "static", transform: "none" }, html: ICON.valve }), "Trust ends here")));
    return wrap;
  }

  function modelCard(m, sname, su) {
    const r = runOf(su, m.key);
    const base = m.key.replace(/__image$/, "");
    const vg = su.report.vision_gain && su.report.vision_gain[base];
    const env = r.trust_envelope.max_safe_level;
    const safe = FAMILIES.filter((f) => env[f] >= 3).map((f) => FAM[f][0].toLowerCase());
    const never = FAMILIES.filter((f) => env[f] === 0).map((f) => FAM[f][0].toLowerCase());
    let verdict = env.ALL >= 1 ? `Reliable overall up to L${env.ALL}.` : "Not reliable overall even on the easiest sheets.";
    if (never.length) verdict += ` Never reliable for ${never.join(", ")}.`;
    else if (safe.length) verdict += ` Holds to L3 or beyond for ${safe.join(", ")}.`;
    if (m.kind === "real" && r.stated_conf_at_max >= 0.99) verdict += ` States confidence 1.0 on ${pct(r.stated_conf_at_max)} of answers, so its own confidence tells you nothing.`;
    const yn = r.yesno;
    const kv = (label, v, state, tipText) => h("div", { class: "kpi", "data-tip": tipText }, h("div", { class: `v ${state || ""}` }, v), h("div", { class: "k" }, label));
    const hall = r.hallucination_rate, cw = r.confident_wrong_rate;
    const panel = h("section", { class: "panel", "aria-label": m.label },
      h("div", { class: "model-head" }, swatch(m), h("h2", null, m.label), modelBadge(m)),
      h("p", { class: "verdict" }, verdict),
      h("div", { class: "kpis" },
        kv("Accuracy", pct(r.accuracy), stateOf(r.accuracy), `${ciText(r.accuracy_ci, r.n)}. Risk-weighted (isolation counts 5x a miscount): ${pct(r.risk_weighted_accuracy)}.`),
        kv("Invents absent items", pct(hall), hall == null ? "" : hall > 0.2 ? "bad" : hall > 0.05 ? "warn" : "ok", "Share of questions about items not on the drawing that the model answered instead of saying ABSENT."),
        r.token_conf_n
          ? kv("Sure and wrong", pct(r.token_confident_wrong_rate), r.token_confident_wrong_rate > 0.1 ? "bad" : r.token_confident_wrong_rate > 0.03 ? "warn" : "ok", `Wrong answers where the model put 80% or more probability on its answer tokens. Its stated confidence is useless (1.0 on ${pct(r.stated_conf_at_max)} of answers), so this uses token probabilities. Confidence signal (AUROC): ${r.token_auroc} (0.5 = none, 1 = perfect).`)
          : kv("Confident and wrong", pct(cw), cw == null ? "" : cw > 0.1 ? "bad" : cw > 0.03 ? "warn" : "ok", "Wrong answers given with stated confidence of 0.8 or more."),
        yn ? kv("Says “no”", `${pct(yn.said_no)}`, Math.abs(yn.bias) > 0.1 ? "warn" : "", `On yes/no questions it answers “no” ${pct(yn.said_no)} of the time; the true share is ${pct(yn.true_no)} (bias ${yn.bias >= 0 ? "+" : ""}${Math.round(yn.bias * 100)} pts, ${yn.n} questions).`) : null,
        r.wrong_kind_rate != null ? kv("Wrong kind of item", pct(r.wrong_kind_rate), r.wrong_kind_rate > 0.1 ? "bad" : r.wrong_kind_rate > 0.03 ? "warn" : "ok", `Tag answers naming the wrong class of item, such as a valve or instrument when equipment was asked for (${r.wrong_kind_n} answers). Invented tags not on the drawing: ${pct(r.invented_tag_rate)}.`) : null,
        kv("Twin consistency", pct(r.twin_consistency), stateOf(r.twin_consistency), `Both versions of a mirror-twin pair answered correctly (${r.twin_pairs} pairs). Shows whether the model reads flow arrows.`),
        kv("Vision gain", vg && vg.overall != null ? `${vg.overall >= 0 ? "+" : ""}${Math.round(vg.overall * 100)} pts` : "–", "", "Accuracy with the drawing minus accuracy without it. Large means the tasks really need the image.")),
      envelope(m, r, sname));
    return panel;
  }

  function envelope(m, r, sname) {
    const g = h("div", { class: "env", role: "table", "aria-label": `Trust envelope for ${m.label}` });
    g.append(h("div", { class: "env-head env-head-name", role: "columnheader" }, "Task family"),
      h("div", { class: "env-levels env-head", role: "row" }, [1, 2, 3, 4, 5].map((l) => h("span", { role: "columnheader" }, `L${l}`))));
    for (const f of FAMILIES) {
      const safe = r.trust_envelope.max_safe_level[f];
      const pipe = h("div", { class: "pipe", role: "row" });
      for (let l = 1; l <= 5; l++) {
        const acc = r.by_family_level[`${f}|${l}`];
        const ci = (r.by_family_level_ci || {})[`${f}|${l}`] || {};
        const st = stateOf(acc);
        const unsure = straddles(ci.ci);
        pipe.append(h("button", {
          class: `seg ${st}${unsure ? " unsure" : ""}`, type: "button", disabled: st === "na",
          "aria-label": `${FAM[f][0]}, level ${l}: ${acc == null ? "no tasks" : pct(acc)}${unsure ? ", too few tasks to be sure" : ""}`,
          "data-tip": acc == null ? "No tasks at this level" : `${FAM[f][0]} at L${l}: ${pct(acc)} correct (${ciText(ci.ci, ci.n)}).${unsure ? " The interval crosses the threshold: not enough tasks to call it." : ""} Open these sheets.`,
          onclick: () => { location.hash = `#/sheets?suite=${encodeURIComponent(sname)}&level=${l}&family=${f}&model=${encodeURIComponent(m.key)}`; },
        }, acc == null ? "–" : pct(acc)));
      }
      if (safe < 5) pipe.append(h("span", { class: "valve", style: { left: `${(safe / 5) * 100}%` }, html: ICON.valve, "data-tip": `Trust ends after L${safe}`, role: "img", "aria-label": `Trust ends after level ${safe}` }));
      g.append(h("div", { class: "env-name", role: "rowheader" }, FAM[f][0], " ", h("span", { class: "risk", "data-tip": `Risk weight ${FAM[f][1]}` }, "●".repeat(FAM[f][1]))), pipe);
    }
    return g;
  }

  // ---------- Break points
  function viewBreaks() {
    const wrap = h("div", null, header("Where each model breaks",
      "Overall accuracy by difficulty level, then one dial at a time with everything else held at level 2. A steep drop shows the factor that matters most."));
    const [, lsu] = levelsSuite();
    const [, ssu] = sweepsSuite();
    if (lsu && lsu.report) {
      const models = S.models.filter((m) => runOf(lsu, m.key));
      const box = h("section", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Accuracy by level"), h("span", { class: "quiet small" }, `bands = 95% interval · dashed line = ${pct(S.threshold)} threshold`)));
      const chart = h("div", { class: "chart" });
      box.append(chart, seriesKey(models));
      wrap.append(box);
      responsive(chart, (w) => lineChart(w, 280, ["L1", "L2", "L3", "L4", "L5"], models.map((m) => ({
        m, values: ["1", "2", "3", "4", "5"].map((l) => (runOf(lsu, m.key).by_level[l] || {}).accuracy),
        ns: ["1", "2", "3", "4", "5"].map((l) => (runOf(lsu, m.key).by_level[l] || {}).n),
        cis: ["1", "2", "3", "4", "5"].map((l) => (runOf(lsu, m.key).by_level[l] || {}).ci),
      }))));
      // family heat map for one model
      const pick = h("div", { class: "chips", role: "group", "aria-label": "Choose model" });
      const heat = h("div", { class: "scroll-x" });
      const real = models.filter((m) => m.kind !== "base");
      let cur = (real[0] || models[0]);
      const draw = () => {
        pick.replaceChildren(...real.map((m) => h("button", { class: "chip", type: "button", "aria-pressed": String(m === cur), onclick: () => { cur = m; draw(); } }, m.label)));
        heat.replaceChildren(heatTable(runOf(lsu, cur.key)));
      };
      draw();
      wrap.append(h("section", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Accuracy by task family and level")), pick, h("div", { style: { height: "12px" } }), heat));
      // vision gain
      const vg = lsu.report.vision_gain || {};
      if (Object.keys(vg).length) {
        const vbox = h("section", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "How much the drawing helps"), h("span", { class: "quiet small" }, "accuracy with the image minus without it")));
        const bars = h("div", { class: "bars" });
        const mm = real.filter((m) => vg[m.key.replace(/__image$/, "")]);
        for (const m of mm) {
          const g = vg[m.key.replace(/__image$/, "")];
          bars.append(h("h3", { style: { marginTop: "8px" } }, m.label));
          for (const f of FAMILIES) {
            const v = g.by_family[f];
            if (v == null) continue;
            bars.append(h("div", { class: "bar-row" }, h("span", null, FAM[f][0]),
              h("div", { class: "bar-track" }, h("div", { class: "bar-fill", style: { width: `${Math.max(0, v) * 100}%`, background: `var(${m.color})` } })),
              h("span", { class: "num small" }, `${v >= 0 ? "+" : ""}${Math.round(v * 100)}`)));
          }
        }
        vbox.append(bars);
        wrap.append(vbox);
      }
    }
    if (ssu && ssu.report) {
      const models = S.models.filter((m) => runOf(ssu, m.key));
      const full = models.find((m) => m.kind !== "base" && Object.keys(runOf(ssu, m.key).by_sweep || {}).length) || models[0];
      const dials = Object.keys(runOf(ssu, full.key).by_sweep || {});
      const box = h("section", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Turning one dial at a time"), h("span", { class: "quiet small" }, "bands = 95% interval")), seriesKey(models));
      const mult = h("div", { class: "multiples", style: { marginTop: "14px" } });
      for (const d of dials) {
        const cell = h("div", null, h("h3", null, DIAL_LABEL[d] || d));
        const c = h("div", { class: "chart" });
        cell.append(c);
        mult.append(cell);
        const xs = Object.keys(runOf(ssu, full.key).by_sweep[d]);
        responsive(c, (w) => lineChart(w, 190, xs, models.map((m) => ({
          m, values: xs.map((x) => ((runOf(ssu, m.key).by_sweep[d] || {})[x] || {}).accuracy),
          ns: xs.map((x) => ((runOf(ssu, m.key).by_sweep[d] || {})[x] || {}).n),
          cis: xs.map((x) => ((runOf(ssu, m.key).by_sweep[d] || {})[x] || {}).ci),
        })), true));
      }
      box.append(mult);
      wrap.append(box);
    }
    // accuracy against the text size the model actually sees (after the API resizes the image)
    const BINS = ["0-4", "4-6", "6-8", "8-10", "10-12", "12-16", "16+"];
    const fsrc = [lsu, ssu].filter((su) => su && su.report);
    const fmodels = S.models.filter((m) => m.kind === "real" && fsrc.some((su) => runOf(su, m.key)));
    if (fmodels.length) {
      const merged = (m) => {
        const acc = {};
        for (const su of fsrc) {
          const r = runOf(su, m.key);
          for (const [b, v] of Object.entries((r && r.by_effective_font) || {})) {
            const a = acc[b] || (acc[b] = { k: 0, n: 0 });
            a.k += Math.round(v.accuracy * v.n); a.n += v.n;
          }
        }
        return acc;
      };
      const wil = (k, n) => { const z = 1.96, p = k / n, d = 1 + z * z / n, c = (p + z * z / (2 * n)) / d, hw = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d; return [Math.max(0, c - hw), Math.min(1, c + hw)]; };
      const fbox = h("section", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Accuracy by the text size the model actually sees"),
        h("span", { class: "quiet small" }, "tag text height after the API shrinks the image; bins with 10+ tasks")),
        h("p", { class: "quiet small", style: { marginTop: 0 } }, "The API resizes each drawing to fit its image budget before the model sees it, so two scans at different resolutions can reach the model at the same size. This chart uses the size after that resizing, pooled over both suites."),
        seriesKey(fmodels));
      const fc = h("div", { class: "chart" });
      fbox.append(fc);
      wrap.append(fbox);
      responsive(fc, (w) => lineChart(w, 260, BINS.map((b) => `${b} px`), fmodels.map((m) => {
        const a = merged(m);
        const ok = (b) => a[b] && a[b].n >= 10;
        return { m, values: BINS.map((b) => (ok(b) ? a[b].k / a[b].n : null)), ns: BINS.map((b) => (a[b] ? a[b].n : 0)), cis: BINS.map((b) => (ok(b) ? wil(a[b].k, a[b].n) : null)) };
      })));
    }
    if (!lsu && !ssu) return viewNoData();
    return wrap;
  }

  function seriesKey(models) {
    return h("div", { class: "series-key" }, models.map((m) => h("span", null,
      h("i", { style: { background: `var(${m.color})`, opacity: m.kind === "base" ? 0.7 : 1 } }), m.label, " ", modelBadge(m))));
  }

  function heatTable(r) {
    const t = h("table", { class: "heat" });
    t.append(h("thead", null, h("tr", null, h("th", { scope: "col" }, "Family"), [1, 2, 3, 4, 5].map((l) => h("th", { scope: "col", style: { textAlign: "center" } }, `L${l}`)))));
    const tb = h("tbody");
    for (const f of FAMILIES) {
      tb.append(h("tr", null, h("th", { scope: "row" }, FAM[f][0]), [1, 2, 3, 4, 5].map((l) => {
        const a = r.by_family_level[`${f}|${l}`];
        const st = stateOf(a);
        const bg = st === "na" ? "var(--surface)" : `color-mix(in srgb, var(--${st}) ${st === "ok" ? 22 : 20}%, var(--surface-2))`;
        return h("td", { style: { background: bg }, "data-tip": a == null ? "no tasks" : `${FAM[f][0]}, L${l}: ${pct(a)}` }, a == null ? "–" : pct(a));
      })));
    }
    t.append(tb);
    return t;
  }

  function responsive(container, draw) {
    let last = 0;
    const ro = new ResizeObserver(() => {
      const w = Math.round(container.clientWidth);
      if (w && w !== last) { last = w; container.replaceChildren(draw(w)); }
    });
    ro.observe(container);
    S.viewCleanup.push(() => ro.disconnect());
  }

  function lineChart(W, H, xs, series, compact) {
    const pad = { l: 40, r: 12, t: 12, b: 28 };
    const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
    const X = (i) => pad.l + (xs.length === 1 ? iw / 2 : (i * iw) / (xs.length - 1));
    const Y = (v) => pad.t + (1 - v) * ih;
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Accuracy for ${series.map((x) => x.m.label).join(", ")}` });
    for (const v of [0, 0.25, 0.5, 0.75, 1]) {
      svg.append(s("line", { class: "grid", x1: pad.l, x2: W - pad.r, y1: Y(v), y2: Y(v) }),
        s("text", { x: pad.l - 8, y: Y(v) + 4, "text-anchor": "end" }, `${v * 100}%`));
    }
    svg.append(s("line", { class: "thr", x1: pad.l, x2: W - pad.r, y1: Y(S.threshold), y2: Y(S.threshold) }));
    xs.forEach((x, i) => {
      const label = compact && String(x).length > 6 ? String(x).slice(0, 6) : x;
      svg.append(s("text", { x: X(i), y: H - 8, "text-anchor": "middle" }, label));
    });
    for (const { m, cis } of series) {
      if (!cis) continue;
      let seg = [];
      const flush = () => {
        if (seg.length > 1) {
          const top = seg.map(([i, c]) => `${X(i)} ${Y(c[1])}`).join(" L");
          const bot = seg.slice().reverse().map(([i, c]) => `${X(i)} ${Y(c[0])}`).join(" L");
          svg.append(s("path", { d: `M${top} L${bot} Z`, fill: css(m.color), opacity: m.kind === "base" ? 0.06 : 0.13, stroke: "none" }));
        }
        seg = [];
      };
      cis.forEach((c, i) => (c ? seg.push([i, c]) : flush()));
      flush();
    }
    for (const { m, values, ns, cis } of series) {
      const col = css(m.color);
      const pts = values.map((v, i) => (v == null ? null : [X(i), Y(v)]));
      let d = "";
      pts.forEach((p, i) => { if (p) d += `${d && pts[i - 1] ? "L" : "M"}${p[0]} ${p[1]}`; });
      svg.append(s("path", { d, stroke: col, "stroke-width": m.kind === "base" ? 1.5 : 2.5, "stroke-dasharray": m.kind === "base" ? "5 4" : null, fill: "none" }));
      pts.forEach((p, i) => {
        if (!p) return;
        const c = s("circle", { cx: p[0], cy: p[1], r: 5, fill: col, stroke: css("--surface-2"), "stroke-width": 2, "data-tip": `${m.label} · ${xs[i]}: ${pct(values[i])} (${cis && cis[i] ? ciText(cis[i], ns[i]) : `${ns[i]} tasks`})` });
        c.setAttribute("tabindex", "0");
        svg.append(c);
      });
    }
    return svg;
  }

  // ---------- Sheets explorer
  function viewSheets(_, q) {
    const names = suites().map(([n]) => n);
    if (!names.length) return viewNoData();
    const st = { suite: q.suite && suite(q.suite) ? q.suite : names[0], level: q.level || "", dial: q.dial || "", family: q.family || "", model: q.model || "" };
    const wrap = h("div", null, header("Generated sheets", "Every drawing in the suite with its computed answer key. Open one to zoom in, see every question and how each model answered."));
    const filters = h("div", { class: "filters" });
    const grid = h("div", { class: "sheet-grid" });
    const count = h("p", { class: "quiet small", "aria-live": "polite" });
    const sync = () => {
      const p = new URLSearchParams(Object.entries(st).filter(([, v]) => v));
      history.replaceState(null, "", `#/sheets?${p}`);
    };
    const draw = () => {
      const su = suite(st.suite);
      const levels = [...new Set(su.sheets.map((x) => x.level).filter((x) => x != null))].sort();
      const dials = [...new Set(su.sheets.map((x) => x.sweep_dial).filter(Boolean))];
      const chipRow = (label, opts, key, fmt, noAll) => h("div", null, h("span", { class: "flabel", id: `f-${key}` }, label),
        h("div", { class: "chips", role: "group", "aria-labelledby": `f-${key}` },
          [...(noAll ? [] : [["", "All"]]), ...opts.map((o) => [String(o), fmt ? fmt(o) : String(o)])].map(([v, t]) =>
            h("button", { class: "chip", type: "button", "aria-pressed": String(st[key] === v), onclick: () => { st[key] = v; if (key === "suite") { st.level = ""; st.dial = ""; } sync(); draw(); } }, t))));
      filters.replaceChildren(...[
        names.length > 1 ? chipRow("Suite", names, "suite", null, true) : null,
        levels.length ? chipRow("Level", levels, "level", (l) => `L${l}`) : null,
        dials.length ? chipRow("Dial swept", dials, "dial", (d) => DIAL_LABEL[d] || d) : null,
        chipRow("Highlight a task family", FAMILIES, "family", (f) => FAM[f][0])].filter(Boolean));
      let list = su.sheets.filter((x) => (!st.level || String(x.level) === st.level) && (!st.dial || x.sweep_dial === st.dial));
      const tasksBy = groupTasks(su);
      count.textContent = `${list.length} sheets`;
      const models = S.models.filter((m) => su.results[m.key] && m.kind !== "base");
      grid.replaceChildren(...list.map((x) => sheetCard(st.suite, su, x, tasksBy[x.id] || [], models, st.family)));
      if (!list.length) grid.replaceChildren(h("div", { class: "empty" }, "No sheets match these filters. Choose All on a filter to widen the list."));
    };
    draw();
    wrap.append(filters, count, grid);
    return wrap;
  }

  function groupTasks(su) {
    if (su._tb) return su._tb;
    const by = {};
    for (const t of su.tasks) (by[t.sheet_id] = by[t.sheet_id] || []).push(t);
    su._tb = by;
    return by;
  }

  function sheetCard(sname, su, x, tasks, models, family) {
    const tag = x.level != null ? `L${x.level}` : `${DIAL_LABEL[x.sweep_dial] || x.sweep_dial} = ${x.sweep_value}`;
    const ts = family ? tasks.filter((t) => t.family === family) : tasks;
    const minis = h("div", { class: "minis" }, models.map((m) => {
      const res = su.results[m.key];
      const done = ts.filter((t) => res[t.id]);
      const acc = done.length ? done.filter((t) => res[t.id][2]).length / done.length : null;
      return h("div", { class: "mini", "data-tip": `${m.label}: ${acc == null ? "no answers" : pct(acc)} on ${done.length} ${family ? FAM[family][0].toLowerCase() + " " : ""}tasks` },
        h("span", null, m.label), h("div", { class: "bar-track" }, h("div", { class: "bar-fill", style: { width: `${(acc || 0) * 100}%`, background: `var(${m.color})` } })),
        h("span", { class: "num" }, pct(acc)));
    }));
    return h("a", { class: "sheet-card", href: `#/sheet/${encodeURIComponent(sname)}/${encodeURIComponent(x.id)}${family ? `?family=${family}` : ""}` },
      h("div", { class: "thumb" }, h("img", { src: x.image, alt: `P&ID sheet ${x.id}`, loading: "lazy", decoding: "async" })),
      h("div", { class: "meta" },
        h("div", { class: "row" }, h("h3", null, x.id), h("span", { class: "badge" }, tag)),
        h("div", { class: "quiet small" }, `${ts.length} ${family ? FAM[family][0].toLowerCase() : ""} questions${x.twin_of ? " · mirror twin" : ""}`),
        models.length ? minis : null));
  }

  // ---------- Sheet viewer
  function viewSheet(parts, q) {
    const [sname, sid] = parts;
    const su = suite(sname);
    const x = su && su.sheets.find((y) => y.id === sid);
    if (!x) return h("div", { class: "empty" }, h("h2", null, "Sheet not found"), h("a", { href: "#/sheets" }, "Back to all sheets"));
    const tasks = (groupTasks(su)[sid] || []).filter((t) => !q.family || t.family === q.family);
    const twin = su.sheets.find((y) => y.twin_of === sid) || (x.twin_of && su.sheets.find((y) => y.id === x.twin_of));
    const stage = makeStage(x);
    const models = S.models.filter((m) => su.results[m.key]);
    const qlist = h("div", { class: "qlist", role: "list" });
    let selected = null;
    const select = (t, btn) => {
      selected = selected === t ? null : t;
      qlist.querySelectorAll(".q").forEach((b) => b.setAttribute("aria-pressed", String(b === btn && !!selected)));
      stage.highlight(selected ? selected.evidence : []);
    };
    for (const t of tasks) qlist.append(questionCard(t, su, models, select));
    const tag = x.level != null ? `Level ${x.level}` : `${DIAL_LABEL[x.sweep_dial] || x.sweep_dial} = ${x.sweep_value}`;
    const head = h("div", null,
      h("p", { class: "small", style: { margin: "0 0 6px" } }, h("a", { href: `#/sheets?suite=${encodeURIComponent(sname)}` }, "All sheets")),
      h("h1", null, `Sheet ${x.id}`),
      h("p", { class: "lede" }, `${tag} · ${x.dials.rows} process lines · ${x.dials.transfer_lines} transfer lines · ${x.crossings.length} pipe crossings · seed ${x.seed}. `,
        twin ? h("a", { href: `#/sheet/${encodeURIComponent(sname)}/${encodeURIComponent(twin.id)}` }, x.twin_of ? "Open the original sheet" : "Open its mirror twin") : null));
    return h("div", null, head, h("div", { class: "viewer" },
      h("div", { class: "stage-wrap" }, stage.el, stage.tools),
      h("section", { "aria-label": "Questions on this sheet" },
        h("div", { class: "panel-head" }, h("h2", null, `${tasks.length} questions`), h("span", { class: "quiet small" }, "Select one to highlight its evidence")),
        qlist)));
  }

  function questionCard(t, su, models, select) {
    const btn = h("button", { class: "q", type: "button", "aria-pressed": "false", role: "listitem" });
    const truth = Array.isArray(t.answer) ? t.answer.join(", ") : String(t.answer);
    btn.append(...[
      h("div", { class: "fam" }, h("span", null, FAM[t.family][0], t.subtype === "twin" ? " · twin" : ""), h("span", { class: "risk-dots", "data-tip": `Risk weight ${t.risk}` }, "●".repeat(t.risk))),
      h("p", { class: "text" }, t.question),
      h("div", { class: "truth" }, h("span", { class: "quiet" }, "Correct answer: "), h("strong", null, truth)),
      models.map((m) => {
        const r = su.results[m.key][t.id];
        if (!r) return h("div", { class: "ans" }, mark("na", "not run"), h("span", null, h("span", { class: "who" }, m.label), "not run"), h("span"));
        const [ans, conf, ok, , , err, prob] = r;
        const a = err ? "error" : Array.isArray(ans) ? ans.join(", ") : ans == null ? "no answer" : String(ans);
        return h("div", { class: "ans" }, mark(ok ? "ok" : "bad", ok ? "correct" : "wrong"),
          h("span", null, h("span", { class: "who" }, m.label), h("span", { class: "what" }, a)),
          prob != null
            ? h("span", { class: "conf", "data-tip": `Probability the model put on its answer tokens. It stated confidence ${conf == null ? "–" : pct(conf)}.` }, `p ${Math.round(prob * 100)}%`)
            : h("span", { class: "conf", "data-tip": "Confidence the model stated" }, conf == null ? "" : `conf ${Math.round(conf * 100)}%`));
      })].flat());
    btn.addEventListener("click", () => select(t, btn));
    return btn;
  }

  function makeStage(x, opts = {}) {
    const [iw, ih] = x.size;
    const [sw, sh] = x.sheet;
    const el = h("div", { class: "stage", tabindex: "0", role: "img", "aria-label": `Drawing ${x.id || ""}. Drag to pan, scroll or pinch to zoom, plus and minus keys to zoom.` });
    const img = h("img", { src: x.image, width: iw, height: ih, alt: "" });
    const ov = s("svg", { class: "overlay", viewBox: `0 0 ${sw} ${sh}`, preserveAspectRatio: "none" });
    const g = s("g", { transform: `rotate(${-(x.rotation || 0)} ${sw / 2} ${sh / 2})` });
    ov.append(g);
    const canvas = h("div", { class: "canvas", style: { width: `${iw}px`, height: `${ih}px` } }, img, ov);
    el.append(canvas);
    const layers = { tags: s("g", { visibility: "hidden" }), cross: s("g", { visibility: "hidden" }), ev: s("g"), flip: s("g") };
    for (const [tag, , cx, cy] of x.nodes) layers.tags.append(s("circle", { class: "tagdot", cx, cy, r: 26 }, s("title", null, tag)));
    for (const [cx, cy] of x.crossings) layers.cross.append(s("circle", { class: "cross", cx, cy, r: 16 }));
    g.append(layers.tags, layers.cross, layers.ev, layers.flip);
    const pos = (tag) => x.nodes.find((n) => n[0] === tag);
    if (opts.flipped) { const p = pos(opts.flipped); if (p) layers.flip.append(s("circle", { class: "flip", cx: p[2], cy: p[3], r: 40 })); }
    let k = 1, tx = 0, ty = 0;
    const apply = () => { canvas.style.transform = `translate(${tx}px, ${ty}px) scale(${k})`; };
    const fit = () => {
      const W = el.clientWidth, H = el.clientHeight;
      k = Math.min(W / iw, H / ih); tx = (W - iw * k) / 2; ty = (H - ih * k) / 2; apply();
    };
    const zoomAt = (f, cx, cy) => {
      const nk = Math.max(0.1, Math.min(6, k * f));
      tx = cx - ((cx - tx) * nk) / k; ty = cy - ((cy - ty) * nk) / k; k = nk; apply();
    };
    el.addEventListener("wheel", (e) => { e.preventDefault(); const r = el.getBoundingClientRect(); zoomAt(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top); }, { passive: false });
    const ptrs = new Map();
    let pinch = null;
    el.addEventListener("pointerdown", (e) => { el.setPointerCapture(e.pointerId); ptrs.set(e.pointerId, [e.clientX, e.clientY]); el.classList.add("dragging"); });
    el.addEventListener("pointermove", (e) => {
      if (!ptrs.has(e.pointerId)) return;
      const prev = ptrs.get(e.pointerId);
      ptrs.set(e.pointerId, [e.clientX, e.clientY]);
      if (ptrs.size === 2) {
        const [a, b] = [...ptrs.values()];
        const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        const r = el.getBoundingClientRect();
        if (pinch) zoomAt(d / pinch, (a[0] + b[0]) / 2 - r.left, (a[1] + b[1]) / 2 - r.top);
        pinch = d;
      } else { tx += e.clientX - prev[0]; ty += e.clientY - prev[1]; apply(); }
    });
    const up = (e) => { ptrs.delete(e.pointerId); if (ptrs.size < 2) pinch = null; if (!ptrs.size) el.classList.remove("dragging"); };
    el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
    el.addEventListener("keydown", (e) => {
      const W = el.clientWidth / 2, H = el.clientHeight / 2;
      if (e.key === "+" || e.key === "=") zoomAt(1.25, W, H);
      else if (e.key === "-") zoomAt(0.8, W, H);
      else if (e.key === "0") fit();
      else if (e.key.startsWith("Arrow")) { const d = 40; if (e.key === "ArrowLeft") tx += d; if (e.key === "ArrowRight") tx -= d; if (e.key === "ArrowUp") ty += d; if (e.key === "ArrowDown") ty -= d; apply(); }
      else return;
      e.preventDefault();
    });
    const ro = new ResizeObserver(() => fit());
    ro.observe(el);
    S.viewCleanup.push(() => ro.disconnect());
    const toggle = (label, layer, tipText) => h("label", { class: "toggle", "data-tip": tipText },
      h("input", { type: "checkbox", onchange: (e) => layers[layer].setAttribute("visibility", e.target.checked ? "visible" : "hidden") }), label);
    const tools = h("div", { class: "stage-tools" },
      h("button", { class: "btn", type: "button", onclick: () => { const r = el.getBoundingClientRect(); zoomAt(1.3, r.width / 2, r.height / 2); }, "aria-label": "Zoom in" }, "+"),
      h("button", { class: "btn", type: "button", onclick: () => { const r = el.getBoundingClientRect(); zoomAt(0.77, r.width / 2, r.height / 2); }, "aria-label": "Zoom out" }, "−"),
      h("button", { class: "btn", type: "button", onclick: fit }, "Fit"),
      h("span", { class: "sep" }),
      toggle("Tagged items", "tags", "Ring every tagged item from the answer key"),
      toggle("Pipe crossings", "cross", "Mark where pipes cross without connecting"));
    const highlight = (tags) => {
      layers.ev.replaceChildren();
      for (const t of tags || []) { const p = pos(t); if (p) layers.ev.append(s("circle", { class: "ev", cx: p[2], cy: p[3], r: 34 })); }
    };
    // zoom to a point given in sheet units (voice: "zoom to HV-401")
    const zoomTo = (sx, sy, nk = 2.2) => {
      const W = el.clientWidth, H = el.clientHeight, u = iw / sw;
      k = nk; tx = W / 2 - sx * u * k; ty = H / 2 - sy * u * k; apply();
    };
    const showTags = (on) => layers.tags.setAttribute("visibility", on ? "visible" : "hidden");
    const api = { el, tools, highlight, fit, zoomTo, showTags, layer: layers.ev, pos, x };
    S.stage = api;
    S.viewCleanup.push(() => { if (S.stage === api) S.stage = null; });
    return api;
  }

  // ---------- Twins
  function viewTwins(parts, q) {
    const pairs = [];
    for (const [n, su] of suites()) for (const t of su.sheets.filter((y) => y.twin_of)) {
      const orig = su.sheets.find((y) => y.id === t.twin_of);
      if (orig) pairs.push({ suite: n, su, a: orig, b: t });
    }
    const wrap = h("div", null, header("Mirror twins",
      "Each pair is identical except that one transfer line flows the other way. The questions are word-for-word the same and the correct answers flip, so a model only scores on a pair if it actually reads the flow arrows."));
    if (!pairs.length) { wrap.append(h("div", { class: "empty" }, "No twin pairs in the loaded suites. Generate a suite with more sheets to get some.")); return wrap; }
    const idx = Math.max(0, pairs.findIndex((p) => p.b.id === q.pair));
    const sel = h("select", { "aria-label": "Choose a twin pair", class: "", style: { minHeight: "44px", padding: "0 12px", borderRadius: "6px", border: "1px solid var(--rule)", background: "var(--surface-2)" },
      onchange: (e) => { location.hash = `#/twins?pair=${encodeURIComponent(e.target.value)}`; } },
    pairs.map((p) => h("option", { value: p.b.id, selected: p === pairs[idx] }, `${p.a.id}  (flipped ${p.b.flipped || "a transfer line"})`)));
    const p = pairs[idx];
    const mode = { v: q.mode || (matchMedia("(max-width: 640px)").matches ? "slide" : "side") };
    const body = h("div");
    const draw = () => {
      body.replaceChildren();
      const mk = (x, label) => {
        const [sw, sh] = x.sheet;
        const pt = x.nodes.find((n) => n[0] === p.b.flipped);
        const ov = pt ? s("svg", { class: "fig-svg", viewBox: `0 0 ${sw} ${sh}`, preserveAspectRatio: "none", style: `height:100%` },
          s("g", { transform: `rotate(${-(x.rotation || 0)} ${sw / 2} ${sh / 2})` }, s("circle", { class: "flip", cx: pt[2], cy: pt[3], r: 46, "stroke-width": 5 }))) : null;
        return h("figure", null, h("img", { src: x.image, alt: `${label}: sheet ${x.id}` }), ov, h("figcaption", null, label));
      };
      if (mode.v === "side") body.append(h("div", { class: "side" }, mk(p.a, `Original ${p.a.id}`), mk(p.b, `Twin: ${p.b.flipped} flows the other way`)));
      else {
        const cmp = h("div", { class: "compare", style: { "--cut": "50%" } }, h("img", { src: p.a.image, alt: `Original ${p.a.id}` }),
          h("div", { class: "top" }, h("img", { src: p.b.image, alt: `Twin ${p.b.id}` })), h("div", { class: "handle", "aria-hidden": "true" }));
        const rng = h("input", { type: "range", min: 0, max: 100, value: 50, class: "compare-range", "aria-label": "Slide between original and twin",
          oninput: (e) => cmp.style.setProperty("--cut", `${e.target.value}%`) });
        body.append(cmp, rng, h("p", { class: "quiet small" }, `Left of the line: original. Right of the line: twin, where ${p.b.flipped} flows the other way.`));
      }
      const models = S.models.filter((m) => p.su.results[m.key] && m.kind !== "base");
      const tA = p.su.tasks.filter((t) => t.sheet_id === p.a.id && t.twin_pair);
      const rows = tA.map((ta) => {
        const tb = p.su.tasks.find((t) => t.twin_pair === ta.twin_pair && t.sheet_id === p.b.id);
        return h("tr", null, h("td", null, ta.question), h("td", null, `${ta.answer} / ${tb ? tb.answer : "–"}`),
          models.map((m) => {
            const ra = p.su.results[m.key][ta.id], rb = tb && p.su.results[m.key][tb.id];
            const both = ra && rb && ra[2] && rb[2];
            return h("td", null, mark(both ? "ok" : "bad", both ? "both right" : "at least one wrong"), " ", ra ? String(ra[0]) : "–", " / ", rb ? String(rb[0]) : "–");
          }));
      });
      body.append(h("section", { class: "panel", style: { marginTop: "16px" } }, h("h2", null, "Same question, opposite answers"),
        h("div", { class: "scroll-x" }, h("table", { class: "plain" }, h("thead", null, h("tr", null, h("th", null, "Question"), h("th", null, "Correct (original / twin)"),
          models.map((m) => h("th", null, m.label)))), h("tbody", null, rows)))));
    };
    draw();
    wrap.append(h("div", { class: "row-btns", style: { marginBottom: "16px", alignItems: "center" } }, sel,
      h("div", { class: "chips", role: "group", "aria-label": "Compare mode" },
        [["side", "Side by side"], ["slide", "Slider"]].map(([v, t]) => h("button", { class: "chip", type: "button", "aria-pressed": String(mode.v === v), onclick: (e) => { mode.v = v; e.target.parentNode.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", String(c === e.target))); draw(); } }, t)))), body);
    return wrap;
  }

  // ---------- Studio
  function viewStudio() {
    const wrap = h("div", null, header("Generator studio", "Turn the dials and generate a new sheet with its answer key. The same seed and dials always give the same sheet."));
    const st = { level: 2, seed: Math.floor(Math.random() * 1e6), rows: 3, transfer_lines: 1, tag_font_px: 16, resolution: 0.9, noise: 0, rotation_deg: 0, crossing_style: "hop" };
    const PRESETS = { 1: [2, 0, 18, 1, 0, 0, "hop"], 2: [3, 1, 16, 0.9, 0, 0, "hop"], 3: [4, 2, 14, 0.8, 0.25, 0, "hop"], 4: [5, 4, 12, 0.8, 0.5, 0.8, "plain"], 5: [6, 6, 11, 0.75, 0.7, 1.5, "plain"] };
    const form = h("form", { class: "panel", onsubmit: (e) => { e.preventDefault(); gen(); } });
    const out = h("div");
    const slider = (key, min, max, step, fmt = (v) => v) => {
      const o = h("output", null, fmt(st[key]));
      const i = h("input", { type: "range", min, max, step, value: st[key], id: `d-${key}`, oninput: (e) => { st[key] = Number(e.target.value); o.textContent = fmt(st[key]); } });
      return h("div", { class: "field" }, h("label", { for: `d-${key}` }, DIAL_LABEL[key], o), i);
    };
    const render = () => {
      form.replaceChildren(
        h("div", { class: "field" }, h("label", { for: "d-level" }, "Start from level"),
          h("select", { id: "d-level", onchange: (e) => { st.level = Number(e.target.value); const p = PRESETS[st.level]; [st.rows, st.transfer_lines, st.tag_font_px, st.resolution, st.noise, st.rotation_deg, st.crossing_style] = p; render(); } },
            [1, 2, 3, 4, 5].map((l) => h("option", { value: l, selected: l === st.level }, `Level ${l}`)))),
        slider("rows", 1, 8, 1), slider("transfer_lines", 0, 8, 1), slider("tag_font_px", 8, 22, 1),
        slider("resolution", 0.35, 1.2, 0.05, (v) => `${Math.round(v * 100)}%`), slider("noise", 0, 1, 0.05, (v) => `${Math.round(v * 100)}%`),
        slider("rotation_deg", 0, 4, 0.25, (v) => `${v}°`),
        h("div", { class: "field" }, h("label", { for: "d-cross" }, "Crossing style"),
          h("select", { id: "d-cross", onchange: (e) => { st.crossing_style = e.target.value; } }, ["hop", "plain"].map((v) => h("option", { value: v, selected: st.crossing_style === v }, v === "hop" ? "Jump-over hop (standard)" : "Plain crossing (harder)")))),
        h("div", { class: "field" }, h("label", { for: "d-seed" }, "Seed"), h("input", { id: "d-seed", type: "number", value: st.seed, oninput: (e) => { st.seed = Number(e.target.value); } })),
        h("div", { class: "row-btns" }, h("button", { class: "btn primary", type: "submit" }, "Generate sheet"),
          h("button", { class: "btn", type: "button", onclick: () => { st.seed = Math.floor(Math.random() * 1e6); render(); gen(); } }, "New seed")));
    };
    let last = null;
    const gen = async () => {
      if (!S.live) {
        out.replaceChildren(h("div", { class: "empty" }, h("h2", null, "Start the local server to generate sheets"),
          h("p", null, "Live generation needs the Python generator. In the project folder run:"), h("pre", { class: "code", style: { display: "inline-block", textAlign: "left" } }, "python -m pidfactory serve"),
          h("p", null, "then open http://localhost:8765/#/studio")));
        return;
      }
      out.replaceChildren(h("div", { class: "empty", "aria-busy": "true" }, "Drawing the sheet…"));
      const p = new URLSearchParams(Object.entries(st).map(([k, v]) => [k, String(v)]));
      try {
        const r = await fetch(`/api/generate?${p}`);
        const d = await r.json();
        if (!r.ok) throw new Error(d.error || r.statusText);
        last = d;
        const x = { ...d, id: `seed ${d.seed}` };
        const stage = makeStage(x);
        const dl = (name, href) => h("a", { class: "btn", href, download: name }, name.endsWith(".png") ? "Download image" : "Download answer key");
        const key = URL.createObjectURL(new Blob([JSON.stringify({ seed: d.seed, dials: d.dials, nodes: d.nodes, crossings: d.crossings, tasks: d.tasks }, null, 2)], { type: "application/json" }));
        S.viewCleanup.push(() => URL.revokeObjectURL(key));
        const list = h("div", { class: "qlist" }, d.tasks.map((t) => {
          const c = h("button", { class: "q", type: "button", "aria-pressed": "false" },
            h("div", { class: "fam" }, h("span", null, FAM[t.family][0]), h("span", { class: "risk-dots" }, "●".repeat(t.risk))),
            h("p", { class: "text" }, t.question),
            h("div", { class: "truth" }, h("span", { class: "quiet" }, "Correct answer: "), h("strong", null, Array.isArray(t.answer) ? t.answer.join(", ") : String(t.answer))));
          c.addEventListener("click", () => { const on = c.getAttribute("aria-pressed") !== "true"; list.querySelectorAll(".q").forEach((b) => b.setAttribute("aria-pressed", "false")); c.setAttribute("aria-pressed", String(on)); stage.highlight(on ? t.evidence : []); });
          return c;
        }));
        out.replaceChildren(...[
          d.issue ? h("div", { id: "", class: "panel", style: { borderColor: "var(--warn)", marginBottom: "12px" } }, `This sheet would be rejected from a suite: ${d.issue.replace(/_/g, " ")}. Try another seed.`) : null,
          stage.el, stage.tools,
          h("div", { class: "row-btns", style: { margin: "12px 0 20px" } }, dl(`pid-seed-${d.seed}.png`, d.image), dl(`pid-seed-${d.seed}-answers.json`, key)),
          h("h2", null, `${d.tasks.length} generated questions`), list].filter(Boolean));
      } catch (err) {
        out.replaceChildren(h("div", { class: "empty" }, h("h2", null, "Generation failed"), h("p", null, String(err.message || err)), h("p", null, "Check the server terminal for details, then try again.")));
      }
    };
    render();
    wrap.append(h("div", { class: "studio" }, form, out));
    // voice: "make a level 4 sheet with three rows" fills the form; generating is read back first
    S.studio = { state: st, set: (key, v) => { if (key === "level") { st.level = Number(v); const p = PRESETS[st.level]; if (p) [st.rows, st.transfer_lines, st.tag_font_px, st.resolution, st.noise, st.rotation_deg, st.crossing_style] = p; } else st[key] = typeof st[key] === "number" ? Number(v) : v; render(); }, gen };
    S.viewCleanup.push(() => { S.studio = null; });
    gen();
    return wrap;
  }

  // ---------- Run models
  function viewRun() {
    const wrap = h("div", null, header("Run models", "Build the exact command for an evaluation run. Runs are cached: if one stops, run it again and it resumes."));
    const names = suites().map(([n]) => n);
    const st = { suite: names[0] || "levels", models: "gemini:gemini-3.8-flash", limit: "40", text: true, detail: "high" };
    const cmd = h("pre", { class: "code" });
    const update = () => {
      cmd.textContent = [
        `python -m pidfactory run --data data/${st.suite} --models ${st.models.trim() || "gemini:<model>"}${st.text ? " --text-only" : ""}${st.limit ? ` --limit ${st.limit}` : ""}${st.detail !== "high" ? ` --detail ${st.detail}` : ""} --workers 4`,
        `python -m pidfactory score --data data/${st.suite}`,
        `python -m pidfactory app ${names.map((n) => `--suite data/${n}`).join(" ") || "--suite data/levels"}`,
      ].join("\n");
    };
    const field = (label, input) => h("div", { class: "field" }, h("label", null, label), input);
    const form = h("div", { class: "panel" },
      field("Suite", h("select", { onchange: (e) => { st.suite = e.target.value; update(); } }, (names.length ? names : ["levels"]).map((n) => h("option", { value: n }, n)))),
      field("Models (gemini:<model>, add @low, @medium or @tiles; comma separated)", h("input", { type: "text", value: st.models, oninput: (e) => { st.models = e.target.value; update(); } })),
      field("Limit tasks (blank = all)", h("input", { type: "number", min: 1, value: st.limit, oninput: (e) => { st.limit = e.target.value; update(); } })),
      field("Media resolution", h("select", { onchange: (e) => { st.detail = e.target.value; update(); } }, ["high", "medium", "low"].map((v) => h("option", { value: v }, v)))),
      h("label", { class: "toggle" }, h("input", { type: "checkbox", checked: true, onchange: (e) => { st.text = e.target.checked; update(); } }), "Also run without the image (shortcut check)"),
      h("div", { style: { marginTop: "12px" } }, cmd),
      h("div", { class: "row-btns", style: { marginTop: "10px" } }, h("button", { class: "btn", type: "button", onclick: async (e) => {
        try { await navigator.clipboard.writeText(cmd.textContent); e.target.textContent = "Copied"; } catch (_) { e.target.textContent = "Select the text to copy"; }
      } }, "Copy commands")));
    update();
    const progress = h("div", { class: "small quiet", "aria-live": "polite", style: { marginTop: "8px" } });
    const start = async () => {
      progress.textContent = "Starting…";
      try {
        const r = await fetch("/api/runs", { method: "POST", headers: { "content-type": "application/json", ...(window.SaathiAuth ? window.SaathiAuth.headers() : {}) },
          body: JSON.stringify({ suite: st.suite, models: st.models, limit: st.limit ? Number(st.limit) : null, text_only: st.text, detail: st.detail, levels: st.levels || null }) });
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || r.statusText);
        const poll = async () => {
          const p = await (await fetch(`/api/runs/${d.id}`)).json();
          progress.textContent = `${p.status}: ${p.done} of ${p.total} answered${p.where ? ` (${p.where})` : ""}`;
          window.dispatchEvent(new CustomEvent("pid:run-progress", { detail: p }));
          if (p.status === "running" || p.status === "queued") setTimeout(poll, 4000);
        };
        poll();
      } catch (err) { progress.textContent = `Could not start: ${err.message}`; }
    };
    form.append(h("div", { class: "row-btns", style: { marginTop: "10px" } }, h("button", { class: "btn primary", type: "button", onclick: start }, "Start run")), progress);
    S.runForm = { state: st, set: (key, v) => { st[key] = v; update(); }, start };
    S.viewCleanup.push(() => { S.runForm = null; });
    const runs = h("section", { class: "panel" }, h("h2", null, "Runs loaded in this app"));
    const t = h("table", { class: "plain" }, h("thead", null, h("tr", null, ["Suite", "Run", "Mode", "Answered", "Errors"].map((c) => h("th", null, c)))));
    const tb = h("tbody");
    for (const [n, su] of suites()) for (const [k, rows] of Object.entries(su.results)) {
      const vals = Object.values(rows);
      tb.append(h("tr", null, h("td", null, n), h("td", null, modelLabel(k), " ", modelKind(k) === "sim" ? h("span", { class: "badge sim" }, "Simulated") : null),
        h("td", null, k.endsWith("__text_only") ? "without image" : "with image"), h("td", null, `${vals.length} / ${su.tasks.length}`), h("td", null, vals.filter((v) => v[5]).length)));
    }
    t.append(tb);
    runs.append(h("div", { class: "scroll-x" }, t));
    wrap.append(h("div", { class: "grid-2" }, form, runs));
    return wrap;
  }

  // ---------- Method
  function viewMethod() {
    const wrap = h("div", null, header("Method and validation", "How every answer is produced and checked before any model sees a drawing."));
    const steps = [
      ["Graph first", "Each plant is generated as a graph: pumps with isolation valves, control stations with bypasses, ISA-5.1 control loops, transfer lines. The graph is the answer key."],
      ["Rendered from the graph", "Symbols, flow arrows, junction dots and jump-over hops are drawn from the graph, then scan noise, skew and resolution are applied."],
      ["Answers computed, never labelled", "Every answer comes from graph search: reachability, isolation boundaries, loop membership, geometry of crossings."],
      ["Ambiguous sheets rejected", "A sheet is dropped if any label overlaps another label or symbol, if a tag is not printed exactly once, or if its topology duplicates another sheet."],
      ["Shortcuts measured", "Each model also answers without the image. A large gap shows the tasks need the drawing."],
      ["Sanity baselines", "An oracle must score 100%; a random guesser sets the chance floor."],
      ["Uncertainty shown", "Every accuracy carries a 95% Wilson interval. A trust-board cell is dashed when its interval crosses the threshold: there are not enough tasks there to call it either way."],
      ["Real confidence, not stated confidence", "Models state confidence 1.0 almost always, so calibration uses the probability the model put on its answer tokens (logprobs) instead."],
      ["What the model really sees", "The API shrinks large images before the model sees them. Text size is also reported after that resizing, and a zoom-tile setup (drawing plus four enlarged quarters) tests whether resizing is what limits reading."],
    ];
    wrap.append(h("section", { class: "panel" }, h("h2", null, "How the factory works"),
      h("ol", { style: { margin: "12px 0 0", paddingLeft: "20px", display: "grid", gap: "10px" } }, steps.map(([a, b]) => h("li", null, h("strong", null, a), h("br"), h("span", { class: "quiet" }, b))))));
    for (const [n, su] of suites()) {
      const m = su.manifest;
      const rej = Object.entries(m.rejected_sheets || {});
      const rand = runOf(su, "random__image");
      wrap.append(h("section", { class: "panel" }, h("h2", null, `Suite: ${n}`),
        h("div", { class: "kpis", style: { marginTop: "12px" } },
          [["Sheets", m.sheets], ["Mirror-twin sheets", m.twin_sheets], ["Questions", m.tasks], ["Rejected sheets", rej.reduce((a, [, v]) => a + v, 0)], ["Random-guess accuracy", rand ? pct(rand.accuracy) : "–"]]
            .map(([k, v]) => h("div", { class: "kpi" }, h("div", { class: "v" }, v), h("div", { class: "k" }, k)))),
        h("div", { class: "grid-2" },
          h("div", null, h("h3", null, "Questions by family"), h("table", { class: "plain" }, h("tbody", null, Object.entries(m.tasks_by_family).map(([f, c]) => h("tr", null, h("td", null, (FAM[f] || [f])[0]), h("td", { class: "num" }, c)))))),
          h("div", null, h("h3", null, "Yes / no balance"), h("table", { class: "plain" }, h("tbody", null, Object.entries(m.yes_no_balance).map(([f, c]) => h("tr", null, h("td", null, (FAM[f] || [f])[0]), h("td", null, `${c.yes || 0} yes · ${c.no || 0} no`)))))),
          rej.length ? h("div", null, h("h3", null, "Rejected sheets by reason"), h("table", { class: "plain" }, h("tbody", null, rej.map(([k, v]) => h("tr", null, h("td", null, k.replace(/_/g, " ")), h("td", { class: "num" }, v)))))) : null)));
    }
    return wrap;
  }

  // ------------------------------------------------------------------ extension API (saathi.js)
  window.PID = { h, s, S, header, makeStage, ROUTES, route, FAM, FAMILIES, pct, mark, suites, suite, modelLabel };

  // ------------------------------------------------------------------ boot
  async function boot() {
    try {
      const r = await fetch("data/bundle.json", { cache: "no-store" });
      if (r.ok) S.bundle = await r.json();
    } catch (_) { /* no data yet: views show how to create it */ }
    try { const r = await fetch("/api/status"); S.live = r.ok && (await r.json()).live; } catch (_) { S.live = false; }
    if (S.bundle) {
      S.threshold = S.bundle.threshold || 0.8;
      collectModels();
      if (S.bundle.simulated_runs.length) {
        const b = document.getElementById("banner");
        b.hidden = false;
        b.textContent = "Some results on this page come from simulated models, used to test the app. They are marked Simulated. Replace them with real Gemini runs before presenting.";
      }
    }
    route();
  }
  boot();
})();
