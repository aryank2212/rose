"""The English-only boundary for the laptop voice.

Rose hears you only through English-only Whisper models (``*.en``), and speaks
only through an English voice. This module is the last check in between:
nothing reaches the speaker unless it reads as English. Hindi script or
Hinglish is translated to English first, and if that fails the reply is shown
on screen and Rose says so in English instead of speaking it.

Hinglish is allowed only in messages to other people on WhatsApp and
Instagram, which are never spoken aloud.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Awaitable, Callable

# Common romanised Hindi words. Chosen to avoid real English words such as
# "main", "to", "me", "hi", "par" or "so" so English sentences are not flagged.
HINGLISH_WORDS = frozenset(
    """
    hai hain hoon hu hun tha thi thhe nahi nahin nhi kya kyu kyun kyon kaise kaisa kaisi
    kab kahan kidhar idhar udhar accha acha achha theek thik thk haan haa ji bhai bhaiya yaar
    yrr yr mujhe mujhko tujhe tujhko humko hume tum tumhe tumhara tumhari aap aapka aapki mera meri
    mere tera teri tere uska uski unka unki apna apni kar karo karna karke kiya kiye kari raha rahi
    rahe gaya gayi gaye abhi bas bahut bohot bhot kuch kuchh lekin magar aur matlab chal chalo
    chalega dekh dekho bol bolo suno batao bata bataya wala wali wale hoga hogi honge sakta
    sakti sakte chahiye chahie pata nai kaam ghar khana kal parso aaj subah shaam raat jaldi
    dheere thoda zyada jyada sab sabko kyunki isliye phir woh wo yeh inko unko kisi
    koi kaun kon ka ki ke ko liye mein mai tumse aapse usse bhi toh hota hoti hote
    """.split()
)

_WORD = re.compile(r"[a-zA-Z']+")


def has_indic_script(text: str) -> bool:
    for ch in text:
        if ord(ch) < 0x0900:
            continue
        try:
            name = unicodedata.name(ch)
        except ValueError:
            continue
        if any(script in name for script in ("DEVANAGARI", "GURMUKHI", "BENGALI", "GUJARATI", "TAMIL", "TELUGU", "KANNADA", "MALAYALAM", "ORIYA", "ARABIC")):
            return True
    return False


def hinglish_ratio(text: str) -> float:
    words = [w.lower().strip("'") for w in _WORD.findall(text)]
    if not words:
        return 0.0
    hits = sum(1 for w in words if w in HINGLISH_WORDS)
    return hits / len(words)


def hinglish_hits(text: str) -> int:
    return sum(1 for w in _WORD.findall(text) if w.lower().strip("'") in HINGLISH_WORDS)


def is_english(text: str) -> bool:
    """True when text is plain English, with no Indic script or Hinglish."""
    if has_indic_script(text):
        return False
    hits = hinglish_hits(text)
    if hits == 0:
        return True
    words = len(_WORD.findall(text))
    if words <= 3:
        return hits == 0
    # One stray word like "bhai" in a long sentence is still mostly English,
    # but two or more, or a high share, is Hinglish.
    return hits < 2 and hinglish_ratio(text) < 0.12


TranslateFn = Callable[[str], Awaitable[str]]

NOT_ENGLISH_NOTICE = "I have a reply, but it wasn't in English, so I've put it on your screen."


async def ensure_english(text: str, translate: TranslateFn | None = None) -> tuple[str, bool]:
    """Return ``(speakable_text, was_changed)``.

    The returned text is always safe for the English-only voice.
    """
    if is_english(text):
        return text, False
    if translate is not None:
        try:
            translated = (await translate(text)).strip()
        except Exception:  # noqa: BLE001 - the notice below covers any failure
            translated = ""
        if translated and is_english(translated):
            return translated, True
    return NOT_ENGLISH_NOTICE, True


TRANSLATE_PROMPT = (
    "Rewrite the following in plain, natural English only. "
    "Do not use any Hindi or Hinglish words. Reply with the English text only.\n\n"
)
