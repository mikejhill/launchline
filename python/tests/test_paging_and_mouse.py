"""Page keys, wheel steps and entry clicks, from raw input to the chosen entry."""

from __future__ import annotations

import os
import sys
from collections import deque
from collections.abc import Callable
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from launchline import ui as ui_module
from launchline.config import EntryConfig, LaunchLineConfig
from launchline.keys import KeyReader
from launchline.ui import LaunchLineUI
from launchline.windows_mouse import InputRecord, WindowsMouse

FIRST_ROW = 9


@pytest.fixture(autouse=True)
def _standard_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Show ten entries at a time in an 80 by 24 terminal."""
    monkeypatch.setattr(
        ui_module, "_get_terminal_size", lambda: os.terminal_size((80, 24))
    )


def _menu(count: int, **options: Any) -> LaunchLineUI:  # noqa: ANN401
    """Build a menu of ``count`` entries followed by its zero row."""
    entries = tuple(
        EntryConfig(name=f"Item {number}", command="tool")
        for number in range(1, count + 1)
    )
    return LaunchLineUI(LaunchLineConfig(entries=entries), **options)


def _ready(count: int, **options: Any) -> LaunchLineUI:  # noqa: ANN401
    """Return a menu in the state it has right after opening."""
    ui = _menu(count, **options)
    ui._reset()
    return ui


def _click(ui: LaunchLineUI, row: int, column: int = 5) -> EntryConfig | None:
    """Press and release the left button at one position."""
    assert ui._on_key(f"mouse-press:{column}:{row}") is None
    return ui._on_key(f"mouse-release:{column}:{row}")


class TestPaging:
    """Page keys and wheel steps stop at the ends instead of wrapping."""

    def test_page_down_moves_highlight_and_viewport_one_page(self) -> None:
        ui = _ready(40)
        ui._on_key("down")
        ui._on_key("page-down")
        assert (ui._highlight_idx, ui._viewport_offset) == (11, 10)

    def test_page_down_stops_at_the_last_row(self) -> None:
        ui = _ready(14)
        for _ in range(3):
            ui._on_key("page-down")
        assert (ui._highlight_idx, ui._viewport_offset) == (14, 5)

    def test_page_up_reverses_page_down_and_stops_at_the_top(self) -> None:
        ui = _ready(40)
        ui._on_key("page-down")
        ui._on_key("page-down")
        ui._on_key("page-up")
        assert (ui._highlight_idx, ui._viewport_offset) == (10, 10)
        ui._on_key("page-up")
        ui._on_key("page-up")
        assert (ui._highlight_idx, ui._viewport_offset) == (0, 0)

    def test_wheel_moves_three_entries_without_wrapping(self) -> None:
        ui = _ready(5)
        ui._on_key("wheel-down")
        assert ui._highlight_idx == 3
        ui._on_key("wheel-down")
        assert ui._highlight_idx == 5
        ui._on_key("wheel-up")
        ui._on_key("wheel-up")
        assert ui._highlight_idx == 0

    @pytest.mark.parametrize("key", ["page-up", "page-down", "wheel-up", "wheel-down"])
    def test_empty_result_list_stays_unselected(self, key: str) -> None:
        ui = _ready(3)
        for character in "zzz":
            ui._on_key(character)
        assert ui._on_key(key) is None
        assert (ui._highlight_idx, ui._viewport_offset) == (0, 0)


class TestClicks:
    """A click launches the entry drawn under the pointer, and nothing else."""

    def test_press_highlights_and_release_launches(self) -> None:
        ui = _ready(5)
        assert ui._on_key(f"mouse-press:5:{FIRST_ROW + 2}") is None
        assert ui._highlight_idx == 2
        entry = ui._on_key(f"mouse-release:5:{FIRST_ROW + 2}")
        assert entry is not None
        assert entry.name == "Item 3"

    def test_click_accounts_for_scrolling(self) -> None:
        ui = _ready(40)
        ui._on_key("page-down")
        entry = _click(ui, FIRST_ROW)
        assert entry is not None
        assert entry.name == "Item 11"

    def test_click_on_rendered_row_matches_its_entry(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Tie the click geometry to the rows the renderer actually draws."""
        ui = _ready(3)
        ui._render()
        drawn = capsys.readouterr().out.split(f"\033[{FIRST_ROW + 1};1H")[1]
        assert "Item 2" in drawn.split("\033[K")[0]
        entry = _click(ui, FIRST_ROW + 1)
        assert entry is not None
        assert entry.name == "Item 2"

    def test_click_on_zero_row_goes_back(self) -> None:
        entry = _click(_ready(2, submenu=True), FIRST_ROW + 2)
        assert entry is not None
        assert entry.name == "Back"

    def test_release_elsewhere_cancels(self) -> None:
        ui = _ready(5)
        ui._on_key(f"mouse-press:5:{FIRST_ROW}")
        assert ui._on_key(f"mouse-release:5:{FIRST_ROW + 1}") is None
        assert ui._on_key(f"mouse-release:5:{FIRST_ROW}") is None

    def test_key_between_press_and_release_cancels(self) -> None:
        ui = _ready(5)
        ui._on_key(f"mouse-press:5:{FIRST_ROW}")
        ui._on_key("I")
        assert ui._on_key(f"mouse-release:5:{FIRST_ROW}") is None

    @pytest.mark.parametrize("row", [1, FIRST_ROW - 1, FIRST_ROW + 4, 24])
    def test_click_outside_the_entries_does_nothing(self, row: int) -> None:
        ui = _ready(3)
        assert _click(ui, row) is None
        assert ui._highlight_idx == 0

    def test_scrollbar_column_is_not_an_entry(self) -> None:
        assert _click(_ready(40), FIRST_ROW, column=1) is None
        assert _click(_ready(3), FIRST_ROW, column=1) is not None

    def test_footer_covering_the_list_is_not_an_entry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            ui_module, "_get_terminal_size", lambda: os.terminal_size((80, FIRST_ROW))
        )
        assert _click(_ready(3), FIRST_ROW) is None

    @pytest.mark.parametrize(("elapsed", "selected"), [(0.45, None), (0.55, "Item 1")])
    def test_press_right_after_opening_is_ignored(
        self,
        monkeypatch: pytest.MonkeyPatch,
        elapsed: float,
        selected: str | None,
    ) -> None:
        """The second half of a double-click must not launch from a new menu."""
        clock = iter([0.0, elapsed])
        monkeypatch.setattr(
            ui_module, "time", SimpleNamespace(monotonic=lambda: next(clock))
        )
        keys = iter(
            [f"mouse-press:5:{FIRST_ROW}", f"mouse-release:5:{FIRST_ROW}", "escape"]
        )
        entry = _menu(3, _key_reader=lambda: next(keys)).run()
        assert (entry.name if entry else None) == selected


class TestTerminalSequences:
    """Escape sequences decode to page, wheel and button events."""

    @pytest.mark.parametrize(
        ("params", "terminator", "expected"),
        [
            ("5", "~", "page-up"),
            ("6", "~", "page-down"),
            ("6;5", "~", "page-down"),
            ("3", "~", ""),
            ("57421", "u", "page-up"),
            ("57422", "u", "page-down"),
            ("<0;12;9", "M", "mouse-press:12:9"),
            ("<0;12;9", "m", "mouse-release:12:9"),
            ("<16;12;9", "M", "mouse-press:12:9"),
            ("<64;1;1", "M", "wheel-up"),
            ("<65;1;1", "M", "wheel-down"),
            ("<2;12;9", "M", ""),
            ("<32;12;9", "M", ""),
            ("<0;12", "M", ""),
            ("<0;;9", "M", ""),
            ("<²;5;9", "M", ""),
            ("<0;5;²", "M", ""),
            ("<0;5;" + "9" * 5000, "M", ""),
            ("", "M", ""),
        ],
    )
    def test_decodes(self, params: str, terminator: str, expected: str) -> None:
        assert KeyReader._dispatch_csi(params, terminator) == expected

    @pytest.mark.parametrize("platform", ["linux", "win32"])
    def test_mouse_reporting_is_balanced(
        self,
        platform: str,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Reporting stops before a tool runs; Windows uses its console mode."""
        monkeypatch.setattr(
            ui_module, "sys", SimpleNamespace(platform=platform, stdout=sys.stdout)
        )
        ui = _menu(1)
        ui._enter_alt_screen()
        ui._leave_alt_screen()
        output = capsys.readouterr().out
        expected = 0 if platform == "win32" else 1
        for sequence in ("?1000h", "?1006h", "?1000l", "?1006l"):
            assert output.count(sequence) == expected


class FakeConsole:
    """In-memory console queue behind the three kernel32 calls in use."""

    def __init__(self, *records: InputRecord) -> None:
        self.records = deque(records)
        self.modes: list[int] = []

    def PeekConsoleInputW(self, *arguments: Any) -> int:  # noqa: ANN401, N802
        """Copy the front record without removing it."""
        return self._copy(*arguments)

    def ReadConsoleInputW(self, *arguments: Any) -> int:  # noqa: ANN401, N802
        """Copy the front record and remove it."""
        result = self._copy(*arguments)
        self.records.popleft()
        return result

    def SetConsoleMode(self, _handle: int, mode: int) -> int:  # noqa: N802
        """Record a console mode change."""
        self.modes.append(mode)
        return 1

    def _copy(self, _handle: int, target: Any, _size: int, count: Any) -> int:  # noqa: ANN401
        """Fill the caller's structures from the queue."""
        count.contents.value = min(1, len(self.records))
        if self.records:
            target[0] = self.records[0]
        return 1


def _mouse_record(x: int, y: int, buttons: int, flags: int = 0) -> InputRecord:
    """Build one mouse record at a 0-based position."""
    return InputRecord(2, 0, x, y, buttons, 0, flags)


def _key_record(virtual_key: int, *, down: bool = True) -> InputRecord:
    """Build one key record; its fields overlay the mouse fields."""
    return InputRecord(1, 0, int(down), 0, virtual_key << 16 | 1)


KEY_A = 0x41
KEY_SHIFT = 0x10


class TestWindowsConsole:
    """Mouse records are decoded without disturbing keyboard input."""

    @staticmethod
    def _poll_all(
        console: FakeConsole, key_ready: Callable[[], bool] = lambda: False
    ) -> list[str]:
        """Collect events until the queue offers none."""
        mouse = WindowsMouse(console, 1, 0)
        events = []
        while event := mouse.poll(key_ready):
            events.append(event)
        return events

    def test_record_matches_the_windows_layout(self) -> None:
        assert (InputRecord.x.offset, InputRecord.flags.offset) == (4, 16)

    def test_press_move_release_and_wheel(self) -> None:
        console = FakeConsole(
            _mouse_record(4, 8, 0, flags=1),
            _mouse_record(4, 8, 1),
            _mouse_record(5, 8, 1, flags=1),
            _mouse_record(5, 8, 0),
            _mouse_record(5, 8, 2),
            _mouse_record(5, 8, 0x00780000, flags=4),
            _mouse_record(5, 8, 0xFF880000, flags=4),
        )
        assert self._poll_all(console) == [
            "mouse-press:5:9",
            "mouse-release:6:9",
            "wheel-up",
            "wheel-down",
        ]

    @pytest.mark.parametrize(
        "record", [_key_record(KEY_A, down=False), _key_record(KEY_SHIFT)]
    )
    def test_silent_key_does_not_hide_a_click(self, record: InputRecord) -> None:
        console = FakeConsole(record, _mouse_record(0, 0, 1), _key_record(KEY_A))
        assert self._poll_all(console, lambda: True) == ["mouse-press:1:1"]
        assert len(console.records) == 1

    def test_typed_key_is_left_for_the_keyboard_reader(self) -> None:
        console = FakeConsole(_key_record(KEY_A), _mouse_record(0, 0, 1))
        assert WindowsMouse(console, 1, 0).poll(lambda: True) is None
        assert len(console.records) == 2

    def test_wheel_arriving_just_before_a_key_is_not_lost(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Input that lands between two readiness checks keeps its order."""
        console = FakeConsole()

        def peek(*arguments: Any) -> int:  # noqa: ANN401
            result = console._copy(*arguments)
            if not console.records:
                console.records.extend(
                    [_mouse_record(4, 8, 0xFF880000, flags=4), _key_record(KEY_A)]
                )
            return result

        monkeypatch.setattr(console, "PeekConsoleInputW", peek)
        keyboard = ModuleType("msvcrt")
        keyboard.kbhit = lambda: any(r.event_type == 1 for r in console.records)

        def getwch() -> str:
            console.records.clear()  # msvcrt discards everything before the key
            return "a"

        keyboard.getwch = getwch
        monkeypatch.setitem(sys.modules, "msvcrt", keyboard)
        monkeypatch.setattr("launchline.keys.sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(KeyReader, "_pending_windows", None)
        monkeypatch.setattr(KeyReader, "_windows_mouse", WindowsMouse(console, 1, 0))
        assert [KeyReader.read_key(timeout=1) for _ in range(2)] == ["wheel-down", "a"]

    def test_mode_disables_quick_edit_and_is_restored(self) -> None:
        console = FakeConsole()
        mouse = WindowsMouse(console, 1, 0x01F7)
        mouse.enable()
        mouse.close()
        assert console.modes == [0x01B7, 0x01F7]
