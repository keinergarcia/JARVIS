from __future__ import annotations

import numpy as np

from jarvis.capture.ring import ChangeDetector, FrameBuffer
from jarvis.models import FrameMeta


def _frame(monitor: int = 0, ts: float = 1.0, ident: str = "a") -> FrameMeta:
    return FrameMeta(
        id=ident,
        ts=ts,
        monitor_index=monitor,
        width=100,
        height=50,
        jpeg=b"jpeg",
        thumbnail=b"thumb",
    )


def test_change_detector_initial_and_static():
    detector = ChangeDetector(threshold=0.01, cooldown=0.0, keyframe_interval=100)
    image = np.zeros((120, 200, 3), dtype=np.uint8)
    first = detector.observe(0, image, ts=0.0)
    assert first.initial is True
    second = detector.observe(0, image.copy(), ts=0.1)
    assert second.score == 0.0
    assert second.changed is False


def test_change_detector_detects_visual_change():
    detector = ChangeDetector(threshold=0.01, cooldown=0.0, keyframe_interval=100)
    a = np.zeros((120, 200, 3), dtype=np.uint8)
    b = np.full((120, 200, 3), 255, dtype=np.uint8)
    detector.observe(0, a, ts=0.0)
    result = detector.observe(0, b, ts=0.1)
    assert result.score > 0.5
    assert result.changed is True


def test_frame_buffer_latest_per_monitor():
    buffer = FrameBuffer(per_monitor=2)
    buffer.add(_frame(0, 1.0, "m0-a"))
    buffer.add(_frame(1, 1.1, "m1-a"))
    latest = buffer.latest(0)
    assert latest.id == "m0-a"
    assert buffer.latest_any().id == "m1-a"
    assert len(buffer.all_latest()) == 2
