#!/usr/bin/env python3
"""Cross-platform input injection via ctypes.

Supports X11 (Linux) via XTest and macOS via CoreGraphics.
No external dependencies - uses only system libraries.

VNC keysyms are X11 keysyms. On macOS we need to map them to CGKeyCode.
"""

import ctypes
import ctypes.util
import platform
import logging
import sys

log = logging.getLogger("xinput")

SYSTEM = platform.system()


# --- Common VNC keysym constants (X11 keysyms) ---
# Modifiers
XK_Shift_L = 0xFFE1
XK_Shift_R = 0xFFE2
XK_Control_L = 0xFFE3
XK_Control_R = 0xFFE4
XK_Alt_L = 0xFFE9
XK_Alt_R = 0xFFEA
XK_Super_L = 0xFFEB
XK_Super_R = 0xFFEC
XK_Meta_L = 0xFFE7
XK_Meta_R = 0xFFE8
# Special keys
XK_Return = 0xFF0D
XK_Escape = 0xFF1B
XK_BackSpace = 0xFF08
XK_Tab = 0xFF09
XK_Delete = 0xFFFF
XK_Home = 0xFF50
XK_End = 0xFF57
XK_Page_Up = 0xFF55
XK_Page_Down = 0xFF56
XK_Left = 0xFF51
XK_Up = 0xFF52
XK_Right = 0xFF53
XK_Down = 0xFF54
XK_F1 = 0xFFBE
XK_Caps_Lock = 0xFFE5
XK_space = 0x0020


# =============================================================================
# Linux / X11 implementation
# =============================================================================

class XInputLinux:
    """Inject keyboard and mouse events via XTest extension (Linux/X11)."""

    def __init__(self, display_name=None):
        import os
        self._xlib = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11"))
        self._xtst = ctypes.cdll.LoadLibrary(ctypes.util.find_library("Xtst"))

        self._xlib.XOpenDisplay.restype = ctypes.c_void_p
        self._xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        dpy_arg = display_name.encode() if display_name else None
        self._dpy = self._xlib.XOpenDisplay(dpy_arg)
        if not self._dpy:
            raise RuntimeError(f"Cannot open X display: {display_name or os.environ.get('DISPLAY')}")

        self._xlib.XKeysymToKeycode.restype = ctypes.c_ubyte
        self._xlib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]

        self._xtst.XTestFakeKeyEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong
        ]
        self._xtst.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong
        ]
        self._xtst.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong
        ]

        self._button_mask = 0
        log.info("XInputLinux initialized on display %s", display_name or os.environ.get("DISPLAY"))

    def key_event(self, keysym, down):
        keycode = self._xlib.XKeysymToKeycode(self._dpy, keysym)
        if keycode == 0:
            log.warning("No keycode for keysym 0x%x", keysym)
            return
        self._xtst.XTestFakeKeyEvent(self._dpy, keycode, int(down), 0)
        self._xlib.XFlush(self._dpy)

    def pointer_event(self, x, y, button_mask):
        self._xtst.XTestFakeMotionEvent(self._dpy, -1, x, y, 0)
        changed = self._button_mask ^ button_mask
        for bit in range(8):
            if changed & (1 << bit):
                self._xtst.XTestFakeButtonEvent(self._dpy, bit + 1, int(bool(button_mask & (1 << bit))), 0)
        self._button_mask = button_mask
        self._xlib.XFlush(self._dpy)


# =============================================================================
# macOS / CoreGraphics implementation
# =============================================================================

# macOS virtual keycodes (subset - from Events.h / Carbon)
_VNC_KEYSYM_TO_MAC_KEYCODE = {
    # Letters (lowercase VNC keysyms = ASCII)
    ord('a'): 0x00, ord('s'): 0x01, ord('d'): 0x02, ord('f'): 0x03,
    ord('h'): 0x04, ord('g'): 0x05, ord('z'): 0x06, ord('x'): 0x07,
    ord('c'): 0x08, ord('v'): 0x09, ord('b'): 0x0B, ord('q'): 0x0C,
    ord('w'): 0x0D, ord('e'): 0x0E, ord('r'): 0x0F, ord('y'): 0x10,
    ord('t'): 0x11, ord('1'): 0x12, ord('2'): 0x13, ord('3'): 0x14,
    ord('4'): 0x15, ord('6'): 0x16, ord('5'): 0x17, ord('='): 0x18,
    ord('9'): 0x19, ord('7'): 0x1A, ord('-'): 0x1B, ord('8'): 0x1C,
    ord('0'): 0x1D, ord(']'): 0x1E, ord('o'): 0x1F, ord('u'): 0x20,
    ord('['): 0x21, ord('i'): 0x22, ord('p'): 0x23, ord('l'): 0x25,
    ord('j'): 0x26, ord("'"): 0x27, ord('k'): 0x28, ord(';'): 0x29,
    ord('\\'): 0x2A, ord(','): 0x2B, ord('/'): 0x2C, ord('n'): 0x2D,
    ord('m'): 0x2E, ord('.'): 0x2F, ord('`'): 0x32,
    # Uppercase letters map to same keycodes (shift is sent separately)
    ord('A'): 0x00, ord('S'): 0x01, ord('D'): 0x02, ord('F'): 0x03,
    ord('H'): 0x04, ord('G'): 0x05, ord('Z'): 0x06, ord('X'): 0x07,
    ord('C'): 0x08, ord('V'): 0x09, ord('B'): 0x0B, ord('Q'): 0x0C,
    ord('W'): 0x0D, ord('E'): 0x0E, ord('R'): 0x0F, ord('Y'): 0x10,
    ord('T'): 0x11, ord('O'): 0x1F, ord('U'): 0x20, ord('I'): 0x22,
    ord('P'): 0x23, ord('L'): 0x25, ord('J'): 0x26, ord('K'): 0x28,
    ord('N'): 0x2D, ord('M'): 0x2E,
    # Shifted symbols -> same keycode as base key
    ord('!'): 0x12, ord('@'): 0x13, ord('#'): 0x14, ord('$'): 0x15,
    ord('^'): 0x16, ord('%'): 0x17, ord('+'): 0x18, ord('('): 0x19,
    ord('&'): 0x1A, ord('_'): 0x1B, ord('*'): 0x1C, ord(')'): 0x1D,
    ord('}'): 0x1E, ord('{'): 0x21, ord('"'): 0x27, ord(':'): 0x29,
    ord('|'): 0x2A, ord('<'): 0x2B, ord('?'): 0x2C, ord('>'): 0x2F,
    ord('~'): 0x32,
    # Special keys
    XK_Return: 0x24, XK_Tab: 0x30, XK_space: 0x31, XK_BackSpace: 0x33,
    XK_Escape: 0x35, XK_Delete: 0x75,
    XK_Home: 0x73, XK_End: 0x77, XK_Page_Up: 0x74, XK_Page_Down: 0x79,
    XK_Left: 0x7B, XK_Right: 0x7C, XK_Down: 0x7D, XK_Up: 0x7E,
    # Modifiers
    XK_Shift_L: 0x38, XK_Shift_R: 0x3C,
    XK_Control_L: 0x3B, XK_Control_R: 0x3E,
    XK_Alt_L: 0x3A, XK_Alt_R: 0x3D,      # Option
    XK_Super_L: 0x37, XK_Super_R: 0x36,   # Command
    XK_Meta_L: 0x37, XK_Meta_R: 0x36,     # Command (alias)
    XK_Caps_Lock: 0xE5 & 0xFF,  # actually 0x39
}
# Fix Caps Lock
_VNC_KEYSYM_TO_MAC_KEYCODE[XK_Caps_Lock] = 0x39

# F1-F12
for i in range(12):
    _VNC_KEYSYM_TO_MAC_KEYCODE[XK_F1 + i] = 0x7A + i if i == 0 else (
        [0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D, 0x67, 0x6F][i]
    )


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class XInputMac:
    """Inject keyboard and mouse events via CoreGraphics (macOS)."""

    def __init__(self):
        self._cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")

        # CGEventCreateKeyboardEvent(source, keycode, keydown) -> CGEventRef
        self._cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        self._cg.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]

        # CGEventPost(tap, event)
        self._cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]

        # CGEventCreateMouseEvent(source, mouseType, mouseCursorPosition, mouseButton) -> CGEventRef
        self._cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        self._cg.CGEventCreateMouseEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, CGPoint, ctypes.c_uint32
        ]

        # CFRelease
        self._cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self._cf.CFRelease.argtypes = [ctypes.c_void_p]

        # CGEventCreateScrollWheelEvent(source, units, wheelCount, wheel1, ...) -> CGEventRef
        self._cg.CGEventCreateScrollWheelEvent.restype = ctypes.c_void_p
        self._cg.CGEventCreateScrollWheelEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int32
        ]

        self._button_mask = 0
        log.info("XInputMac initialized")

    def key_event(self, keysym, down):
        keycode = _VNC_KEYSYM_TO_MAC_KEYCODE.get(keysym)
        if keycode is None:
            # Try ASCII range directly
            if 0x20 <= keysym <= 0x7E:
                log.warning("Unmapped ASCII keysym 0x%x '%s'", keysym, chr(keysym))
            else:
                log.warning("No macOS keycode for keysym 0x%x", keysym)
            return
        event = self._cg.CGEventCreateKeyboardEvent(None, keycode, bool(down))
        if event:
            self._cg.CGEventPost(0, event)  # 0 = kCGHIDEventTap
            self._cf.CFRelease(event)

    def pointer_event(self, x, y, button_mask):
        point = CGPoint(float(x), float(y))

        # Determine current mouse event type
        left_down = bool(button_mask & 1)
        right_down = bool(button_mask & 4)
        left_was = bool(self._button_mask & 1)
        right_was = bool(self._button_mask & 4)

        if left_down != left_was:
            etype = 1 if left_down else 2  # kCGEventLeftMouseDown / Up
            ev = self._cg.CGEventCreateMouseEvent(None, etype, point, 0)
            if ev:
                self._cg.CGEventPost(0, ev)
                self._cf.CFRelease(ev)
        elif right_down != right_was:
            etype = 3 if right_down else 4  # kCGEventRightMouseDown / Up
            ev = self._cg.CGEventCreateMouseEvent(None, etype, point, 1)
            if ev:
                self._cg.CGEventPost(0, ev)
                self._cf.CFRelease(ev)
        else:
            # Mouse move (or drag)
            if left_down:
                etype = 6  # kCGEventLeftMouseDragged
            elif right_down:
                etype = 7  # kCGEventRightMouseDragged
            else:
                etype = 5  # kCGEventMouseMoved
            ev = self._cg.CGEventCreateMouseEvent(None, etype, point, 0)
            if ev:
                self._cg.CGEventPost(0, ev)
                self._cf.CFRelease(ev)

        # Scroll wheel: VNC button 3 = scroll up (X11 button 4), button 4 = scroll down (X11 button 5)
        scroll_up = (button_mask & 8) and not (self._button_mask & 8)
        scroll_down = (button_mask & 16) and not (self._button_mask & 16)
        if scroll_up or scroll_down:
            delta = 5 if scroll_up else -5
            ev = self._cg.CGEventCreateScrollWheelEvent(None, 0, 1, delta)
            if ev:
                self._cg.CGEventPost(0, ev)
                self._cf.CFRelease(ev)

        self._button_mask = button_mask



# =============================================================================
# Factory
# =============================================================================

def create_input(display_name=None):
    """Create platform-appropriate input handler."""
    if SYSTEM == "Linux":
        return XInputLinux(display_name)
    elif SYSTEM == "Darwin":
        return XInputMac()
    else:
        raise RuntimeError(f"Unsupported platform: {SYSTEM}")


# =============================================================================
# Test
# =============================================================================

if __name__ == "__main__":
    import time

    logging.basicConfig(level=logging.INFO)

    print(f"Platform: {SYSTEM}")
    inp = create_input()

    print("\n--- Test 1: Mouse move ---")
    print("Moving mouse to (100, 100) in 1 second...")
    time.sleep(1)
    inp.pointer_event(100, 100, 0)
    time.sleep(0.5)
    print("Moving mouse to (500, 500)...")
    inp.pointer_event(500, 500, 0)
    time.sleep(0.5)

    print("\n--- Test 2: Key press ---")
    print("Typing 'hi' in 1 second (make sure a text field is focused)...")
    time.sleep(1)
    for keysym in [ord('h'), ord('i')]:
        inp.key_event(keysym, True)
        time.sleep(0.05)
        inp.key_event(keysym, False)
        time.sleep(0.05)

    print("\n--- Test 3: Shift+key (capital H) ---")
    print("Typing 'H' with shift...")
    time.sleep(0.5)
    inp.key_event(XK_Shift_L, True)
    time.sleep(0.05)
    inp.key_event(ord('h'), True)
    time.sleep(0.05)
    inp.key_event(ord('h'), False)
    time.sleep(0.05)
    inp.key_event(XK_Shift_L, False)

    print("\n--- Test 4: Ctrl+A (select all) ---")
    print("Sending Ctrl+A in 1 second...")
    time.sleep(1)
    inp.key_event(XK_Control_L, True)
    time.sleep(0.05)
    inp.key_event(ord('a'), True)
    time.sleep(0.05)
    inp.key_event(ord('a'), False)
    time.sleep(0.05)
    inp.key_event(XK_Control_L, False)

    print("\nDone! Check if input events were received.")
