from __future__ import annotations

import pytest

from jarvis.mouse import MouseController, MouseDisabled


class FakeBackend:
    def __init__(self) -> None:
        self.pos = (0, 0)
        self.moves: list[tuple[int, int]] = []
        self.buttons: list[tuple[str, bool]] = []
        self.wheels: list[int] = []

    def position(self):
        return self.pos

    def screen_bounds(self):
        return (0, 0, 1920, 1080)

    def move_abs(self, x, y):
        self.pos = (x, y)
        self.moves.append((x, y))

    def button(self, button, down):
        self.buttons.append((button, down))

    def wheel(self, delta):
        self.wheels.append(delta)


def test_disabled_controller_blocks_motion():
    controller = MouseController(FakeBackend(), enabled=False)
    with pytest.raises(MouseDisabled):
        controller.move_to(100, 100)


def test_move_to_emits_path_and_ends_at_target():
    backend = FakeBackend()
    controller = MouseController(backend, enabled=True)
    result = controller.move_to(600, 400, duration=0.05, human=False)
    assert result["ok"] is True
    assert len(backend.moves) > 2
    assert backend.pos == (600, 400)
    assert result["points"] == len(backend.moves)


def test_move_rel_and_clamp():
    backend = FakeBackend()
    controller = MouseController(backend, enabled=True)
    controller.move_to(1900, 1070, duration=0.02, human=False)
    controller.move_rel(200, 200, duration=0.02, human=False)
    assert backend.pos == (1919, 1079)


def test_click_and_drag_release_button():
    backend = FakeBackend()
    controller = MouseController(backend, enabled=True)
    controller.click(100, 100, clicks=2)
    assert backend.buttons == [("left", True), ("left", False), ("left", True), ("left", False)]
    controller.drag(10, 10, 300, 300)
    assert backend.buttons[-1] == ("left", False)


def test_follow_tracks_target():
    backend = FakeBackend()
    controller = MouseController(backend, enabled=True)
    target = lambda: (500, 500)
    result = controller.follow(target, seconds=0.08, hz=60, max_step=50)
    assert result["steps"] > 0
    assert backend.pos != (0, 0)
