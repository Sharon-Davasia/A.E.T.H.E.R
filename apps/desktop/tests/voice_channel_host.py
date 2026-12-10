"""Integration test host: the REAL channel service with an explicitly
injected synthetic voice-capture TEST boundary (P5-N15).

TEST-ONLY.  This host runs the real authenticated channel protocol, the
real voice bridge and the real voice service; ONLY the hardware capture
adapters are the controlled synthetic ones (synthetic hardware is
acceptable for Linux integration testing; the TypeScript-to-Python
protocol is never mocked away).  Ordinary production startup (``python -m
aether.channel.service``) never runs this host and there is NO environment
switch that activates the boundary - this explicit injection is its only
entry point.
"""

from __future__ import annotations

import aether.channel.service as channel_service
from aether.voice.audio.frames import synth_tone
from aether.voice.synthetic_capture_boundary import SyntheticVoiceCaptureBoundary


def main() -> int:
    # Deterministic capture script: speech-energy tone frames (30 ms each),
    # enough for a bounded utterance; recognition is the deterministic
    # transcript.  No real device is ever opened.
    frames = [synth_tone(30, amplitude=0.8)] * 600
    boundary = SyntheticVoiceCaptureBoundary(
        frames=frames,
        transcript="what time is it",
    )
    return channel_service.main(voice_capture_boundary=boundary)


if __name__ == "__main__":
    raise SystemExit(main())
