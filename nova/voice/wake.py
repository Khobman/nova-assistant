"""Did you say "Nova"? Whisper writes the wake word in many ways ("Nova", "Noah", "Nolva", "No va", "Nova's"),
so this matches the sound of it at the START of a sentence - while ignoring everyday words that merely look
similar ("never", "navy", "novel", "nothing", "no way").
"""
from __future__ import annotations
import re

LEADS = {"hey", "hi", "okay", "ok", "a", "hay", "yo", "so", "and", "oh", "um", "uh", "hello", "right", "alright"}
# Whole words Whisper uses for "Nova" (lower case, punctuation removed).
EXACT = {"nova", "novah", "novas", "nova's", "noba", "nolva", "novo", "nover", "noah", "nava", "knova", "nouva",
         "nowa", "noeva", "novak", "novaa", "nobba", "nowva", "nauva", "noova", "nova-", "novia"}
# Two words that together sound like "Nova".
PAIRS = {("no", "va"), ("know", "va"), ("no", "vah"), ("no", "ba"), ("nov", "a"), ("no", "verb")}
# The shape of the word: n + o-ish vowel + optional l + v/b/w + optional ending (nova, noba, nolva, nowva, novah...)
SHAPE = re.compile(r"^k?n(?:o|oh|ou|oa|oe|au|aw)l?(?:v|vv|b|bb|w|wv)(?:a|ah|aa|uh|er|o|ia)?'?s?$")
NOT_WAKE = {"never", "navy", "novel", "nothing", "nowhere", "nobody", "nova scotia", "now", "know", "no", "noble",
            "novice", "november", "nova scotian", "nevermind", "naval"}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+(?:-[a-z0-9']+)?", (text or "").lower())


def is_wake_word(word: str) -> bool:
    w = word.lower().strip("'-")
    if w in NOT_WAKE:
        return False
    return w in EXACT or bool(SHAPE.match(w))


def find_wake(text: str) -> tuple[bool, str]:
    """'Hey Nova, open Spotify.' -> (True, 'open spotify'); 'open spotify' -> (False, '').

    The wake word must be one of the first words (after hey / okay / um...)."""
    words = _tokens(text)
    i = 0
    while i < len(words) and i < 2 and words[i] in LEADS:
        i += 1
    if i < len(words) and is_wake_word(words[i]):
        rest = words[i + 1:]
    elif i + 1 < len(words) and (words[i], words[i + 1]) in PAIRS:
        rest = words[i + 2:]
    else:
        return False, ""
    if rest[:1] == ["scotia"]:
        return False, ""
    return True, " ".join(rest).strip()
