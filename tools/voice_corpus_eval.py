#!/usr/bin/env python3
"""Measures how the closed list of commands reads a corpus of written transcripts: reproducible, no audio, no recogniser.

Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>. GPL-3.0-or-later.

Every line of the corpus (`tests/voice_corpus.json` unless `--corpus` says another file; a line is `{"language", "heard", "expect"}` and `expect` is the command that must be
understood, or null when the words must NOT trigger anything) is given to the same function the service uses. Each line ends as one of:

  correct   the command that was expected (or nothing, when nothing was expected)
  missed    a command was expected and nothing was understood (safe, but the person has to say it again)
  wrong     something else was understood, or something was understood where nothing was expected
  swapped   arm understood as disarm or the other way (the worst kind of wrong)

The figures are about the lines of that file only. They say nothing about how well a microphone and a recogniser hear a person: for that, a corpus written by a recogniser
(`--corpus` with the transcripts of real turns) has to be measured on the machine that has the recogniser.

    py -3 -I tools/voice_corpus_eval.py [--corpus FILE] [--json]

Exit status 1 when anything is wrong or swapped, 0 otherwise.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from armor_voice_ai.intent import parse_intent  # noqa: E402
from armor_voice_ai.phrases import LANGUAGES, PHRASES  # noqa: E402

PAIR = frozenset({"arm", "disarm"})


def classify(heard: str, expect: str | None) -> str:
    got = parse_intent(heard)
    if got == expect:
        return "correct"
    if got is None:
        return "missed"
    if expect is not None and {got, expect} == PAIR:
        return "swapped"
    return "wrong"


def load(path: Path) -> list[dict[str, object]]:
    entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
    for entry in entries:
        if entry.get("language") not in LANGUAGES or not isinstance(entry.get("heard"), str) or not (entry.get("expect") is None or isinstance(entry["expect"], str)):
            raise ValueError(f"a line of the corpus is not well made: {entry!r}")
    return entries


def measure(entries: list[dict[str, object]]) -> dict[str, dict[str, int]]:
    table: dict[str, dict[str, int]] = {language: {"lines": 0, "correct": 0, "missed": 0, "wrong": 0, "swapped": 0} for language in LANGUAGES}
    for entry in entries:
        row = table[str(entry["language"])]
        row["lines"] += 1
        row[classify(str(entry["heard"]), entry["expect"] if isinstance(entry["expect"], str) else None)] += 1
    return table


def canonical() -> dict[str, dict[str, int]]:
    """The phrases of the list itself, said exactly: every one must come back as its own command (a check of the list, not of any recogniser)."""
    return measure([{"language": language, "heard": phrase, "expect": intent} for intent, by_language in PHRASES.items() for language, phrases in by_language.items() for phrase in phrases])


def main(argv: list[str]) -> int:
    path = ROOT / "tests" / "voice_corpus.json"
    if "--corpus" in argv:
        path = Path(argv[argv.index("--corpus") + 1])
    entries = load(path)
    table, exact = measure(entries), canonical()
    total = {key: sum(row[key] for row in table.values()) for key in ("lines", "correct", "missed", "wrong", "swapped")}
    if "--json" in argv:
        sys.stdout.write(json.dumps({"corpus": table, "total": total, "list_itself": exact}, ensure_ascii=False, indent=1) + "\n")
    else:
        print(f"{'language':9}{'lines':>7}{'correct':>9}{'missed':>8}{'wrong':>7}{'swapped':>9}")
        for language, row in table.items():
            print(f"{language:9}{row['lines']:>7}{row['correct']:>9}{row['missed']:>8}{row['wrong']:>7}{row['swapped']:>9}")
        print(f"{'all':9}{total['lines']:>7}{total['correct']:>9}{total['missed']:>8}{total['wrong']:>7}{total['swapped']:>9}")
        print(f"corpus: {path.name} ({total['lines']} lines written by hand or taken from a recogniser; the figures are about these lines only)")
        listed = sum(row["lines"] for row in exact.values())
        print(f"the list itself: {sum(row['correct'] for row in exact.values())} of {listed} phrases come back as their own command")
    bad = total["wrong"] + total["swapped"] + sum(row["lines"] - row["correct"] for row in exact.values())
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
