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
_ACRONYMS = {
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
}

_IPV4 = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
_UNIT = re.compile(r"\b(\d+(?:\.\d+)?)\s?(gb|mb|kb|tb|ms|khz|mhz|ghz|hz)\b", re.IGNORECASE)
_FILENAME = re.compile(
    r"\b([\w-]+\.(?:py|ts|tsx|js|json|md|txt|onnx|bin|ggml|cpp|h|hpp|rs|toml|yaml|yml))\b",
    re.IGNORECASE,
)
_ACRONYM_WORD = re.compile(r"\b([A-Z]{2,5})\b")


def for_speech(text: str) -> str:
    """Return the spoken form of ``text``; meaning is never changed."""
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

    def _acronym(match: re.Match[str]) -> str:
        word = match.group(1)
        spoken = _ACRONYMS.get(word.lower())
        return spoken if spoken else " ".join(word)

    out = _ACRONYM_WORD.sub(_acronym, out)
    return out


__all__ = ["for_speech"]
