"""Step 16h: the click-through policy, UI-rect union, and Windows style bits."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gui.click_through import (  # noqa: E402
    FAST_POLL_MS,
    POLL_MS,
    TRANSPARENT_DELAY_S,
    WS_EX_TRANSPARENT,
    ClickThroughController,
    next_ex_style,
    rect_union_contains,
)


def _sample(
    controller: ClickThroughController,
    now: float,
    *,
    inside: bool = True,
    over_ui: bool = False,
    over_body: bool = False,
    buttons_down: bool = False,
    enabled: bool = True,
    mask_available: bool = True,
) -> bool:
    return controller.update(
        now=now,
        inside=inside,
        over_ui=over_ui,
        over_body=over_body,
        buttons_down=buttons_down,
        enabled=enabled,
        mask_available=mask_available,
    )


def test_disabled_or_missing_mask_is_always_interactive():
    controller = ClickThroughController(transparent_delay_s=0.0)
    assert not _sample(controller, 0.0, enabled=False)
    assert not _sample(controller, 1.0, enabled=False)
    controller = ClickThroughController(transparent_delay_s=0.0)
    assert not _sample(controller, 0.0, mask_available=False)
    assert not _sample(controller, 1.0, mask_available=False)


def test_empty_space_goes_transparent_after_the_debounce():
    controller = ClickThroughController(transparent_delay_s=TRANSPARENT_DELAY_S)
    assert not _sample(controller, 0.0)
    assert not _sample(controller, TRANSPARENT_DELAY_S / 2)
    assert _sample(controller, TRANSPARENT_DELAY_S)
    # Stays transparent while the cursor keeps hovering empty space.
    assert _sample(controller, TRANSPARENT_DELAY_S + 1.0)
    assert controller.transparent
    assert controller.poll_interval_ms() == FAST_POLL_MS


def test_hovering_her_or_ui_switches_back_immediately():
    controller = ClickThroughController(transparent_delay_s=0.0)
    assert _sample(controller, 0.0)
    assert not _sample(controller, 0.1, over_body=True)
    assert not controller.transparent
    assert _sample(controller, 0.2)
    assert not _sample(controller, 0.3, over_ui=True)
    assert controller.poll_interval_ms() == POLL_MS


def test_leaving_the_window_is_not_a_transition():
    controller = ClickThroughController(transparent_delay_s=0.0)
    assert not _sample(controller, 0.0, inside=False)
    assert not controller.transparent


def test_a_press_on_the_pet_latches_interactive_until_release():
    controller = ClickThroughController(transparent_delay_s=0.0)
    assert not _sample(controller, 0.0, over_body=True, buttons_down=True)
    assert controller.mouse_locked
    # Dragging her across empty desktop space must not drop the drag.
    assert not _sample(controller, 0.1, inside=False, buttons_down=True)
    assert not _sample(controller, 0.2, buttons_down=True)
    # Release over empty space may then go transparent.
    assert _sample(controller, 0.3)
    assert controller.transparent


def test_a_press_that_started_transparent_does_not_re_intercept():
    controller = ClickThroughController(transparent_delay_s=0.0)
    assert _sample(controller, 0.0)
    assert _sample(controller, 0.1, over_body=True, buttons_down=True)
    assert controller.transparent


def test_reset_clears_the_latch_and_the_debounce():
    controller = ClickThroughController(transparent_delay_s=0.5)
    _sample(controller, 0.0, over_body=True, buttons_down=True)
    controller.reset()
    assert not controller.transparent
    assert not controller.mouse_locked
    # The debounce starts over: one sample is not enough after a reset.
    assert not _sample(controller, 1.0)
    assert _sample(controller, 1.5)


def test_rect_union_contains_handles_multiple_and_invalid_rects():
    rects = [(0, 0, 10, 10), (20, 20, 5, 5), (1, 1, 0, 4)]
    assert rect_union_contains(rects, 5, 5)
    assert rect_union_contains(rects, 22, 22)
    assert not rect_union_contains(rects, 15, 15)
    assert not rect_union_contains(rects, 12, 5)
    assert not rect_union_contains([], 0, 0)


def test_next_ex_style_only_toggles_the_transparent_bit():
    base = 0x00080000  # WS_EX_LAYERED
    on = next_ex_style(base, True)
    assert on == base | WS_EX_TRANSPARENT
    assert next_ex_style(on, False) == base
    assert next_ex_style(on, True) == on


def test_mouse_button_query_uses_async_key_state_not_qt_events(monkeypatch):
    import gui.click_through as ct

    class FakeUser32:
        def __init__(self) -> None:
            self.down: set[int] = set()
            self.queried: list[int] = []

        def GetAsyncKeyState(self, vk: int) -> int:
            self.queried.append(vk)
            return -32768 if vk in self.down else 0

    fake = FakeUser32()
    monkeypatch.setattr(ct, "click_through_supported", lambda: True)
    monkeypatch.setattr(ct, "_configure_user32", lambda: fake)

    assert ct.any_mouse_button_down() is False
    assert set(fake.queried) == {0x01, 0x02, 0x04, 0x05, 0x06}
    for vk in (0x01, 0x02, 0x04, 0x05, 0x06):
        fake.down = {vk}
        assert ct.any_mouse_button_down() is True

    class BrokenUser32:
        def GetAsyncKeyState(self, vk: int) -> int:
            raise OSError("unavailable")

    monkeypatch.setattr(ct, "_configure_user32", lambda: BrokenUser32())
    assert ct.any_mouse_button_down() is False


def test_boundary_changes_only_input_style(monkeypatch):
    from types import SimpleNamespace
    from gui import click_through

    class Native:
        style = 0x80088

        def GetWindowLongW(self, hwnd, index):
            return self.style

        def SetWindowLongW(self, hwnd, index, value):
            self.style = value

        def SetWindowPos(self, *args):
            raise AssertionError("Cursor transitions must avoid frame changes")

    native = Native()
    monkeypatch.setattr(click_through, "click_through_supported", lambda: True)
    monkeypatch.setattr(click_through, "_configure_user32", lambda: native)
    widget = SimpleNamespace(winId=lambda: 42)
    for enabled in (True, False):
        assert click_through.apply_click_through(widget, enabled)
        assert native.style == next_ex_style(0x80088, enabled)
