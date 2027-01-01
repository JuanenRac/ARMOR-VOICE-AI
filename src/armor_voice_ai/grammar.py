"""The closed grammar for a speech recogniser, one per language, built from the same list of phrases the service accepts.

Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>. GPL-3.0-or-later.

A recogniser that is free to write any word hears an order as a neighbour of it ("desactiva la alarma" as "activa la alarma"). A recogniser that can only write one of a short list of
phrases (Vosk takes a JSON list of phrases and `[unk]`) has far fewer neighbours to choose. This module writes that list: every phrase of the closed list of the language, the words of
yes and no that answer a question, the digit words a spoken PIN is made of, and `[unk]` so that anything else is not forced into a phrase.

It is given to the engine as the variable `ARMOR_VOICE_ENGINE_GRAMMAR` only when `ARMOR_VOICE_GRAMMAR=on` (off by default: a closed grammar was not tried with the real models yet).
Writing the list changes nothing about what is accepted: the allow-list of intent.py stays the only judge of what was said.

    python -m armor_voice_ai.grammar es          # the grammar of one language, as JSON
    python -m armor_voice_ai.grammar --all DIR   # one file per language in DIR
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .intent import compact, normalize_text
from .phrases import LANGUAGES, PHRASES
from .silence_policy import _WORDS, NUMBER_WORDS

UNKNOWN = "[unk]"


def phrases_of(language: str) -> list[str]:
    """Every phrase of every command of the language, as the service normalises what it hears, without repeats, in a fixed order."""
    found = {compact(normalize_text(phrase)) for by_language in PHRASES.values() for phrase in by_language.get(language, ())}
    return sorted(found)


def answer_words(language: str) -> list[str]:
    """The words that answer a question (yes, no) and the digit words of a spoken PIN or number: the turns that come after an order must be hearable too."""
    from .turn import NO, YES   # imported here: turn.py reads this module when it starts an engine

    found = set(YES.get(language, ())) | set(NO.get(language, ())) | set(_WORDS.get(language, {})) | set(NUMBER_WORDS.get(language, {}))
    return sorted(word for word in (compact(item) for item in found) if word)


def grammar(language: str) -> list[str]:
    """The list given to the recogniser: phrases, answers, digits and `[unk]`."""
    if language not in LANGUAGES:
        raise ValueError(f"unknown language {language!r}")
    return sorted(set(phrases_of(language)) | set(answer_words(language))) + [UNKNOWN]


def grammar_json(language: str) -> str:
    return json.dumps(grammar(language), ensure_ascii=False, separators=(",", ":"))


def enabled() -> bool:
    return os.environ.get("ARMOR_VOICE_GRAMMAR", "off").strip().lower() == "on"


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "--all":
        out = Path(argv[1])
        out.mkdir(parents=True, exist_ok=True)
        for language in LANGUAGES:
            (out / f"grammar_{language}.json").write_text(grammar_json(language) + "\n", encoding="utf-8")
        return 0
    if len(argv) == 1 and argv[0] in LANGUAGES:
        sys.stdout.buffer.write((grammar_json(argv[0]) + "\n").encode("utf-8"))
        return 0
    sys.stderr.write("usage: python -m armor_voice_ai.grammar LANGUAGE | --all DIRECTORY\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
