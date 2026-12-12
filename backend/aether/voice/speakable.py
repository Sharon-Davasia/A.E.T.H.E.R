"""Spoken-form normalization for synthesis input (Phase 5, WP8/G).

Converts conversational response text into a speakable form for the TTS
runtime while NEVER changing substantive meaning:

* acronyms are spelled for speech ("API" -> "A. P. I.");
* units are spoken in full ("16 GB" -> "16 gigabytes");
* ip addresses and dotted numerics are verbalized ("192.168.1.10" ->
  "192 dot 168 dot 1 dot 10");
* selective path verbalization ("service.py" -> "service dot py") for files
  that would otherwise be mispronounced;
* numbers keep their exact value — digits are already spoken correctly by
  the pinned runtimes and are never re-spelled into words here.

The transformation applies ONLY to the spoken rendering.  Displayed text,
dictation, generated documents, code, structured data and receipts keep the
original form.  Every rule is a bounded regex over presentation tokens; no
semantic rewriting (negation, quantities, action verbs) ever occurs.
"""

from __future__ import annotations

import re

#: Units spoken in full; values are never altered.
_UNITS = {
    "gb": "gigabytes",
    "mb": "megabytes",
    "kb": "kilobytes",
    "tb": "terabytes",
    "ms": "milliseconds",
    "hz": "hertz",
    "khz": "kilohertz",
    "mhz": "megahertz",
    "ghz": "gigahertz",
}

#: Acronyms spelled for speech (bounded, pronounceable-length only).
#: P5-N09: "AI" is spelled "A. I." - the previous generic fallback rendered
#: it "A I", which the pinned Kokoro voice pronounces wrongly.
_ACRONYMS = {
    "ai": "A. I.",
    "api": "A. P. I.",
    "cpu": "C. P. U.",
    "gpu": "G. P. U.",
    "ram": "R. A. M.",
    "stt": "S. T. T.",
    "tts": "T. T. S.",
    "vad": "V. A. D.",
    "usb": "U. S. B.",
    "url": "U. R. L.",
    "uuid": "U. U. I. D.",
    "json": "jay son",
    "yaml": "yam el",
    "sql": "sequel",
    "os": "O. S.",
    "ui": "U. I.",
    "acl": "A. C. L.",
    "pcm": "P. C. M.",
    "rtf": "R. T. F.",
    "wer": "W. E. R.",
    "llm": "L. L. M.",
    "ml": "M. L.",
    "nlp": "N. L. P.",
    "http": "H. T. T. P.",
    "https": "H. T. T. P. S.",
    "tcp": "T. C. P.",
    "ip": "I. P.",
    "dns": "D. N. S.",
    "ssh": "S. S. H.",
    "pdf": "P. D. F.",
    "csv": "C. S. V.",
    "mac": "M. A. C.",
    "rpc": "R. P. C.",
    "sdk": "S. D. K.",
    "cli": "C. L. I.",
    "gui": "G. U. I.",
    "ide": "I. D. E.",
    "wpm": "W. P. M.",
}

#: Bounded owner-configurable pronunciation vocabulary (P5-N09).
_MAX_PRONUNCIATION_ENTRIES = 32
_MAX_PRONUNCIATION_KEY = 32
_MAX_PRONUNCIATION_VALUE = 64


def _validate_pronunciation(extra: object) -> dict[str, str]:
    if not isinstance(extra, dict) or not extra:
        return {}
    if len(extra) > _MAX_PRONUNCIATION_ENTRIES:
        raise ValueError("pronunciation vocabulary exceeds 32 entries")
    out: dict[str, str] = {}
    for key, value in extra.items():
        if not isinstance(key, str) or not 1 <= len(key.strip()) <= _MAX_PRONUNCIATION_KEY:
            raise ValueError("pronunciation keys must be 1-32 characters")
        if not isinstance(value, str) or not 1 <= len(value) <= _MAX_PRONUNCIATION_VALUE:
            raise ValueError("pronunciation values must be 1-64 characters")
        if any(ord(ch) < 32 for ch in value):
            raise ValueError("pronunciation values must be printable")
        out[key.strip().lower()] = value
    return out

_IPV4 = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
_UNIT = re.compile(r"\b(\d+(?:\.\d+)?)\s?(gb|mb|kb|tb|ms|khz|mhz|ghz|hz)\b", re.IGNORECASE)
_FILENAME = re.compile(
    r"\b([\w-]+\.(?:py|ts|tsx|js|json|md|txt|onnx|bin|ggml|cpp|h|hpp|rs|toml|yaml|yml))\b",
    re.IGNORECASE,
)
_ACRONYM_WORD = re.compile(r"\b([A-Z]{2,5})\b")
#: Known acronyms are matched in ANY case ("ai" as well as "AI") and spelled
#: deterministically; the generic uppercase fallback below never fires for
#: them.
_KNOWN_ACRONYM_WORD = re.compile(
    r"\b(" + "|".join(sorted((re.escape(k) for k in _ACRONYMS), key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)


def for_speech(text: str, pronunciation: dict[str, str] | None = None) -> str:
    """Return the spoken form of ``text``; meaning is never changed.

    ``pronunciation`` is the bounded owner-configurable vocabulary (P5-N09):
    word-to-spoken-form substitutions that apply to the SPEECH rendering
    only.  Displayed text, code, documents and structured receipts are never
    touched.  Owner entries override built-ins for the same word.
    """
    out = text

    def _ip(match: re.Match[str]) -> str:
        return " dot ".join(match.groups())

    out = _IPV4.sub(_ip, out)

    def _unit(match: re.Match[str]) -> str:
        return f"{match.group(1)} {_UNITS[match.group(2).lower()]}"

    out = _UNIT.sub(_unit, out)

    def _file(match: re.Match[str]) -> str:
        name = match.group(1)
        stem, ext = name.rsplit(".", 1)
        return f"{stem} dot {ext}"

    out = _FILENAME.sub(_file, out)

    # The bounded owner vocabulary applies FIRST so owner entries override
    # built-ins for the same word (P5-N09).
    extra = _validate_pronunciation(pronunciation)
    if extra:
        for word in sorted(extra, key=len, reverse=True):
            out = re.sub(
                r"\b" + re.escape(word) + r"\b",
                lambda _m, w=word: extra[w],
                out,
                flags=re.IGNORECASE,
            )

    def _known(match: re.Match[str]) -> str:
        return _ACRONYMS[match.group(1).lower()]

    out = _KNOWN_ACRONYM_WORD.sub(_known, out)

    def _acronym(match: re.Match[str]) -> str:
        word = match.group(1)
        spoken = _ACRONYMS.get(word.lower())
        return spoken if spoken else " ".join(word)

    out = _ACRONYM_WORD.sub(_acronym, out)
    return out


_SENTENCE_BOUNDARY = re.compile(r"(?<=[.])(?<![A-Z][.])\s+|(?<=[!?])\s+")
_MAX_SENTENCE_CHARS = 500


def partition_sentences(text: str, *, max_chars: int = _MAX_SENTENCE_CHARS) -> list[str]:
    """Partition ``text`` into sentence-level spans (WP5, P5-N11).

    Boundaries are natural sentence ends: ``.?!`` followed by whitespace.
    A period directly after a single uppercase letter is an acronym
    (``A. I.``) and never splits.  An over-long sentence falls back to
    word-boundary splits.  ``join_sentences(parts)`` reconstructs the text
    exactly for ordinary single-spaced response prose - no substantive
    characters are ever duplicated or omitted.
    """
    if not text:
        return []
    pieces = re.split(_SENTENCE_BOUNDARY, text)
    out: list[str] = []
    for piece in pieces:
        if not piece:
            continue
        part = piece.strip()
        if not part:
            continue
        while len(part) > max_chars:
            cut = part.rfind(" ", 0, max_chars)
            if cut <= 0:
                cut = max_chars
            out.append(part[:cut].rstrip())
            part = part[cut:].lstrip()
        if part:
            out.append(part)
    return out


def join_sentences(parts: list[str]) -> str:
    """The spoken reconstruction of :func:`partition_sentences` parts."""
    return " ".join(parts)


__all__ = ["for_speech", "join_sentences", "partition_sentences"]
