"""Spoken forms of the benchmark questions. Tags stay in English letters and are read the
way operators say them: letter names, then the number either digit by digit or as a
whole number in the speaker's language ("P nooru onnu", "P ek sau ek", "P one-oh-one")."""
from __future__ import annotations

import random
import re

VARIANTS = ["en", "ta", "hi", "ta-en", "hi-en"]     # ta-en = Tanglish, hi-en = Hinglish
TTS_LANG = {"en": "en", "ta": "ta", "hi": "hi", "ta-en": "ta", "hi-en": "hi"}

EN_DIG = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
TA_DIG = ["பூஜ்யம்", "ஒன்று", "ரெண்டு", "மூணு", "நாலு", "அஞ்சு", "ஆறு", "ஏழு", "எட்டு", "ஒன்பது"]
TA_ROM = ["poojyam", "onnu", "rendu", "moonu", "naalu", "anju", "aaru", "ezhu", "ettu", "onbadhu"]
HI_DIG = ["शून्य", "एक", "दो", "तीन", "चार", "पांच", "छह", "सात", "आठ", "नौ"]
HI_ROM = ["shunya", "ek", "do", "teen", "chaar", "paanch", "chhe", "saat", "aath", "nau"]
TA_HUNDREDS = {1: "நூற்று", 2: "இருநூற்று", 3: "முந்நூற்று", 4: "நானூற்று", 5: "ஐநூற்று", 6: "அறுநூற்று"}
TA_HUNDREDS_ROM = {1: "nooru", 2: "irunooru", 3: "munnooru", 4: "naanooru", 5: "ainooru", 6: "aranooru"}
HI_TENS = {10: "das", 11: "gyarah", 12: "barah", 13: "terah", 14: "chaudah", 15: "pandrah", 16: "solah",
           17: "satrah", 18: "atharah", 19: "unnis", 20: "bees", 30: "tees", 40: "chalis", 50: "pachas"}


def speak_tag(tag: str, variant: str, rng: random.Random) -> str:
    """'HV-401' -> a spoken form in the variant. Letters always in English."""
    m = re.match(r"([A-Z]+)-?(\d+)", tag or "")
    if not m:
        return tag
    letters = " ".join(m.group(1))
    num = m.group(2)
    style = rng.choice(["digits", "whole"])
    if variant == "en" or style == "digits" and variant in ("ta-en", "hi-en"):
        if rng.random() < 0.3 and len(num) == 3 and num[1] == "0":
            words = [EN_DIG[int(num[0])], "oh", EN_DIG[int(num[2])]]          # "one oh one"
        else:
            words = [EN_DIG[int(d)] for d in num]
        return f"{letters} {' '.join(words)}"
    if variant in ("ta", "ta-en"):
        dig, hund = (TA_DIG, TA_HUNDREDS) if variant == "ta" else (TA_ROM, TA_HUNDREDS_ROM)
        n = int(num)
        if style == "whole" and len(num) == 3 and n // 100 in hund and n % 100 < 10:
            return f"{letters} {hund[n // 100]} {dig[n % 10]}" if n % 100 else f"{letters} {hund[n // 100]}"
        return f"{letters} {' '.join(dig[int(d)] for d in num)}"
    if variant in ("hi", "hi-en"):
        dig = HI_DIG if variant == "hi" else HI_ROM
        n = int(num)
        if style == "whole" and len(num) == 3 and variant == "hi-en" and (n % 100 < 10 or n % 100 in HI_TENS):
            rest = n % 100
            tail = "" if rest == 0 else (HI_ROM[rest] if rest < 10 else HI_TENS[rest])
            return f"{letters} {HI_ROM[n // 100]} sau {tail}".strip()
        return f"{letters} {' '.join(dig[int(d)] for d in num)}"
    return tag


# {a}, {b}: spoken tags. Families whose tasks carry the tags we need.
TEMPLATES = {
    "flow_path": {
        "en": ["Can fluid flow from {a} to {b}?", "Does {a} feed {b}, following the flow arrows?"],
        "ta": ["{a} லிருந்து {b} க்கு flow போகுமா?", "{a} இலிருந்து {b} வரை திரவம் போக முடியுமா?"],
        "hi": ["क्या {a} से {b} तक flow जा सकता है?", "{a} से {b} तक पानी पहुंचेगा क्या?"],
        "ta-en": ["{a} la irundhu {b} ku flow pogumaa?", "{a} to {b} flow irukka?"],
        "hi-en": ["{a} se {b} tak flow jaayega kya?", "kya {a} se {b} ko feed hota hai?"],
    },
    "isolation": {
        "en": ["Which hand valves do I close to isolate {a}?", "I need to isolate {a} for maintenance. Which valves?"],
        "ta": ["{a} ஐ isolate பண்ண எந்த valves மூடணும்?", "{a} maintenance க்கு isolate செய்யணும், எந்த valve?"],
        "hi": ["{a} को isolate करने के लिए कौन से valve बंद करने हैं?", "{a} की maintenance है, कौन से valve बंद करूं?"],
        "ta-en": ["{a} isolate pannanum, endha valves close pannanum?", "{a} ku isolation venum, valves sollu"],
        "hi-en": ["{a} isolate karna hai, kaun se valves band karne hain?", "{a} ke liye isolation valves batao"],
    },
    "next_equipment": {
        "en": ["Downstream of {a}, which equipment does the flow reach first?"],
        "ta": ["{a} க்கு அடுத்து flow முதல்ல எந்த equipment க்கு போகும்?"],
        "hi": ["{a} के बाद flow सबसे पहले किस equipment तक जाता है?"],
        "ta-en": ["{a} ku apram first endha equipment ku flow pogum?"],
        "hi-en": ["{a} ke baad flow pehle kis equipment pe jaata hai?"],
    },
    "loop_measured": {
        "en": ["Where does controller {a} get its measurement from?"],
        "ta": ["{a} controller எந்த equipment ல இருந்து measurement எடுக்குது?"],
        "hi": ["{a} controller का measurement किस equipment से आता है?"],
        "ta-en": ["{a} controller endha equipment la irundhu measure pannudhu?"],
        "hi-en": ["{a} controller ka measurement kahan se aata hai?"],
    },
}
FILLERS = {"en": ["um", "uh", "so"], "ta": ["அது வந்து", "அப்புறம்"], "hi": ["मतलब", "वो"],
           "ta-en": ["adhu vandhu", "apram"], "hi-en": ["matlab", "woh"]}
CORRECTION = {"en": "no, sorry, {b}", "ta": "இல்ல, {b}", "hi": "नहीं, {b}", "ta-en": "illa, {b}", "hi-en": "nahi, {b}"}


def task_tags(task: dict) -> tuple[str | None, str | None]:
    f = task["family"]
    if f == "flow_path":
        return task.get("src"), task.get("dst")
    if f == "isolation":
        return task.get("target"), None
    if task.get("phantom"):
        return task["phantom"], None
    if f in ("next_equipment", "loop_measured"):
        ev = [e for e in task.get("evidence") or [] if not e.startswith(("FROM", "TO"))]
        return (ev[0] if ev else None), None
    return None, None


def spoken_items(task: dict, rng: random.Random, variants=VARIANTS) -> list[dict]:
    """One spoken item per variant for a task; None for families without a spoken template."""
    fam = task["family"]
    if fam == "absent":            # a question about a tag that is not on the drawing
        fam = "loop_measured" if task.get("subtype") == "phantom_controller" else "next_equipment"
    tmpl = TEMPLATES.get(fam)
    a, b = task_tags(task)
    if not tmpl or not a:
        return []
    out = []
    for v in variants:
        sa, sb = speak_tag(a, v, rng), (speak_tag(b, v, rng) if b else "")
        text = rng.choice(tmpl[v]).format(a=sa, b=sb)
        out.append({"spoken_tag": sa, "task_id": task["id"], "family": task["family"], "level": task.get("level"),
                    "sheet_id": task["sheet_id"], "variant": v, "language": TTS_LANG[v],
                    "text": text, "tags": [t for t in (a, b) if t], "source": "template",
                    "review": "pending" if v in ("ta", "hi", "ta-en", "hi-en") else "n/a"})
    return out


def paraphrase_with_flash(item: dict, n: int = 2) -> list[dict]:
    """More natural code-mixed variants from Gemini Flash. Tags must survive unchanged;
    every Flash item is marked for bilingual review before it counts."""
    from saathi.gemini import generate_json
    schema = {"type": "object", "properties": {"variants": {"type": "array", "items": {"type": "string"}}},
              "required": ["variants"]}
    prompt = (f"Rewrite this plant operator's spoken question {n} ways, as a {item['variant']} speaker would "
              "say it on a noisy plant floor. Keep every equipment tag exactly as written (letter names and "
              f"number words). Same meaning, same tags.\n\nQuestion: {item['text']}")
    res = generate_json(prompt, schema, temperature=0.9)
    keep = []
    for t in res.get("variants", [])[:n]:
        keep.append(dict(item, text=t, source="flash_paraphrase", review="pending"))
    return keep
