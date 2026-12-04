"""Difficulty dials.

Every visual or structural factor that can make a P&ID harder to read is a named dial.
A `Dials` object fully describes how a sheet is built and drawn, so (seed, dials) is a
complete, reproducible specification of one image and its answer key.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, replace


@dataclass(frozen=True)
class Dials:
    # --- structure (what is on the sheet) ---
    rows: int = 3                 # parallel process lines on the sheet
    max_equipment_per_row: int = 2
    control_station_prob: float = 0.6   # chance an equipment item gets a control valve station
    transfer_lines: int = 2       # vertical cross-connections between rows (create pipe crossings)
    gauge_prob: float = 0.5       # local pressure gauges on pump discharge (visual clutter)
    drain_prob: float = 0.0       # casing drain valves (DV-6xx) on pumps; 0 keeps generator 0.2 sheets unchanged
    # --- drawing (how it looks) ---
    tag_font_px: int = 15         # tag text height at native resolution
    crossing_style: str = "hop"   # "hop" (standard jump-over) or "plain" (lines simply cross)
    resolution: float = 1.0       # output px per sheet unit (simulates scan DPI)
    noise: float = 0.0            # 0 = clean CAD export, 1 = poor photocopy scan
    rotation_deg: float = 0.0     # skew of a badly fed scan

    def to_dict(self) -> dict:
        return asdict(self)

    def with_(self, **kw) -> "Dials":
        return replace(self, **kw)


# Five overall difficulty levels (used for the "trust envelope").
LEVELS: dict[int, Dials] = {
    1: Dials(rows=2, transfer_lines=0, gauge_prob=0.2, tag_font_px=18, resolution=1.0),
    2: Dials(rows=3, transfer_lines=1, gauge_prob=0.4, tag_font_px=16, resolution=0.9),
    3: Dials(rows=4, transfer_lines=2, gauge_prob=0.5, tag_font_px=14, resolution=0.8,
             noise=0.25),
    4: Dials(rows=5, transfer_lines=4, gauge_prob=0.6, tag_font_px=12, resolution=0.8,
             crossing_style="plain", noise=0.5, rotation_deg=0.8),
    5: Dials(rows=6, transfer_lines=6, gauge_prob=0.7, tag_font_px=11, resolution=0.75,
             crossing_style="plain", noise=0.7, rotation_deg=1.5),
}

# One-factor-at-a-time sweeps: hold level 2 fixed and turn a single dial.
# These produce the "where does the model break" curves.
SWEEPS: dict[str, list] = {
    "rows": [2, 3, 4, 5, 6],
    "transfer_lines": [0, 1, 2, 4, 6],
    "tag_font_px": [18, 15, 12, 10, 8],
    "resolution": [1.0, 0.8, 0.6, 0.45, 0.35],
    "noise": [0.0, 0.25, 0.5, 0.75, 1.0],
    "rotation_deg": [0.0, 0.5, 1.0, 2.0, 3.0],
    "crossing_style": ["hop", "plain"],
}
SWEEP_BASE = LEVELS[2]
