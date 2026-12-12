"""Explicitly injected synthetic voice-capture TEST boundary (P5-N15).

Linux integration testing of the full TypeScript -> protocol -> bridge ->
service capture path needs a controlled synthetic microphone/capture
adapter.  Following the established pattern of
``aether.coding.synthetic_test_boundary``:

* ordinary production startup never imports or constructs this type; the
  ONLY injection point is the integration test host, which passes the
  boundary object explicitly to the channel service entry;
* there is NO environment switch that turns this boundary on, and no
  environment-variable bypass of real capture verification exists;
* injecting it never widens production capability - the production
  composition path is unchanged for every ordinary launch;
* the type is a synthetic test fixture with ``provenance`` of
  ``"synthetic-test-fixture"`` - never approval, never native evidence.

Synthetic hardware is acceptable for Linux integration testing; the
TypeScript-to-Python protocol is NOT mocked away.
"""

from __future__ import annotations

from collections.abc import Sequence

__all__ = ["SyntheticVoiceCaptureBoundary"]


class SyntheticVoiceCaptureBoundary:
    """Controlled synthetic microphone/capture adapter for integration tests.

    ``frames`` are the deterministic PCM frames the synthetic capture
    adapter serves; ``transcript`` is the deterministic recognition result
    for the captured segment.  Nothing here touches a real device.
    """

    __slots__ = ("device_available", "frames", "sample_rate_hz", "transcript")

    provenance: str = "synthetic-test-fixture"

    def __init__(
        self,
        *,
        frames: Sequence[bytes],
        transcript: str = "what time is it",
        sample_rate_hz: int = 16_000,
        device_available: bool = True,
    ) -> None:
        self.frames = list(frames)
        self.transcript = transcript
        self.sample_rate_hz = sample_rate_hz
        self.device_available = device_available
