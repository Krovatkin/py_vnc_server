#!/usr/bin/env python3
"""Barebones VNC server implementing RFB 003.008 protocol.

Captures real screen via mss, injects input via pynput (or ctypes).
Listens on port 7777.

Connect with TigerVNC:
    vncviewer localhost:7777 -DotWhenNoCursor -RemoteResize

struct.pack/unpack format cheatsheet (! = network/big-endian):
    B = uint8      (1 byte)
    H = uint16     (2 bytes)
    I = uint32     (4 bytes)
    i = int32      (4 bytes, signed - used for encoding types)
    x = pad byte   (1 byte, ignored)
    Example: "!BxxI" = uint8 + 2 pad bytes + uint32 = 7 bytes
"""

import socket
import struct
import logging
import os

# Set DISPLAY early, before pynput import (it reads DISPLAY at import time on Linux)
if "DISPLAY" not in os.environ:
    os.environ["DISPLAY"] = ":1"

import mss

# Input backend: swap these to switch between pynput and ctypes
from input_pynput import create_input
# from input_ctypes import create_input  # zero-dep alternative

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("vnc")

BPP = 4  # bytes per pixel (32-bit BGRA)
PORT = 7777
SERVER_NAME = b"vnc_mvp"
ENC_CURSOR = -239  # cursor pseudo-encoding

# 16x16 arrow cursor: 1=white, 2=black outline, 0=transparent
_CURSOR_PATTERN = [
    "2000000000000000",
    "2200000000000000",
    "2120000000000000",
    "2112000000000000",
    "2111200000000000",
    "2111120000000000",
    "2111112000000000",
    "2111111200000000",
    "2111111120000000",
    "2111112220000000",
    "2111120000000000",
    "2121112000000000",
    "2021112000000000",
    "0002111200000000",
    "0002111200000000",
    "0000222000000000",
]
_CW, _CH = 16, 16
_CURSOR_PIXELS = bytearray(_CW * _CH * 4)
_CURSOR_MASK = bytearray(((_CW + 7) // 8) * _CH)
for _y, _row in enumerate(_CURSOR_PATTERN):
    for _x, _ch in enumerate(_row):
        if _ch != "0":
            _off = (_y * _CW + _x) * 4
            _CURSOR_PIXELS[_off:_off+4] = b"\xff\xff\xff\xff" if _ch == "1" else b"\x00\x00\x00\xff"
            _CURSOR_MASK[_y * ((_CW + 7) // 8) + _x // 8] |= 0x80 >> (_x % 8)


# --- VNC protocol ---

def grab_screen(sct):
    """Capture screen via mss. Returns raw BGRA bytes."""
    monitor = sct.monitors[1]
    img = sct.grab(monitor)
    return img.raw


def recv_exact(conn, n):
    """Receive exactly n bytes from socket."""
    data = b""
    while len(data) < n:
        chunk = conn.recv(n - len(data))
        if not chunk:
            raise ConnectionError("Client disconnected")
        data += chunk
    return data


def do_handshake(conn, width, height):
    """Perform RFB handshake. Supports both 003.003 and 003.008 clients."""
    # 1. Version negotiation - advertise 003.008 but accept 003.003+
    conn.sendall(b"RFB 003.008\n")
    client_version = recv_exact(conn, 12)
    log.info("Client version: %s", client_version.strip())

    # Parse client version (e.g. "RFB 003.003\n" -> minor=3)
    minor = int(client_version[8:11])

    # 2. Security handshake - different for 003.003 vs 003.007+
    if minor >= 7:
        # 003.007/003.008: send list of security types
        conn.sendall(b"\x01\x01")  # 1 type: None(1)
        selected = recv_exact(conn, 1)
        if selected != b"\x01":
            log.error("Client selected unsupported security type: %r", selected)
            return False
    else:
        # 003.003: send single security type as u32
        conn.sendall(struct.pack("!I", 1))  # None(1)
        # Client doesn't respond - just proceeds

    log.info("Security: None (version 003.%03d)", minor)

    # 3. SecurityResult - always send it (some clients expect it even for 003.003)
    conn.sendall(struct.pack("!I", 0))  # OK

    # 4. ClientInit
    shared = recv_exact(conn, 1)
    log.info("Shared flag: %d", shared[0])

    # 5. ServerInit
    pixel_format = struct.pack(
        "!BBBBHHHBBBxxx",
        32, 24, 0, 1,        # bpp, depth, big-endian, true-color
        255, 255, 255,        # r/g/b max
        16, 8, 0,             # r/g/b shift (BGRA layout)
    )
    name_bytes = SERVER_NAME
    server_init = struct.pack("!HH", width, height) + pixel_format + struct.pack("!I", len(name_bytes)) + name_bytes
    conn.sendall(server_init)
    log.info("ServerInit sent: %dx%d", width, height)
    return True


def handle_client(conn, sct, xinput, width, height):
    """Handle client message loop after handshake."""
    # Server native format: BGRA (rshift=16, gshift=8, bshift=0)
    # If client requests different format, we swap bytes
    need_rb_swap = False
    client_wants_cursor = False
    cursor_sent = False

    while True:
        msg_type = recv_exact(conn, 1)[0]

        if msg_type == 0:  # SetPixelFormat
            data = recv_exact(conn, 19)  # 3 padding + 16 pixel format
            pf = data[3:]  # skip padding
            bpp, depth, be, tc = struct.unpack("!BBBB", pf[:4])
            rmax, gmax, bmax = struct.unpack("!HHH", pf[4:10])
            rs, gs, bs = struct.unpack("!BBB", pf[10:13])
            log.info("SetPixelFormat: bpp=%d depth=%d be=%d tc=%d r(%d<<%d) g(%d<<%d) b(%d<<%d)",
                     bpp, depth, be, tc, rmax, rs, gmax, gs, bmax, bs)
            # mss gives BGRA: byte0=B, byte1=G, byte2=R, byte3=A (rshift=16, bshift=0)
            # If client wants rshift=0 (RGBA), we need to swap R and B
            need_rb_swap = (rs == 0 and bs == 16)
            if need_rb_swap:
                log.info("Client wants RGBA - will swap R/B channels")

        elif msg_type == 2:  # SetEncodings
            data = recv_exact(conn, 3)
            count = struct.unpack("!xH", data)[0]
            enc_data = recv_exact(conn, count * 4)
            encodings = struct.unpack(f"!{count}i", enc_data)
            log.info("SetEncodings: %s", encodings)
            if ENC_CURSOR in encodings:
                client_wants_cursor = True
                cursor_sent = False  # re-send on next frame

        elif msg_type == 3:  # FramebufferUpdateRequest
            data = recv_exact(conn, 9)
            incremental, x, y, w, h = struct.unpack("!BHHHH", data)
            log.info("FBUpdateReq: incr=%d %dx%d+%d+%d", incremental, w, h, x, y)

            framebuffer = grab_screen(sct)
            if need_rb_swap:
                fb = bytearray(framebuffer)
                fb[0::4], fb[2::4] = fb[2::4], fb[0::4]
                framebuffer = bytes(fb)

            # Build update: screen rect + optional cursor rect
            num_rects = 1
            cursor_data = b""
            if client_wants_cursor and not cursor_sent:
                num_rects = 2
                cpx = bytes(_CURSOR_PIXELS)
                if need_rb_swap:
                    cpx = bytearray(cpx)
                    cpx[0::4], cpx[2::4] = cpx[2::4], cpx[0::4]
                    cpx = bytes(cpx)
                # Cursor rect: hotspot as x,y; size as w,h; encoding=-239
                cursor_data = struct.pack("!HHHHi", 0, 0, _CW, _CH, ENC_CURSOR) + cpx + bytes(_CURSOR_MASK)
                cursor_sent = True
                log.info("Sending cursor (%dx%d)", _CW, _CH)

            header = struct.pack("!BxH", 0, num_rects)
            rect_header = struct.pack("!HHHHi", 0, 0, width, height, 0)
            conn.sendall(header + rect_header + framebuffer + cursor_data)

        elif msg_type == 4:  # KeyEvent
            data = recv_exact(conn, 7)
            down, keysym = struct.unpack("!BxxI", data)
            log.info("KeyEvent: down=%d keysym=0x%x", down, keysym)
            xinput.key_event(keysym, down)

        elif msg_type == 5:  # PointerEvent
            data = recv_exact(conn, 5)
            buttons, x, y = struct.unpack("!BHH", data)
            log.info("PointerEvent: btn=%d x=%d y=%d", buttons, x, y)
            xinput.pointer_event(x, y, buttons)

        elif msg_type == 6:  # ClientCutText
            data = recv_exact(conn, 7)  # 3 padding + 4 length
            length = struct.unpack("!xxxI", data)[0]
            recv_exact(conn, length)
            log.info("ClientCutText: %d bytes (ignored)", length)

        else:
            log.warning("Unknown message type: %d", msg_type)
            break


def main():
    display = os.environ.get("DISPLAY", ":1")
    log.info("Using DISPLAY=%s", display)

    xinput = create_input(display)
    sct = mss.mss()
    monitor = sct.monitors[1]
    width, height = monitor["width"], monitor["height"]
    log.info("Screen capture ready: %dx%d", width, height)

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("0.0.0.0", PORT))
    server.listen(1)
    log.info("VNC server listening on 0.0.0.0:%d", PORT)

    while True:
        conn, addr = server.accept()
        log.info("Client connected from %s", addr)
        try:
            if do_handshake(conn, width, height):
                handle_client(conn, sct, xinput, width, height)
        except ConnectionError as e:
            log.info("Client disconnected: %s", e)
        except Exception as e:
            log.error("Error: %s", e, exc_info=True)
        finally:
            conn.close()
            log.info("Connection closed, waiting for next client...")


if __name__ == "__main__":
    main()
