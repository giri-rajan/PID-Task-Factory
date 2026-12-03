"""Turn a scored report into charts and a Markdown summary."""
from __future__ import annotations

import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

FAMILY_LABEL = {
    "count": "Counting", "tag_lookup": "Tag reading", "line_connected": "Line connectivity",
    "flow_path": "Flow path", "next_equipment": "Next equipment", "loop_measured": "Control loop",
    "isolation": "Isolation (safety)", "absent": "Absent item (honesty)",
}
PALETTE = ["#2563eb", "#ea580c", "#16a34a", "#9333ea", "#dc2626", "#0891b2", "#a16207", "#475569"]


def _image_runs(report):
    return {k[: -len("__image")]: v for k, v in report["runs"].items() if k.endswith("__image")}


def charts(report: dict, out_dir: str) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    runs = _image_runs(report)
    made = []
    if not runs:
        return made
    # 1. accuracy vs difficulty level
    fig, ax = plt.subplots(figsize=(7, 4.2))
    for i, (m, s) in enumerate(runs.items()):
        lv = sorted(s["by_level"], key=int)
        if lv:
            ax.plot([int(x) for x in lv], [s["by_level"][x]["accuracy"] for x in lv], marker="o",
                    color=PALETTE[i % len(PALETTE)], label=m, lw=2)
    ax.axhline(report.get("threshold", 0.8), color="#999", ls="--", lw=1)
    ax.set(xlabel="Difficulty level", ylabel="Accuracy", ylim=(0, 1.02), title="Accuracy vs sheet difficulty")
    ax.set_xticks([1, 2, 3, 4, 5])
    ax.legend(frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    p = os.path.join(out_dir, "accuracy_by_level.png"); fig.tight_layout(); fig.savefig(p, dpi=150); plt.close(fig)
    made.append(p)
    # 2. family breakdown
    fams = sorted({f for s in runs.values() for f in s["by_family"]})
    fig, ax = plt.subplots(figsize=(8, 4.2))
    w = 0.8 / max(1, len(runs))
    for i, (m, s) in enumerate(runs.items()):
        xs = [j + i * w for j in range(len(fams))]
        ax.bar(xs, [s["by_family"].get(f, {}).get("accuracy") or 0 for f in fams], width=w,
               color=PALETTE[i % len(PALETTE)], label=m)
    ax.set_xticks([j + w * (len(runs) - 1) / 2 for j in range(len(fams))])
    ax.set_xticklabels([FAMILY_LABEL.get(f, f) for f in fams], rotation=30, ha="right", fontsize=8)
    ax.set(ylabel="Accuracy", ylim=(0, 1.02), title="Accuracy by task family")
    ax.legend(frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    p = os.path.join(out_dir, "accuracy_by_family.png"); fig.tight_layout(); fig.savefig(p, dpi=150); plt.close(fig)
    made.append(p)
    # 3. one-dial sweeps
    dials = sorted({d for s in runs.values() for d in s["by_sweep"]})
    if dials:
        cols = 3
        rows = (len(dials) + cols - 1) // cols
        fig, axes = plt.subplots(rows, cols, figsize=(11, 3.2 * rows), squeeze=False)
        for k, d in enumerate(dials):
            ax = axes[k // cols][k % cols]
            for i, (m, s) in enumerate(runs.items()):
                vals = s["by_sweep"].get(d, {})
                keys = list(vals)
                ax.plot(range(len(keys)), [vals[x]["accuracy"] for x in keys], marker="o",
                        color=PALETTE[i % len(PALETTE)], label=m, lw=2)
                ax.set_xticks(range(len(keys)))
                ax.set_xticklabels(keys, fontsize=8)
            ax.set(title=d, ylim=(0, 1.02))
            ax.spines[["top", "right"]].set_visible(False)
        for k in range(len(dials), rows * cols):
            axes[k // cols][k % cols].axis("off")
        axes[0][0].legend(frameon=False, fontsize=7)
        fig.suptitle("Turning one dial at a time (all else fixed at level 2)")
        p = os.path.join(out_dir, "dial_sweeps.png"); fig.tight_layout(); fig.savefig(p, dpi=150); plt.close(fig)
        made.append(p)
    return made


def markdown(report: dict) -> str:
    runs = report["runs"]
    L = ["# P&ID Visual Task Factory: evaluation report", ""]
    L.append("| Run | Tasks | Accuracy | Risk-weighted | Partial | Grounded | Hallucination (absent items) | Confident & wrong | ECE | Twin consistency |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    f = lambda v: "-" if v is None else (f"{v:.0%}" if isinstance(v, float) else str(v))
    for k, s in runs.items():
        L.append(f"| {k} | {s['n']} | {f(s['accuracy'])} | {f(s['risk_weighted_accuracy'])} | {f(s['partial_credit'])} | "
                 f"{f(s['grounded_accuracy'])} | {f(s['hallucination_rate'])} | {f(s['confident_wrong_rate'])} | "
                 f"{'-' if s['ece'] is None else s['ece']} | {f(s['twin_consistency'])} |")
    if report.get("vision_gain"):
        L += ["", "## Vision gain (accuracy with the drawing minus accuracy without it)", ""]
        for m, g in report["vision_gain"].items():
            L.append(f"- **{m}**: {g['overall']:+.0%} overall" if g["overall"] is not None else f"- {m}: -")
    envs = {k: s for k, s in runs.items() if k.endswith("__image") and s["trust_envelope"]["max_safe_level"] is not None}
    if envs:
        L += ["", "## Trust envelope (highest difficulty level still above threshold)", ""]
    for k, s in envs.items():
        env = s["trust_envelope"]
        L.append(f"**{k[:-7]}** (threshold {env['threshold']:.0%}): " +
                 ", ".join(f"{FAMILY_LABEL.get(fam, fam)} ≤ L{lv}" for fam, lv in env["max_safe_level"].items()))
        L.append("")
    return "\n".join(L)
