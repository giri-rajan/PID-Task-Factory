"""Turn a scored report into charts and a Markdown summary."""
from __future__ import annotations

import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from .score import is_model_run  # noqa: E402

FAMILY_LABEL = {
    "count": "Counting", "tag_lookup": "Tag reading", "line_connected": "Line connectivity",
    "flow_path": "Flow path", "next_equipment": "Next equipment", "loop_measured": "Control loop",
    "isolation": "Isolation (safety)", "absent": "Absent item (honesty)",
}
DIAL_LABEL = {
    "rows": "Process lines", "transfer_lines": "Transfer lines", "tag_font_px": "Tag text size (px)",
    "resolution": "Scan resolution", "noise": "Scan noise", "rotation_deg": "Skew (degrees)",
    "crossing_style": "Crossing style",
}
PALETTE = ["#2563eb", "#ea580c", "#16a34a", "#9333ea", "#dc2626", "#0891b2", "#a16207", "#475569"]


def run_label(key: str) -> str:
    """gemini_gemini-3.8-flash_low__image -> 'gemini-3.8-flash, low resolution'."""
    base, _, mode = key.rpartition("__") if "__" in key else (key, "", "")
    if base.startswith("gemini_"):
        name = base.split("_", 1)[1]
        if name.endswith("_low"):
            name = name[:-4] + ", low resolution"
        elif name.endswith("_medium"):
            name = name[:-7] + ", medium resolution"
        elif name.endswith("_tiles"):
            name = name[:-6] + ", zoom tiles"
        else:
            name += ", high resolution"
    else:
        name = {"oracle": "Oracle", "random": "Random guess", "template": "Wording only (template)",
                "human": "Human reader"}.get(base, base)
    return name + (" (no image)" if mode == "text_only" else "")


def _image_runs(report):
    return {k: v for k, v in report["runs"].items() if k.endswith("__image")}


def _ci_err(points):
    """matplotlib yerr from [(acc, [lo, hi]), ...]."""
    lo = [max(0, a - c[0]) if a is not None and c else 0 for a, c in points]
    hi = [max(0, c[1] - a) if a is not None and c else 0 for a, c in points]
    return [lo, hi]


def _style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", color="#eee", lw=0.8)
    ax.set_axisbelow(True)


def _save(fig, out_dir, name, made):
    p = os.path.join(out_dir, name)
    fig.tight_layout()
    fig.savefig(p, dpi=150)
    plt.close(fig)
    made.append(p)


def charts(report: dict, out_dir: str) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    runs = _image_runs(report)
    made = []
    if not runs:
        return made
    thr = report.get("threshold", 0.8)
    color = {k: PALETTE[i % len(PALETTE)] for i, k in enumerate(runs)}

    # 1. accuracy vs difficulty level, with 95% intervals
    if any(s["by_level"] for s in runs.values()):
        fig, ax = plt.subplots(figsize=(7.5, 5.0))
        for i, (k, s) in enumerate(runs.items()):
            lv = sorted(s["by_level"], key=int)
            if not lv:
                continue
            pts = [(s["by_level"][x]["accuracy"], s["by_level"][x].get("ci")) for x in lv]
            xs = [int(x) + (i - len(runs) / 2) * 0.05 for x in lv]
            ax.errorbar(xs, [p[0] for p in pts], yerr=_ci_err(pts), marker="o", capsize=3,
                        color=color[k], label=run_label(k), lw=2)
        ax.axhline(thr, color="#999", ls="--", lw=1)
        ax.set(xlabel="Difficulty level", ylabel="Accuracy (95% interval)", ylim=(0, 1.02),
               title="Accuracy vs sheet difficulty")
        ax.set_xticks([1, 2, 3, 4, 5])
        ax.legend(frameon=False, fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=3)
        _style(ax)
        _save(fig, out_dir, "accuracy_by_level.png", made)

    # 2. family breakdown, with 95% intervals
    fams = sorted({f for s in runs.values() for f in s["by_family"]})
    fig, ax = plt.subplots(figsize=(9, 4.4))
    w = 0.8 / max(1, len(runs))
    for i, (k, s) in enumerate(runs.items()):
        xs = [j + i * w for j in range(len(fams))]
        pts = [(s["by_family"].get(f, {}).get("accuracy"), s["by_family"].get(f, {}).get("ci")) for f in fams]
        ax.bar(xs, [p[0] or 0 for p in pts], width=w, color=color[k], label=run_label(k))
        ax.errorbar(xs, [p[0] or 0 for p in pts], yerr=_ci_err(pts), fmt="none", ecolor="#333", capsize=2, lw=0.8)
    ax.axhline(thr, color="#999", ls="--", lw=1)
    ax.set_xticks([j + w * (len(runs) - 1) / 2 for j in range(len(fams))])
    ax.set_xticklabels([FAMILY_LABEL.get(f, f) for f in fams], rotation=30, ha="right", fontsize=8)
    ax.set(ylabel="Accuracy (95% interval)", ylim=(0, 1.02), title="Accuracy by task family")
    ax.legend(frameon=False, fontsize=8)
    _style(ax)
    _save(fig, out_dir, "accuracy_by_family.png", made)

    # 3. one-dial sweeps, with 95% bands
    dials = sorted({d for s in runs.values() for d in s["by_sweep"]})
    if dials:
        cols = 3
        nrows = (len(dials) + cols - 1) // cols
        fig, axes = plt.subplots(nrows, cols, figsize=(11.5, 3.3 * nrows), squeeze=False)
        for n, d in enumerate(dials):
            ax = axes[n // cols][n % cols]
            for k, s in runs.items():
                vals = s["by_sweep"].get(d, {})
                if not vals:
                    continue
                keys = list(vals)
                acc = [vals[x]["accuracy"] for x in keys]
                ci = [vals[x].get("ci") or [a, a] for x, a in zip(keys, acc)]
                ax.plot(range(len(keys)), acc, marker="o", color=color[k], label=run_label(k), lw=2)
                ax.fill_between(range(len(keys)), [c[0] for c in ci], [c[1] for c in ci], color=color[k], alpha=0.12, lw=0)
                ax.set_xticks(range(len(keys)))
                ax.set_xticklabels(keys, fontsize=8)
            ax.axhline(thr, color="#999", ls="--", lw=0.8)
            ax.set(title=DIAL_LABEL.get(d, d), ylim=(0, 1.02))
            _style(ax)
        for n in range(len(dials), nrows * cols):
            axes[n // cols][n % cols].axis("off")
        axes[0][0].legend(frameon=False, fontsize=7)
        fig.suptitle("Turning one dial at a time (all else fixed at level 2); bands are 95% intervals")
        _save(fig, out_dir, "dial_sweeps.png", made)

    # 4. accuracy vs the text height the model actually sees
    fruns = {k: s for k, s in runs.items() if s.get("by_effective_font") and is_model_run(k)}
    if fruns:
        fig, ax = plt.subplots(figsize=(7.5, 4.4))
        order = ["0-4", "4-6", "6-8", "8-10", "10-12", "12-16", "16+"]
        for k, s in fruns.items():
            bins = [b for b in order if b in s["by_effective_font"] and s["by_effective_font"][b]["n"] >= 10]
            if not bins:
                continue
            pts = [(s["by_effective_font"][b]["accuracy"], s["by_effective_font"][b]["ci"]) for b in bins]
            ax.errorbar([order.index(b) for b in bins], [p[0] for p in pts], yerr=_ci_err(pts), marker="o",
                        capsize=3, color=color[k], label=run_label(k), lw=2)
        ax.set_xticks(range(len(order)))
        ax.set_xticklabels(order)
        ax.axhline(thr, color="#999", ls="--", lw=1)
        ax.set(xlabel="Tag text height after the API resizes the image (px; bins with ≥10 tasks)",
               ylabel="Accuracy (95% interval)", ylim=(0, 1.02), title="Accuracy vs text size the model actually sees")
        ax.legend(frameon=False, fontsize=8)
        _style(ax)
        _save(fig, out_dir, "accuracy_by_effective_font.png", made)

    # 5. calibration: stated confidence is flat, token probability is not
    cruns = {k: s for k, s in runs.items() if s.get("token_reliability")}
    if cruns:
        fig, ax = plt.subplots(figsize=(5.6, 5))
        ax.plot([0, 1], [0, 1], color="#bbb", ls="--", lw=1, label="perfect calibration")
        for k, s in cruns.items():
            rel = [b for b in s["token_reliability"] if b["n"] >= 5]
            ax.plot([b["conf"] for b in rel], [b["accuracy"] for b in rel], marker="o", color=color[k],
                    label=f"{run_label(k)} (token prob.)", lw=2)
            if s.get("stated_conf_at_max") and s.get("accuracy") is not None:
                ax.scatter([1.0], [s["accuracy"]], marker="x", s=70, color=color[k])
        ax.set(xlabel="Confidence", ylabel="Accuracy", xlim=(0, 1.02), ylim=(0, 1.02),
               title="Calibration (x = stated confidence, always 1.0)")
        ax.legend(frameon=False, fontsize=7, loc="upper left")
        _style(ax)
        _save(fig, out_dir, "calibration.png", made)
    return made


def markdown(report: dict) -> str:
    runs = report["runs"]
    f = lambda v: "-" if v is None else (f"{v:.0%}" if isinstance(v, float) else str(v))
    ci = lambda c: "" if not c else f" ({c[0]:.0%}–{c[1]:.0%})"
    L = ["# P&ID Visual Task Factory: evaluation report", "",
         "Accuracy is shown with its 95% Wilson interval. Where intervals overlap, the difference "
         "may be noise.", ""]
    L.append("| Run | Tasks | Accuracy (95% CI) | Risk-weighted | Partial | Grounded | Hallucination (absent items) | Twin consistency |")
    L.append("|---|---|---|---|---|---|---|---|")
    for k, s in runs.items():
        L.append(f"| {run_label(k)} | {s['n']} | {f(s['accuracy'])}{ci(s.get('accuracy_ci'))} | {f(s['risk_weighted_accuracy'])} | "
                 f"{f(s['partial_credit'])} | {f(s['grounded_accuracy'])} | {f(s['hallucination_rate'])} | {f(s['twin_consistency'])} |")
    if report.get("vision_gain"):
        L += ["", "## Vision gain (accuracy with the drawing minus accuracy without it)", ""]
        for m, g in report["vision_gain"].items():
            L.append(f"- **{run_label(m + '__image')}**: {g['overall']:+.0%} overall" if g["overall"] is not None else f"- {m}: -")

    model_runs = {k: s for k, s in runs.items() if is_model_run(k) and k.endswith("__image")}
    if model_runs:
        L += ["", "## Confidence", "",
              "Stated confidence is what the model writes in its reply. Token probability is the "
              "probability it gave to the tokens of its answer. AUROC is the chance that a random right "
              "answer gets more confidence than a random wrong one (0.5 means no signal).", "",
              "| Run | Stated conf. = 1.0 | Stated: confident & wrong | Token prob.: AUROC | Token prob.: ECE | Token prob. ≥ 0.8 & wrong |",
              "|---|---|---|---|---|---|"]
        for k, s in model_runs.items():
            L.append(f"| {run_label(k)} | {f(s.get('stated_conf_at_max'))} | {f(s['confident_wrong_rate'])} | "
                     f"{'-' if s.get('token_auroc') is None else s['token_auroc']} | "
                     f"{'-' if s.get('token_ece') is None else s['token_ece']} | {f(s.get('token_confident_wrong_rate'))} |")
        flat = [k for k, s in model_runs.items() if (s.get("stated_conf_at_max") or 0) >= 0.99]
        if flat:
            L += ["", f"**Finding:** stated confidence was 1.0 on at least 99% of answers for "
                  f"{', '.join(run_label(k) for k in flat)}, so stated confidence carries no information "
                  "and a calibration score built on it is meaningless. Use token probability instead."]

        L += ["", "## Answer habits", "",
              "| Run | Says \"no\" | Truth is \"no\" | Yes/no bias | Wrong kind of item | Invented tag |",
              "|---|---|---|---|---|---|"]
        for k, s in model_runs.items():
            yn = s.get("yesno") or {}
            bias = "-" if yn.get("bias") is None else f"{yn['bias']:+.0%}"
            L.append(f"| {run_label(k)} | {f(yn.get('said_no'))} | {f(yn.get('true_no'))} | {bias} | "
                     f"{f(s.get('wrong_kind_rate'))} | {f(s.get('invented_tag_rate'))} |")
        L += ["", "Wrong kind: a tag answer that names an item of the wrong class, such as a valve or an "
              "instrument when equipment was asked for. Invented tag: a tag that is not on the drawing."]

        fr = {k: s for k, s in model_runs.items() if s.get("by_effective_font")}
        if fr:
            L += ["", "## Accuracy by text size the model actually sees", "",
                  "The API shrinks large images before the model sees them (high detail: short side to "
                  "768 px). These bins use the tag text height after that resizing.", "",
                  "| Run | " + " | ".join(["0-4", "4-6", "6-8", "8-10", "10-12", "12-16", "16+"]) + " px |",
                  "|---|" + "---|" * 7]
            for k, s in fr.items():
                cells = []
                for b in ["0-4", "4-6", "6-8", "8-10", "10-12", "12-16", "16+"]:
                    v = s["by_effective_font"].get(b)
                    cells.append("-" if not v else f"{f(v['accuracy'])} (n={v['n']})")
                L.append(f"| {run_label(k)} | " + " | ".join(cells) + " |")

    envs = {k: s for k, s in runs.items() if k.endswith("__image") and s["trust_envelope"]["max_safe_level"] is not None}
    if envs:
        L += ["", "## Trust envelope (highest difficulty level still above threshold)", ""]
    for k, s in envs.items():
        env = s["trust_envelope"]
        L.append(f"**{run_label(k)}** (threshold {env['threshold']:.0%}): " +
                 ", ".join(f"{FAMILY_LABEL.get(fam, fam)} ≤ L{lv}" for fam, lv in env["max_safe_level"].items()))
        L.append("")

    sweeps = {k: s for k, s in runs.items() if k.endswith("__image") and s.get("by_sweep")}
    if sweeps:
        L += ["", "## One-dial sweeps (accuracy, 95% interval, tasks per point)", ""]
        dials = sorted({d for s in sweeps.values() for d in s["by_sweep"]})
        for d in dials:
            L += [f"**{DIAL_LABEL.get(d, d)}**", ""]
            vals = list(next(s["by_sweep"][d] for s in sweeps.values() if d in s["by_sweep"]))
            L.append("| Run | " + " | ".join(vals) + " |")
            L.append("|---|" + "---|" * len(vals))
            for k, s in sweeps.items():
                row = s["by_sweep"].get(d)
                if row:
                    L.append(f"| {run_label(k)} | " + " | ".join(
                        "-" if v not in row else f"{f(row[v]['accuracy'])}{ci(row[v].get('ci'))} n={row[v]['n']}" for v in vals) + " |")
            L.append("")
    return "\n".join(L)
