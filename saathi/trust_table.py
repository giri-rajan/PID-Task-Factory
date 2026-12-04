"""The trust table file the Trust gate reads. Writers merge their cells in; every cell
says where it came from, and synthetic (simulated or TTS-generated) evidence is marked."""
from __future__ import annotations

import json
import os
import time


def merge_cells(path: str, cells: dict, simulated: bool | None = None) -> dict:
    table = {"cells": {}}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            table = json.load(f)
    table["cells"].update(cells)
    if simulated is not None:
        table["simulated"] = simulated
    table["updated"] = time.strftime("%Y-%m-%d %H:%M")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(table, f, indent=1)
    return table
