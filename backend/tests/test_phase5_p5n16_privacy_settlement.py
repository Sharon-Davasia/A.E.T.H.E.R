"""P5-N16: privacy settlement closure (backend half).

A capture that is still unresolved must NEVER be converted into verified
closure by a subsequent no-op call, and the cancellation acknowledgement
must distinguish an authoritative CANCELLATION_ACKNOWLEDGED settlement from
a merely requested (still-settling) one.  Settlement is measured after a
bounded wait for cancelled recognition jobs to unwind, so a teardown race
never mislabels an acknowledged cancellation.
"""

from __future__ import annotations

import time

from test_phase5_intent_recognition import _service

from aether.channel.voice_bridge import VoiceBridge
from aether.voice.contracts import CancellationOutcome


def _started_service() -> object:
    service, _tts, _ = _service()
    service.enable_microphone("s-1")
    return service


def test_noop_stop_never_converts_unresolved_capture_into_verified_closure() -> None:
    service = _started_service()
    service.ptt_press(interval_id=1)
    time.sleep(0.1)

    # The DEVICE CLOSE fails on a real capture stop: the capture is
    # unresolved and settlement must stay honestly false.
    original_close = service._microphone.close

    def failing_close() -> None:
        raise RuntimeError("device close failed")

    service._microphone.close = failing_close  # type: ignore[method-assign]
    ack = service.ptt_cancel_interval(1)
    assert ack is not None
    assert service.last_capture_settlement is False
    assert ack.outcome is CancellationOutcome.CANCELLATION_REQUESTED

    # A SUBSEQUENT NO-OP stop (no active capture) must never convert the
    # unresolved capture into verified closure.
    service._microphone.close = original_close  # type: ignore[method-assign]
    assert service._capture is None
    assert service._stop_capture() is False, "a no-op stop reported verified closure"
    assert service.last_capture_settlement is False

    # The same evidence is what the wire revocation reports.
    bridge = VoiceBridge(service, model=None)
    payload = bridge.mic_revoke({})
    assert payload["status"] == "ready"
    assert payload["settled"] is False

    service.shutdown()


class _FakeCapture:
    """Controllable capture-worker double (unit seam at the service field)."""

    def __init__(self) -> None:
        self.stop_result = True
        self.stop_calls = 0

    def stop(self, *, timeout_seconds: float = 0.0) -> bool:
        del timeout_seconds
        self.stop_calls += 1
        return self.stop_result


def test_failed_capture_stop_is_retained_for_retry_and_settles_later() -> None:
    service = _started_service()
    capture = _FakeCapture()
    capture.stop_result = False
    service._capture = capture  # type: ignore[assignment]

    assert service._stop_capture() is False
    assert service._capture is capture, "a failed worker stop must be retained for retry"
    assert service.last_capture_settlement is False

    # The retry settles: only NOW is the capture closed and verified.
    capture.stop_result = True
    assert service._stop_capture() is True
    assert service._capture is None
    assert service.last_capture_settlement is True
    assert capture.stop_calls == 2
    service.shutdown()


def test_a_real_capture_cycle_settles_cleanly_after_an_unresolved_stop() -> None:
    service = _started_service()

    original_close = service._microphone.close

    def failing_close() -> None:
        raise RuntimeError("device close failed")

    # Unresolved: a capture whose device close failed.
    first = _FakeCapture()
    service._capture = first  # type: ignore[assignment]
    service._microphone.close = failing_close  # type: ignore[method-assign]
    assert service._stop_capture() is False
    assert service.last_capture_settlement is False
    service._microphone.close = original_close  # type: ignore[method-assign]

    # A NEW capture cycle with a clean stop is a verified closure.
    second = _FakeCapture()
    service._capture = second  # type: ignore[assignment]
    assert service._stop_capture() is True
    assert service.last_capture_settlement is True

    bridge = VoiceBridge(service, model=None)
    payload = bridge.mic_revoke({})
    assert payload["settled"] is True
    service.shutdown()


def test_cancellation_settlement_is_measured_after_the_bounded_unwind() -> None:
    service = _started_service()

    def quick(token: object) -> None:
        # Simulates an interrupted recognition/speech run unwinding after
        # cancellation was signalled (milliseconds-to-tenths teardown).
        time.sleep(0.08)
        del token

    service._recognition_stage.submit("job-unwind", 1, quick)
    ack = service.cancel_listening()
    # The bounded settlement wait observes the unwind: the cancellation is
    # authoritatively ACKNOWLEDGED, never mislabelled as merely requested.
    assert ack.outcome is CancellationOutcome.CANCELLATION_ACKNOWLEDGED
    assert service._recognition_stage.active == 0
    service.shutdown()


def test_a_job_genuinely_still_settling_reports_requested() -> None:
    service = _started_service()
    service.RECOGNITION_SETTLE_WAIT_SECONDS = 0.02

    def slow(token: object) -> None:
        while not getattr(token, "cancelled", False):
            time.sleep(0.01)
        time.sleep(0.3)  # teardown genuinely outlives the settlement bound

    service._recognition_stage.submit("job-slow", 1, slow)
    time.sleep(0.05)
    ack = service.cancel_listening()
    assert ack.outcome is CancellationOutcome.CANCELLATION_REQUESTED
    assert ack.detail is not None and "settling" in ack.detail
    time.sleep(0.5)
    service.shutdown()


def test_wire_cancellation_payload_carries_the_acknowledgement_outcome() -> None:
    service = _started_service()
    bridge = VoiceBridge(service, model=None)

    # Interval-specific cancellation of the owned capture: acknowledged.
    service.ptt_press(interval_id=7)
    time.sleep(0.1)
    payload = bridge.ptt_cancel({"intervalId": 7})
    assert payload["status"] == "ready"
    assert payload["stale"] is False
    cancellation = payload["cancellation"]
    assert isinstance(cancellation, dict)
    assert cancellation["outcome"] == "CANCELLATION_ACKNOWLEDGED"

    # A stale identity is reported stale with NO cancellation outcome.
    stale = bridge.ptt_cancel({"intervalId": 99})
    assert stale["stale"] is True
    assert stale["reason"] == "stale_interval"
    assert stale["cancellation"] is None

    # The global Stop carries the outcome explicitly, distinguishing a
    # merely-requested cancellation from an acknowledged settlement.
    service.RECOGNITION_SETTLE_WAIT_SECONDS = 0.02

    def slow(token: object) -> None:
        while not getattr(token, "cancelled", False):
            time.sleep(0.01)
        time.sleep(0.3)

    service._recognition_stage.submit("job-slow", 1, slow)
    time.sleep(0.05)
    requested = bridge.ptt_cancel({})
    assert requested["cancellation"]["outcome"] == "CANCELLATION_REQUESTED"
    time.sleep(0.5)

    acknowledged = bridge.ptt_cancel({})
    assert acknowledged["cancellation"]["outcome"] == "CANCELLATION_ACKNOWLEDGED"
    service.shutdown()
