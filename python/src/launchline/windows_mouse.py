"""Windows console mouse input, read alongside ``msvcrt`` keyboard input.

``msvcrt`` silently discards mouse records, so :class:`WindowsMouse` removes
them from the front of the console queue before the keyboard reader looks at it.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from typing import Any, ClassVar, Self


class InputRecord(ctypes.Structure):
    """``INPUT_RECORD`` with its event union laid out as ``MOUSE_EVENT_RECORD``.

    Both union members in use share this 20-byte size, and the mouse fields are
    read only when ``event_type`` says the record is a mouse event.
    """

    _fields_: ClassVar = [
        ("event_type", ctypes.c_uint16),
        ("_padding", ctypes.c_uint16),
        ("x", ctypes.c_int16),
        ("y", ctypes.c_int16),
        ("buttons", ctypes.c_uint32),
        ("control_keys", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
    ]


class WindowsMouse:
    """Own the console's mouse mode and decode its mouse records."""

    _STD_INPUT_HANDLE = -10
    _KEY_EVENT = 0x0001
    _MOUSE_EVENT = 0x0002
    _ENABLE_MOUSE_INPUT = 0x0010
    _ENABLE_QUICK_EDIT_MODE = 0x0040
    _ENABLE_EXTENDED_FLAGS = 0x0080
    _LEFT_BUTTON = 0x0001
    _DOUBLE_CLICK = 0x0002
    _MOUSE_WHEELED = 0x0004

    def __init__(self, kernel32: Any, handle: Any, mode: int) -> None:  # noqa: ANN401
        """Hold the console input ``handle`` and the ``mode`` to restore later."""
        self._kernel32 = kernel32
        self._handle = handle
        self._mode = mode
        self._left_down = False

    @classmethod
    def open(cls) -> Self | None:
        """Turn on mouse input, or return ``None`` when stdin is not a console."""
        if sys.platform != "win32":
            return None
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
        kernel32.GetStdHandle.restype = wintypes.HANDLE
        kernel32.GetConsoleMode.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        for read in (kernel32.PeekConsoleInputW, kernel32.ReadConsoleInputW):
            read.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(InputRecord),
                wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD),
            ]
        handle = kernel32.GetStdHandle(cls._STD_INPUT_HANDLE & 0xFFFFFFFF)
        mode = wintypes.DWORD()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return None
        mouse = cls(kernel32, handle, mode.value)
        mouse.enable()
        return mouse

    def enable(self) -> None:
        """Deliver mouse events to the launcher instead of text selection."""
        mode = self._mode | self._ENABLE_MOUSE_INPUT | self._ENABLE_EXTENDED_FLAGS
        self._kernel32.SetConsoleMode(
            self._handle, mode & ~self._ENABLE_QUICK_EDIT_MODE
        )

    def close(self) -> None:
        """Restore the console mode found on entry, before a child tool runs."""
        self._kernel32.SetConsoleMode(
            self._handle, self._mode | self._ENABLE_EXTENDED_FLAGS
        )

    def poll(self, key_ready: Callable[[], bool]) -> str:
        """Return the next mouse event, or ``""`` once a key or nothing is next.

        Args:
            key_ready: ``msvcrt.kbhit``. It scans the whole queue, so when it is
                false the record at the front is a modifier press or a key
                release. Those are dropped so they cannot hide a later click.
        """
        while (record := self._take(self._kernel32.PeekConsoleInputW)) is not None:
            if record.event_type == self._KEY_EVENT and key_ready():
                return ""
            self._take(self._kernel32.ReadConsoleInputW)
            if record.event_type == self._MOUSE_EVENT and (
                event := self._decode(record)
            ):
                return event
        return ""

    def _take(self, read: Callable[..., int]) -> InputRecord | None:
        """Peek or read one record without blocking on an empty queue."""
        record = InputRecord()
        count = ctypes.c_ulong()
        if not read(self._handle, ctypes.pointer(record), 1, ctypes.pointer(count)):
            return None
        return record if count.value else None

    def _decode(self, record: InputRecord) -> str:
        """Name a left-button change or wheel step; ignore every other event."""
        if record.flags == self._MOUSE_WHEELED:
            # The high word is a signed distance; negative means toward the user.
            return "wheel-down" if record.buttons & 0x80000000 else "wheel-up"
        if record.flags not in (0, self._DOUBLE_CLICK):
            return ""
        left_down = bool(record.buttons & self._LEFT_BUTTON)
        if left_down == self._left_down:
            return ""
        self._left_down = left_down
        action = "press" if left_down else "release"
        return f"mouse-{action}:{record.x + 1}:{record.y + 1}"
