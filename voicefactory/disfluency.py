"""Speech the way it happens on the floor: fillers, false starts, and mid-question
corrections where the operator names the wrong tag and then fixes it. A correction item's
expected answer is still the task's (corrected) tag; scoring checks Saathi used the fix."""
from __future__ import annotations

import random

from .templates import CORRECTION, FILLERS, speak_tag


def add_filler(item: dict, rng: random.Random) -> dict:
    """A hesitation just before the tag, where people search for it ("isolate, um, P one oh one")."""
    f = rng.choice(FILLERS[item["variant"]])
    tag = item.get("spoken_tag")
    text = item["text"].replace(tag, f"{f}, {tag}", 1) if tag and tag in item["text"] else f"{f}, {item['text']}"
    return dict(item, text=text, disfluency="filler")


def false_start(item: dict, rng: random.Random) -> dict:
    words = item["text"].split()
    head = " ".join(words[:max(1, len(words) // 3)])
    return dict(item, text=f"{head}... {item['text']}", disfluency="false_start")


def correction(item: dict, rng: random.Random, near_tags: list[str]) -> dict | None:
    """'Isolate P-102, no sorry, P-101': the wrong tag first, then the right one."""
    right = item["tags"][0]
    wrong = [t for t in near_tags if t != right and t.split("-")[0] == right.split("-")[0]]
    if not wrong:
        return None
    w = rng.choice(wrong)
    spoken_r = item.get("spoken_tag") or speak_tag(right, item["variant"], rng)
    if spoken_r not in item["text"]:
        return None
    fix = CORRECTION[item["variant"]].format(b=spoken_r)
    text = item["text"].replace(spoken_r, f"{speak_tag(w, item['variant'], rng)}, {fix}", 1)
    return dict(item, text=text, disfluency="correction", wrong_tag=w)


def barge_in(item: dict, after_ms: int = 1200) -> dict:
    """Runner starts talking `after_ms` into Saathi's answer; we measure time to silence."""
    return dict(item, disfluency="barge_in", barge_in_after_ms=after_ms)


def variants(item: dict, rng: random.Random, near_tags: list[str]) -> list[dict]:
    out = [dict(item, disfluency="none"), add_filler(item, rng), false_start(item, rng), barge_in(item)]
    c = correction(item, rng, near_tags)
    if c:
        out.append(c)
    return out
