"""A "did you mean" for questions that nearly matched, off by default.

Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>. GPL-3.0-or-later.

The closed list of intent.py decides what a command is. This module only *suggests*: when the words are not on the list but are very close to a phrase of a command that
merely asks (nothing changes), the person is asked "did you mean ...?" and a spoken yes asks that phrase. A command that does something (arm, disarm, silence, the lights)
is never suggested, so a misheard word can never become an action. The suggestion expires and belongs to the client that heard it.

Switched on by ``ARMOR_VOICE_SUGGEST=on``; ``ARMOR_VOICE_SUGGEST_MIN`` (0.80 to 0.99, default 0.85) is how close the words must be and ``ARMOR_VOICE_SUGGEST_TTL_S``
(5 to 60, default 15) how long the question waits for the answer.
"""

from __future__ import annotations

import difflib
import os

from .intent import QUERIES, normalize_text, parse_intent
from .phrases import PHRASES

DEFAULT_MIN_RATIO = 0.85
DEFAULT_TTL_S = 15.0
_MIN_RATIO_RANGE = (0.80, 0.99)
_TTL_RANGE = (5.0, 60.0)
#: Words shorter than this are not suggested for: two letters are close to too many things.
MIN_WORDS_LENGTH = 4


def enabled(environ: dict[str, str] | None = None) -> bool:
    """Whether suggestions are switched on (off unless the setting is exactly ``on``)."""
    return (environ if environ is not None else os.environ).get("ARMOR_VOICE_SUGGEST", "off").strip().lower() == "on"


def _number(raw: str | None, default: float, limits: tuple[float, float]) -> float:
    try:
        value = float(raw) if raw is not None else default
    except ValueError:
        return default
    if value != value or not limits[0] <= value <= limits[1]:   # NaN and anything out of range fall back to the default, never to a looser rule
        return default
    return value


def min_ratio(environ: dict[str, str] | None = None) -> float:
    return _number((environ if environ is not None else os.environ).get("ARMOR_VOICE_SUGGEST_MIN"), DEFAULT_MIN_RATIO, _MIN_RATIO_RANGE)


def ttl_s(environ: dict[str, str] | None = None) -> float:
    return _number((environ if environ is not None else os.environ).get("ARMOR_VOICE_SUGGEST_TTL_S"), DEFAULT_TTL_S, _TTL_RANGE)


def _candidates(language: str) -> dict[str, str]:
    """normalised phrase -> the phrase as written, of the commands that only ask, in one language."""
    found: dict[str, str] = {}
    for intent in sorted(QUERIES):
        for phrase in PHRASES.get(intent, {}).get(language, ()):
            found.setdefault(normalize_text(phrase), phrase)
    return found


def suggest(words: str, language: str, ratio: float = DEFAULT_MIN_RATIO) -> str | None:
    """The phrase of a query that these (already normalised) words nearly are, or None. The best match must be clearly better than the second, so two phrases that are
    equally close are not guessed between. Japanese and Chinese are written without spaces and are compared by character, which is what the same ratio does."""
    if not isinstance(words, str) or (len(words) < MIN_WORDS_LENGTH and language not in ("ja", "zh")):
        return None
    scored: list[tuple[float, str]] = []
    for normalised, written in _candidates(language).items():
        if normalised == words:
            return None   # it is on the list already: the closed list decides, nothing is suggested
        score = difflib.SequenceMatcher(None, words, normalised).ratio()
        if score >= ratio:
            scored.append((score, written))
    if not scored:
        return None
    scored.sort(reverse=True)
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.03 and scored[0][1] != scored[1][1]:
        # two different phrases (they may still be of the same command) are equally close: unless they mean the same, nothing is guessed
        if parse_intent(scored[0][1]) != parse_intent(scored[1][1]):
            return None
    return scored[0][1]


ASK = {"en": "Did you mean: {phrase}? Say yes or no.", "es": "¿Quisiste decir: {phrase}? Di sí o no.", "de": "Meintest du: {phrase}? Sag ja oder nein.",
       "fr": "Vous vouliez dire : {phrase} ? Dites oui ou non.", "it": "Intendevi: {phrase}? Dì sì o no.", "ja": "「{phrase}」ですか？はい、またはいいえで答えてください。",
       "zh": "您是说“{phrase}”吗？请说是或不是。", "pt": "Quis dizer: {phrase}? Diga sim ou não."}
