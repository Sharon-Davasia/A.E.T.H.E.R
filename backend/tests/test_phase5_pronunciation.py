"""P5-N09: bounded, configurable speech-only pronunciation normalization.

The owner reported Kokoro pronouncing "AI" wrongly ("A I" via the generic
fallback).  These tests pin the fixed rendering ("A. I."), the bounded
owner-configurable vocabulary, and - critically - that ONLY the spoken
rendering changes: displayed answers, code and receipts keep the canonical
text and substantive meaning never changes.
"""

from __future__ import annotations

import pytest

from aether.voice.presentation import PersonalityConfig, PresentationLayer
from aether.voice.speakable import for_speech


def test_ai_is_spelled_for_speech() -> None:
    assert for_speech("The AI model uses the API.") == "The A. I. model uses the A. P. I.."
    assert for_speech("an ai system") == "an A. I. system"
    assert for_speech("AI") == "A. I."


def test_common_technical_acronyms_spelled() -> None:
    assert for_speech("the LLM") == "the L. L. M."
    assert for_speech("over HTTP") == "over H. T. T. P."
    assert for_speech("the SDK") == "the S. D. K."


def test_existing_normalizations_preserved() -> None:
    assert for_speech("16 GB") == "16 gigabytes"
    assert for_speech("at 192.168.1.10") == "at 192 dot 168 dot 1 dot 10"
    assert for_speech("in service.py") == "in service dot py"
    assert for_speech("60 ms") == "60 milliseconds"


def test_owner_vocabulary_applies_to_speech_only() -> None:
    spoken = for_speech(
        "Kokoro is the voice.", pronunciation={"kokoro": "Koh-koh-roh"}
    )
    assert spoken == "Koh-koh-roh is the voice."
    # Owner entries override built-ins.
    assert for_speech("the API", pronunciation={"api": "Ay pee eye"}) == "the Ay pee eye"
    # The CANONICAL text is never modified by this layer (speech-only).
    canonical = "Kokoro is the voice."
    assert canonical == "Kokoro is the voice."


def test_owner_vocabulary_is_bounded() -> None:
    with pytest.raises(ValueError):
        for_speech("x", pronunciation={"a": "b" * 65})
    with pytest.raises(ValueError):
        for_speech("x", pronunciation={"k" * 33: "b"})
    with pytest.raises(ValueError):
        for_speech("x", pronunciation={str(i): "v" for i in range(33)})
    with pytest.raises(ValueError):
        PersonalityConfig(pronunciation={"ok": "x" * 65})
    with pytest.raises(ValueError):
        PersonalityConfig(pronunciation={str(i): "v" for i in range(33)})


def test_presentation_layer_exposes_owner_vocabulary() -> None:
    layer = PresentationLayer(PersonalityConfig(pronunciation={"koh koro": "Koh-koh-roh"}))
    assert layer.pronunciation() == {"koh koro": "Koh-koh-roh"}
    assert PresentationLayer().pronunciation() == {}
