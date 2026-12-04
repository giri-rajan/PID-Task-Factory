"""Spoken tag normalisation across English, Tamil, Hindi and code-mixed speech.

The Live model's transcript of "pee nooru onnu", "P ek sau ek", "பி நூற்று ஒன்று",
"पी एक सौ एक" or "P one-oh-one" all become P-101. The result is a ranked list of
candidates from the drawing register with scores, so a near miss becomes a question
("P-101 or P-110?") instead of a guess.
"""
from __future__ import annotations

import re
import unicodedata

from pidfactory.score import norm_tag

# ---------------------------------------------------------------- letters
LETTER_WORDS = {
    # English letter names as transcribed
    "a": "A", "ay": "A", "bee": "B", "be": "B", "see": "C", "cee": "C", "dee": "D", "ee": "E",
    "e": "E", "ef": "F", "eff": "F", "gee": "G", "aitch": "H", "haitch": "H", "eych": "H",
    "i": "I", "eye": "I", "jay": "J", "kay": "K", "el": "L", "ell": "L", "em": "M", "en": "N",
    "oh": None, "o": None, "pee": "P", "pi": "P", "p": "P", "cue": "Q", "queue": "Q", "ar": "R",
    "are": "R", "ess": "S", "es": "S", "tee": "T", "tea": "T", "you": "U", "vee": "V", "ve": "V",
    "double-u": "W", "ex": "X", "why": "Y", "zed": "Z", "zee": "Z",
    # Tamil script letter names
    "ஏ": "A", "பி": "P", "பீ": "P", "சி": "C", "டி": "D", "டீ": "D", "இ": "E", "ஈ": "E",
    "எப்": "F", "எஃப்": "F", "ஜி": "G", "ஹெச்": "H", "எச்": "H", "ஐ": "I", "கே": "K",
    "எல்": "L", "எம்": "M", "என்": "N", "ஆர்": "R", "எஸ்": "S", "டி.": "T", "வி": "V", "வீ": "V",
    "டீ.": "T",
    # Devanagari letter names
    "ए": "A", "पी": "P", "सी": "C", "डी": "D", "ई": "E", "एफ": "F", "जी": "G", "एच": "H",
    "आई": "I", "के": "K", "एल": "L", "एम": "M", "एन": "N", "आर": "R", "एस": "S", "टी": "T",
    "वी": "V",
}
# Tamil "டி" is used for both D and T in speech; tags starting with T (tanks, TT, TIC) are
# common, so 'டி' maps to D and the candidate ranking also tries T (see AMBIGUOUS_LETTERS).
AMBIGUOUS_LETTERS = {"D": "T", "T": "D", "B": "P", "P": "B", "V": "B", "F": "S", "M": "N", "N": "M"}

# ---------------------------------------------------------------- numbers
DIGITS = {
    # English
    "zero": 0, "oh": 0, "o": 0, "nought": 0, "one": 1, "won": 1, "two": 2, "to": 2, "too": 2,
    "three": 3, "four": 4, "for": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "ate": 8,
    "nine": 9,
    # Tamil (romanised and script)
    "poojyam": 0, "pujyam": 0, "saibar": 0, "onnu": 1, "ondru": 1, "onru": 1, "rendu": 2,
    "irandu": 2, "moonu": 3, "munu": 3, "moondru": 3, "naalu": 4, "nalu": 4, "naangu": 4,
    "anju": 5, "ainthu": 5, "aaru": 6, "aru": 6, "ezhu": 7, "elu": 7, "ettu": 8, "onbadhu": 9,
    "onpathu": 9, "ombodhu": 9,
    "பூஜ்யம்": 0, "சைபர்": 0, "ஒன்று": 1, "ஒண்ணு": 1, "ரெண்டு": 2, "இரண்டு": 2, "மூணு": 3,
    "மூன்று": 3, "நாலு": 4, "நான்கு": 4, "அஞ்சு": 5, "ஐந்து": 5, "ஆறு": 6, "ஏழு": 7, "எட்டு": 8,
    "ஒன்பது": 9,
    # Hindi (romanised and Devanagari)
    "shunya": 0, "shoonya": 0, "ek": 1, "do": 2, "teen": 3, "tin": 3, "char": 4, "chaar": 4,
    "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6, "che": 6, "saat": 7, "sat": 7, "aath": 8,
    "aat": 8, "nau": 9, "no": 9,
    "शून्य": 0, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6,
    "सात": 7, "आठ": 8, "नौ": 9,
}
TEENS_TENS = {
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "pathu": 10, "padhu": 10, "பத்து": 10, "இருபது": 20, "irubadhu": 20, "முப்பது": 30,
    "muppadhu": 30, "நாற்பது": 40, "naarpadhu": 40, "ஐம்பது": 50, "aimbadhu": 50,
    "das": 10, "दस": 10, "gyarah": 11, "ग्यारह": 11, "barah": 12, "बारह": 12, "terah": 13,
    "तेरह": 13, "chaudah": 14, "चौदह": 14, "pandrah": 15, "पंद्रह": 15, "solah": 16, "सोलह": 16,
    "satrah": 17, "सत्रह": 17, "atharah": 18, "अठारह": 18, "unnis": 19, "उन्नीस": 19,
    "bees": 20, "बीस": 20, "tees": 30, "तीस": 30, "chalis": 40, "चालीस": 40, "pachas": 50,
    "पचास": 50,
}
HUNDREDS = {
    "hundred": 100, "sau": 100, "सौ": 100, "nooru": 100, "nootru": 100, "நூறு": 100,
    "நூற்று": 100, "irunooru": 200, "இருநூறு": 200, "இருநூற்று": 200, "munnooru": 300,
    "முந்நூறு": 300, "முந்நூற்று": 300, "naanooru": 400, "நானூறு": 400, "நானூற்று": 400,
    "ainooru": 500, "ஐநூறு": 500, "ஐநூற்று": 500, "aranooru": 600, "அறுநூறு": 600,
    "அறுநூற்று": 600,
}
FILLER = {"and", "um", "uh", "tag", "number", "valve", "pump", "the", "aur", "और", "-", "dash",
          "hyphen", "maybe", "like"}
NATIVE_DIGITS = str.maketrans("௦௧௨௩௪௫௬௭௮௯०१२३४५६७८९", "01234567890123456789")


def _tokens(text: str) -> list[str]:
    t = unicodedata.normalize("NFC", text).translate(NATIVE_DIGITS).lower()
    t = re.sub(r"([a-z])(\d)", r"\1 \2", t)      # p101 -> p 101
    t = re.sub(r"(\d)([a-z])", r"\1 \2", t)
    return [w for w in re.split(r"[\s,.\-–—_/]+", t) if w]


def _number(words: list[str]) -> str | None:
    """Digits from spoken number words. 'one oh one' -> '101' (digit by digit),
    'ek sau ek' / 'nooru onnu' / 'one hundred and one' -> '101' (as a quantity)."""
    if not words:
        return None
    if all(w.isdigit() for w in words):
        return "".join(words)
    if any(w in HUNDREDS for w in words):
        total, cur = 0, 0
        for w in words:
            if w.isdigit():
                cur += int(w)
            elif w in DIGITS:
                cur += DIGITS[w]
            elif w in TEENS_TENS:
                cur += TEENS_TENS[w]
            elif w in HUNDREDS:
                mul = HUNDREDS[w]
                total += (cur or 1) * 100 if mul == 100 else mul   # 'irunooru' already means 200
                cur = 0
            else:
                return None
        return str(total + cur)
    out = ""
    i = 0
    while i < len(words):
        w = words[i]
        if w.isdigit():
            out += w
        elif w in ("double", "டபுள்", "डबल") and i + 1 < len(words) and words[i + 1] in DIGITS:
            out += str(DIGITS[words[i + 1]]) * 2
            i += 1
        elif w in TEENS_TENS:
            v = TEENS_TENS[w]
            if v >= 20 and i + 1 < len(words) and words[i + 1] in DIGITS and DIGITS[words[i + 1]] > 0:
                v += DIGITS[words[i + 1]]
                i += 1
            out += str(v)
        elif w in DIGITS:
            out += str(DIGITS[w])
        else:
            return None
        i += 1
    return out or None


def spoken_to_tag(text: str) -> str | None:
    """Best single reading of a spoken tag, or None if it does not look like a tag."""
    direct = re.search(r"\b([A-Za-z]{1,4})\s*-?\s*(\d{2,4})\b", text)
    if direct:
        return norm_tag(f"{direct.group(1)}-{direct.group(2)}")
    words = [w for w in _tokens(text) if w not in FILLER]
    letters, rest = "", []
    for i, w in enumerate(words):
        if w in LETTER_WORDS and LETTER_WORDS[w] and not rest:
            letters += LETTER_WORDS[w]
        elif re.fullmatch(r"[a-z]{1,4}", w) and not rest and w not in DIGITS and w not in TEENS_TENS \
                and w not in HUNDREDS:
            letters += w.upper()
        else:
            rest = words[i:]
            break
    num = _number(rest)
    if not letters or not num:
        return None
    return f"{letters}-{num}"


def _digit_distance(a: str, b: str) -> int:
    """Levenshtein distance with adjacent transposition counted as one edit."""
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            c = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + c)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def score_against(heard: str, known: str) -> float:
    """1.0 exact; prefix-letter confusions and one-digit slips score lower."""
    if heard == known:
        return 1.0
    hp, _, hn = heard.partition("-")
    kp, _, kn = known.partition("-")
    if not (hn and kn):
        return 0.0
    if hp == kp:
        pre = 1.0
    elif len(hp) == len(kp) and all(a == b or AMBIGUOUS_LETTERS.get(a) == b for a, b in zip(hp, kp)):
        pre = 0.75
    else:
        return 0.0
    dist = _digit_distance(hn, kn)
    num = {0: 1.0, 1: 0.6, 2: 0.25}.get(dist, 0.0)
    return round(pre * num, 3)


def parse_tag(text: str, known_tags: list[str], asr_confidence: float | None = None, top: int = 3) -> dict:
    """Ranked tag candidates for a spoken phrase.

    Returns {heard, candidates:[{tag, score}], accept: tag|None, needs_confirmation: bool}.
    `accept` is set only when the best match is clear (score >= TAG_ACCEPT, a margin over the
    runner-up) and the speech recogniser was not unsure."""
    from .. import config
    heard = spoken_to_tag(text)
    cands = []
    if heard:
        for t in set(known_tags):
            s = score_against(heard, norm_tag(t))
            if s > 0:
                cands.append({"tag": t, "score": s})
    cands.sort(key=lambda c: (-c["score"], c["tag"]))
    cands = cands[:top]
    best = cands[0]["score"] if cands else 0.0
    second = cands[1]["score"] if len(cands) > 1 else 0.0
    clear = best >= config.TAG_ACCEPT and best - second >= config.TAG_MARGIN
    unsure_asr = asr_confidence is not None and asr_confidence < 0.8
    return {
        "heard": heard,
        "candidates": cands,
        "accept": cands[0]["tag"] if clear else None,
        "needs_confirmation": (not clear) or unsure_asr,
        "spell": spell(cands[0]["tag"]) if cands else None,
    }


SPELL_DIGITS = {"en": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]}


def spell(tag: str) -> str:
    """Character-by-character reading used in every language: 'P, one, zero, one'."""
    out = []
    for ch in tag:
        if ch.isdigit():
            out.append(SPELL_DIGITS["en"][int(ch)])
        elif ch.isalpha():
            out.append(ch.upper())
    return ", ".join(out)
