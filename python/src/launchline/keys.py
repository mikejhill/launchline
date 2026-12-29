"""Platform-aware single-keypress reader and Kitty protocol decoder.

This module provides :class:`KeyReader`, which reads individual
keypresses from the terminal on both Windows (via ``msvcrt``) and
Unix/macOS (via ``termios`` + ``select``).  It also decodes the
`Kitty keyboard protocol <https://sw.kovidgoyal.net/kitty/keyboard-protocol/>`_
CSI sequences into normalised key names.
"""

from __future__ import annotations

import contextlib
import sys
import time
from collections.abc import Generator
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from launchline.windows_mouse import WindowsMouse


class KeyReader:
    """Platform-aware single-keypress reader.

    All public and private methods are static; the class serves as a
    logical namespace rather than requiring instantiation.
    """

    _pending_windows: ClassVar[str | None] = None
    """One Windows scalar preserved independently of console readiness polling."""

    _pending_unix: ClassVar[str | None] = None
    """One character read ahead while distinguishing Escape from an Alt sequence."""

    _windows_mouse: ClassVar[WindowsMouse | None] = None
    """Mouse input for the running Windows session, when stdin is a console."""

    @staticmethod
    @contextlib.contextmanager
    def session() -> Generator[None]:
        """Own terminal input across rendering and restore it before child tools."""
        if sys.platform == "win32":
            # Imported here because only Windows needs ctypes at startup.
            from launchline.windows_mouse import WindowsMouse

            mouse = WindowsMouse.open()
            KeyReader._windows_mouse = mouse
            try:
                yield
            finally:
                KeyReader._windows_mouse = None
                if mouse is not None:
                    mouse.close()
            return
        if not sys.stdin.isatty():
            yield
            return
        import termios
        import tty

        fd = sys.stdin.fileno()
        previous = termios.tcgetattr(fd)
        try:
            tty.setraw(fd, termios.TCSANOW)
            yield
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, previous)

    @staticmethod
    def read_key(timeout: float | None = None) -> str:
        """Read a single keypress and return a normalised key name.

        Returns one of: ``"up"``, ``"down"``, ``"page-up"``, ``"page-down"``,
        ``"wheel-up"``, ``"wheel-down"``, ``"mouse-press:COLUMN:ROW"``,
        ``"mouse-release:COLUMN:ROW"`` (1-based), ``"enter"``, ``"escape"``,
        ``"backspace"``, ``"ctrl-backspace"``, ``"ctrl-a"``, ``"ctrl-e"``,
        ``"ctrl-u"``, ``"ctrl-k"``, ``"ctrl-w"``, ``"alt-backspace"``,
        a single printable character, or ``""`` for unknown special keys.

        Args:
            timeout: Optional timeout in seconds. If provided and no key is
                pressed before timeout expires, returns ``""``.
        """
        if sys.platform == "win32":
            return KeyReader._read_key_windows(timeout)
        return KeyReader._read_key_unix(timeout)

    @staticmethod
    def _read_key_windows(timeout: float | None = None) -> str:
        r"""Read a single keypress on Windows using ``msvcrt``.

        Translates control codes and two-byte extended key sequences
        (``\x00`` / ``\xe0`` prefix) into normalised key names.  Also
        detects ESC-initiated CSI sequences from the Kitty protocol.

        Args:
            timeout: Optional timeout in seconds.  Returns ``""`` if no
                key is pressed before the deadline.
        """
        if sys.platform != "win32":
            raise OSError("Windows keyboard input is unavailable on this platform")
        import msvcrt

        if KeyReader._pending_windows is not None:
            ch = KeyReader._pending_windows
            KeyReader._pending_windows = None
        else:
            if timeout is not None:
                deadline = time.monotonic() + timeout
                while True:
                    mouse = KeyReader._windows_mouse
                    if mouse is None:
                        if msvcrt.kbhit():
                            break
                    elif (event := mouse.poll(msvcrt.kbhit)) is None:
                        break
                    elif event:
                        return event
                    if time.monotonic() >= deadline:
                        return ""
                    time.sleep(0.01)
            ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            ch2: str = msvcrt.getwch()
            if ch2 == "H":
                return "up"
            if ch2 == "P":
                return "down"
            if ch2 == "I":
                return "page-up"
            if ch2 == "Q":
                return "page-down"
            if ch2 == "\x7f":
                return "ctrl-backspace"
            return ""
        if ch == "\r":
            return "enter"
        if ch == "\x1b":
            # Kitty protocol sends CSI sequences starting with ESC [.
            # Peek to see if this is a CSI sequence rather than bare Escape.
            if msvcrt.kbhit():
                ch2 = msvcrt.getwch()
                if ch2 == "[":
                    return KeyReader._read_csi_sequence_windows()
                # Preserve a quickly typed key after a bare Escape.
                KeyReader._pending_windows = ch2
            return "escape"
        if ch == "\x08":
            return "backspace"
        if ch == "\x7f":
            return "ctrl-backspace"
        if ch == "\x01":
            return "ctrl-a"
        if ch == "\x02":
            return "ctrl-b"
        if ch == "\x04":
            return "ctrl-d"
        if ch == "\x05":
            return "ctrl-e"
        if ch == "\x06":
            return "ctrl-f"
        if ch == "\x0b":
            return "ctrl-k"
        if ch == "\x12":
            return "ctrl-r"
        if ch == "\x15":
            return "ctrl-u"
        if ch == "\x17":
            return "ctrl-w"
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch

    @staticmethod
    def _read_csi_sequence_windows() -> str:
        """Parse a CSI sequence on Windows after ``ESC [`` has been consumed.

        Uses ``msvcrt`` to read characters until a terminator is found.
        """
        if sys.platform != "win32":
            raise OSError("Windows keyboard input is unavailable on this platform")
        import msvcrt

        buf: list[str] = []
        deadline = time.monotonic() + 0.1
        while True:
            while not msvcrt.kbhit():
                if time.monotonic() >= deadline:
                    return ""  # incomplete sequence
                time.sleep(0.001)
            ch: str = msvcrt.getwch()
            if ch.isdigit() or ch in "<;:":
                buf.append(ch)
            elif ch.isalpha() or ch in "~u":
                return KeyReader._dispatch_csi("".join(buf), ch)
            else:
                return ""

    @staticmethod
    def _read_key_unix(
        timeout: float | None = None,
    ) -> str:
        """Read a single keypress on Unix/macOS using ``termios``.

        Switches the terminal to raw mode, reads one character, peeks
        for ESC-initiated multi-byte sequences (CSI, Alt combos), and
        restores the original terminal settings before returning.

        Args:
            timeout: Optional timeout in seconds.  Returns ``""`` if no
                key is pressed before the deadline.
        """
        if sys.platform == "win32":
            raise OSError("Unix keyboard input is unavailable on this platform")
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd, termios.TCSANOW)
            if timeout is not None and KeyReader._pending_unix is None:
                ready, _, _ = select.select([fd], [], [], timeout)
                if not ready:
                    return ""
            if KeyReader._pending_unix is not None:
                ch = KeyReader._pending_unix
                KeyReader._pending_unix = None
            else:
                ch = KeyReader._read_character(fd)
            if ch == "\x1b":
                # Peek for CSI start; works for both Kitty protocol
                # (ESC key → CSI 27 u) and legacy terminals.
                ready, _, _ = select.select([fd], [], [], 0.05)
                if not ready:
                    return "escape"
                ch2 = KeyReader._read_character(fd)
                if ch2 == "[":
                    return KeyReader._read_csi_sequence(fd)
                if ch2 == "\x7f":
                    return "alt-backspace"
                if ch2 == "d":
                    return "alt-d"
                if ch2 == "f":
                    return "alt-f"
                if ch2 == "b":
                    return "alt-b"
                KeyReader._pending_unix = ch2
                return "escape"
            if ch == "\r":
                return "enter"
            if ch == "\x7f":
                return "backspace"
            if ch == "\x01":
                return "ctrl-a"
            if ch == "\x02":
                return "ctrl-b"
            if ch == "\x04":
                return "ctrl-d"
            if ch == "\x05":
                return "ctrl-e"
            if ch == "\x06":
                return "ctrl-f"
            if ch == "\x0b":
                return "ctrl-k"
            if ch == "\x12":
                return "ctrl-r"
            if ch == "\x15":
                return "ctrl-u"
            if ch == "\x17":
                return "ctrl-w"
            if ch == "\x03":
                raise KeyboardInterrupt
            return ch
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)

    @staticmethod
    def _read_character(fd: int) -> str:
        """Read one decoded scalar without buffering future keystrokes past select."""
        import codecs
        import os
        import select

        encoding = sys.stdin.encoding
        decoder = codecs.getincrementaldecoder(
            encoding if encoding is not None else "utf-8"
        )(errors="replace")
        while True:
            chunk = os.read(fd, 1)
            if not chunk:
                raise EOFError("Terminal input closed")
            character = str(decoder.decode(chunk))
            if character:
                return character
            ready, _, _ = select.select([fd], [], [], 0.1)
            if not ready:
                return "\ufffd"

    # -- Kitty keyboard protocol helpers ------------------------------------

    @staticmethod
    def _read_csi_sequence(
        fd: int,
    ) -> str:
        """Parse a CSI sequence after ``ESC [`` has been consumed.

        Handles both legacy CSI (arrow keys, functional keys) and Kitty
        protocol ``CSI u`` sequences.
        """
        import select

        buf: list[str] = []
        while True:
            ready, _, _ = select.select([fd], [], [], 0.1)
            if not ready:
                return ""  # incomplete sequence
            if KeyReader._pending_unix is not None:
                ch = KeyReader._pending_unix
                KeyReader._pending_unix = None
            else:
                ch = KeyReader._read_character(fd)
            if ch.isdigit() or ch in "<;:":
                buf.append(ch)
            elif ch.isalpha() or ch in "~u":
                return KeyReader._dispatch_csi("".join(buf), ch)
            else:
                return ""

    @staticmethod
    def _dispatch_csi(params: str, terminator: str) -> str:
        """Map a parsed CSI sequence to a normalised key name.

        Args:
            params: Parameter bytes between ``CSI`` and the terminator
                (e.g. ``"1;5"``).
            terminator: The final character of the sequence (e.g. ``"A"``,
                ``"u"``).

        Returns:
            A normalised key name, or ``""`` for unrecognised sequences.
        """
        if terminator == "A":
            return "up"
        if terminator == "B":
            return "down"
        if terminator == "u":
            return KeyReader._decode_kitty_key(params)
        if terminator == "~":
            return {"5": "page-up", "6": "page-down"}.get(params.split(";")[0], "")
        if terminator in "Mm" and params.startswith("<"):
            return KeyReader._decode_sgr_mouse(params[1:], terminator == "M")
        return ""

    @staticmethod
    def _decode_sgr_mouse(params: str, pressed: bool) -> str:
        """Decode an SGR mouse report, ``CSI < button;column;row M`` or ``m``.

        Args:
            params: The text between ``<`` and the terminator.
            pressed: Whether the terminator was ``M`` (press) or ``m`` (release).

        Returns:
            A wheel step, a left-button press or release with its 1-based
            position, or ``""`` for other buttons and malformed reports.
        """
        fields = params.split(";")
        # isdigit() alone also accepts characters, such as "²", that int() rejects.
        if len(fields) != 3 or not all(
            field.isascii() and field.isdigit() and len(field) <= 5 for field in fields
        ):
            return ""
        # Bits 4, 8 and 16 only report held Shift, Alt and Ctrl keys.
        button = int(fields[0]) & ~0b11100
        if button == 64:
            return "wheel-up"
        if button == 65:
            return "wheel-down"
        if button != 0:
            return ""
        action = "press" if pressed else "release"
        return f"mouse-{action}:{fields[1]}:{fields[2]}"

    @staticmethod
    def _decode_kitty_key(params: str) -> str:
        """Decode a Kitty protocol ``CSI … u`` key event.

        Args:
            params: The text between ``CSI`` (``ESC [``) and the ``u``
                terminator. Format: ``codepoint[;modifiers[:event_type]]``.

        Returns:
            A normalised key name, or ``""`` for unhandled keys.
        """
        fields = params.split(";")
        key_str = fields[0].split(":")[0]
        try:
            codepoint = int(key_str) if key_str else 0
        except ValueError:
            return ""

        modifiers = 0
        if len(fields) > 1 and fields[1]:
            mod_parts = fields[1].split(":")
            with contextlib.suppress(ValueError):
                modifiers = int(mod_parts[0]) - 1
            # Ignore release events (event_type == 3)
            if len(mod_parts) > 1:
                with contextlib.suppress(ValueError):
                    if int(mod_parts[1]) == 3:
                        return ""

        ctrl = bool(modifiers & 4)
        alt = bool(modifiers & 2)

        if codepoint == 27:
            return "escape"
        if codepoint == 13:
            return "enter"
        if codepoint == 57421:  # keypad Page Up
            return "page-up"
        if codepoint == 57422:  # keypad Page Down
            return "page-down"
        if codepoint == 127:
            if ctrl:
                return "ctrl-backspace"
            if alt:
                return "alt-backspace"
            return "backspace"

        if ctrl and 97 <= codepoint <= 122:
            letter = chr(codepoint)
            if letter == "c":
                raise KeyboardInterrupt
            _ctrl_map: dict[str, str] = {
                "a": "ctrl-a",
                "b": "ctrl-b",
                "d": "ctrl-d",
                "e": "ctrl-e",
                "f": "ctrl-f",
                "h": "ctrl-h",
                "k": "ctrl-k",
                "r": "ctrl-r",
                "u": "ctrl-u",
                "w": "ctrl-w",
            }
            return _ctrl_map.get(letter, "")

        if alt and not ctrl and 97 <= codepoint <= 122:
            _alt_map: dict[str, str] = {
                "b": "alt-b",
                "d": "alt-d",
                "f": "alt-f",
            }
            return _alt_map.get(chr(codepoint), "")

        if (
            not ctrl
            and not alt
            and 32 <= codepoint <= 0x10FFFF
            and not 0xD800 <= codepoint <= 0xDFFF
            and chr(codepoint).isprintable()
        ):
            return chr(codepoint)

        return ""
