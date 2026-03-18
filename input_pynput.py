#!/usr/bin/env python3
"""Cross-platform input injection for VNC server.

Two backends available:
  1. input_ctypes.py - zero deps, uses ctypes to call OS libraries directly
  2. input_pynput.py (this file) - uses pynput, cleaner API, cross-platform

VNC sends X11 keysyms for key events. We map them to pynput Key/KeyCode.
"""

import logging
from pynput.keyboard import Controller as KbController, Key, KeyCode
from pynput.mouse import Controller as MouseController, Button

log = logging.getLogger("xinput")


# Map VNC keysyms (X11 keysyms) -> pynput Key objects
_KEYSYM_TO_PYNPUT = {
    # Modifiers
    0xFFE1: Key.shift,       # Shift_L
    0xFFE2: Key.shift_r,     # Shift_R
    0xFFE3: Key.ctrl,        # Control_L
    0xFFE4: Key.ctrl_r,      # Control_R
    0xFFE9: Key.alt,         # Alt_L
    0xFFEA: Key.alt_r,       # Alt_R
    0xFFEB: Key.cmd,         # Super_L  (Cmd on mac, Super on linux)
    0xFFEC: Key.cmd_r,       # Super_R
    0xFFE7: Key.cmd,         # Meta_L
    0xFFE8: Key.cmd_r,       # Meta_R
    # Special keys
    0xFF0D: Key.enter,
    0xFF1B: Key.esc,
    0xFF08: Key.backspace,
    0xFF09: Key.tab,
    0xFFFF: Key.delete,
    0xFF50: Key.home,
    0xFF57: Key.end,
    0xFF55: Key.page_up,
    0xFF56: Key.page_down,
    0xFF51: Key.left,
    0xFF52: Key.up,
    0xFF53: Key.right,
    0xFF54: Key.down,
    0xFFE5: Key.caps_lock,
    0x0020: Key.space,
    # F1-F12
    0xFFBE: Key.f1, 0xFFBF: Key.f2, 0xFFC0: Key.f3, 0xFFC1: Key.f4,
    0xFFC2: Key.f5, 0xFFC3: Key.f6, 0xFFC4: Key.f7, 0xFFC5: Key.f8,
    0xFFC6: Key.f9, 0xFFC7: Key.f10, 0xFFC8: Key.f11, 0xFFC9: Key.f12,
}


class PynputInput:
    """Input handler using pynput. Cross-platform (macOS, Linux, Windows)."""

    def __init__(self):
        self._kb = KbController()
        self._mouse = MouseController()
        self._button_mask = 0
        log.info("PynputInput initialized")

    def key_event(self, keysym, down):
        """Handle VNC key event. keysym is an X11 keysym."""
        key = _KEYSYM_TO_PYNPUT.get(keysym)
        if key is None:
            # ASCII printable range -> KeyCode with char
            if 0x20 <= keysym <= 0x7E:
                key = KeyCode.from_char(chr(keysym))
            else:
                log.warning("Unmapped keysym 0x%x", keysym)
                return

        if down:
            self._kb.press(key)
        else:
            self._kb.release(key)

    def pointer_event(self, x, y, button_mask):
        """Handle VNC pointer event.

        button_mask bits: 0=left, 1=middle, 2=right, 3=scroll_up, 4=scroll_down
        """
        # Move mouse
        self._mouse.position = (x, y)

        # Button state changes
        changed = self._button_mask ^ button_mask
        _BUTTON_MAP = {
            0: Button.left,
            1: Button.middle,
            2: Button.right,
        }
        for bit, btn in _BUTTON_MAP.items():
            if changed & (1 << bit):
                if button_mask & (1 << bit):
                    self._mouse.press(btn)
                else:
                    self._mouse.release(btn)

        # Scroll wheel
        if (button_mask & 8) and not (self._button_mask & 8):
            self._mouse.scroll(0, 3)   # scroll up
        if (button_mask & 16) and not (self._button_mask & 16):
            self._mouse.scroll(0, -3)  # scroll down

        self._button_mask = button_mask


def create_input(display_name=None):
    """Create pynput-based input handler."""
    return PynputInput()


if __name__ == "__main__":
    import time
    logging.basicConfig(level=logging.INFO)

    inp = create_input()

    print("--- Mouse move test ---")
    print("Moving to (100,100)...")
    time.sleep(1)
    inp.pointer_event(100, 100, 0)
    time.sleep(0.3)
    print("Moving to (500,500)...")
    inp.pointer_event(500, 500, 0)
    time.sleep(0.3)

    print("\n--- Key test ---")
    print("Typing 'hi' in 1 second...")
    time.sleep(1)
    for ch in [ord('h'), ord('i')]:
        inp.key_event(ch, True)
        time.sleep(0.05)
        inp.key_event(ch, False)
        time.sleep(0.05)

    print("\n--- Shift+H test ---")
    time.sleep(0.5)
    inp.key_event(0xFFE1, True)   # Shift down
    inp.key_event(ord('h'), True)
    inp.key_event(ord('h'), False)
    inp.key_event(0xFFE1, False)  # Shift up

    print("\n--- Ctrl+A test ---")
    time.sleep(1)
    inp.key_event(0xFFE3, True)   # Ctrl down
    inp.key_event(ord('a'), True)
    inp.key_event(ord('a'), False)
    inp.key_event(0xFFE3, False)  # Ctrl up

    print("\n--- Left click test ---")
    inp.pointer_event(400, 400, 1)  # left down
    time.sleep(0.05)
    inp.pointer_event(400, 400, 0)  # left up

    print("\n--- Scroll test ---")
    inp.pointer_event(400, 400, 8)   # scroll up
    inp.pointer_event(400, 400, 0)
    time.sleep(0.1)
    inp.pointer_event(400, 400, 16)  # scroll down
    inp.pointer_event(400, 400, 0)

    print("\nAll tests done!")
