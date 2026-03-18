#!/usr/bin/env python3
"""Automated VNC protocol test client.

Connects to VNC server, validates RFB handshake, requests framebuffer,
verifies pixel data, and saves frame as PNG.
"""

import socket
import struct
import sys
from PIL import Image

HOST = "localhost"  # via SSH tunnel to ado
PORT = 7777
BPP = 4


def recv_exact(sock, n):
    """Receive exactly n bytes."""
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError(f"Disconnected after {len(data)}/{n} bytes")
        data += chunk
    return data


def test_handshake(sock):
    """Validate full RFB handshake. Returns (width, height, pixel_info)."""
    # 1. Receive server version
    version = recv_exact(sock, 12)
    assert version == b"RFB 003.008\n", f"Bad server version: {version!r}"
    print(f"  Server version: {version.strip().decode()}")

    # 2. Send client version
    sock.sendall(b"RFB 003.008\n")

    # 3. Receive security types
    num_types = recv_exact(sock, 1)[0]
    assert num_types > 0, "Server offered 0 security types (connection refused)"
    types = recv_exact(sock, num_types)
    assert 1 in types, f"Server doesn't support None security: {list(types)}"
    print(f"  Security types: {list(types)}")

    # 4. Select None security
    sock.sendall(b"\x01")

    # 5. Receive SecurityResult
    result = struct.unpack("!I", recv_exact(sock, 4))[0]
    assert result == 0, f"Security failed: {result}"
    print("  Security: OK")

    # 6. Send ClientInit (shared=1)
    sock.sendall(b"\x01")

    # 7. Receive ServerInit
    si_header = recv_exact(sock, 4)
    w, h = struct.unpack("!HH", si_header)
    pixel_format = recv_exact(sock, 16)
    name_len = struct.unpack("!I", recv_exact(sock, 4))[0]
    name = recv_exact(sock, name_len).decode()
    print(f"  ServerInit: {w}x{h}, name={name!r}")

    bpp, depth, be, tc = struct.unpack("!BBBB", pixel_format[:4])
    rmax, gmax, bmax = struct.unpack("!HHH", pixel_format[4:10])
    rshift, gshift, bshift = struct.unpack("!BBB", pixel_format[10:13])
    print(f"  Pixel format: bpp={bpp} depth={depth} be={be} tc={tc}")
    print(f"  Colors: R(max={rmax},shift={rshift}) G(max={gmax},shift={gshift}) B(max={bmax},shift={bshift})")

    assert bpp == 32, f"BPP mismatch: {bpp} != 32"

    pixel_info = {"rshift": rshift, "gshift": gshift, "bshift": bshift}
    return w, h, pixel_info


def test_framebuffer(sock, width, height):
    """Request and validate framebuffer update. Returns raw pixels."""
    # Send FramebufferUpdateRequest (full screen, non-incremental)
    req = struct.pack("!BBHHHH", 3, 0, 0, 0, width, height)
    sock.sendall(req)
    print("  Sent FramebufferUpdateRequest")

    # Receive FramebufferUpdate header
    header = recv_exact(sock, 4)
    msg_type, num_rects = struct.unpack("!BxH", header)
    assert msg_type == 0, f"Expected msg type 0, got {msg_type}"
    assert num_rects >= 1, f"Expected >= 1 rectangles, got {num_rects}"
    print(f"  FramebufferUpdate: {num_rects} rectangle(s)")

    # Receive rectangle header
    rect_header = recv_exact(sock, 12)
    rx, ry, rw, rh, encoding = struct.unpack("!HHHHi", rect_header)
    print(f"  Rectangle: x={rx} y={ry} w={rw} h={rh} encoding={encoding}")
    assert encoding == 0, f"Expected Raw encoding (0), got {encoding}"

    # Receive pixel data
    expected_size = rw * rh * BPP
    print(f"  Receiving {expected_size:,} bytes of pixel data...")
    pixels = recv_exact(sock, expected_size)
    assert len(pixels) == expected_size, f"Got {len(pixels)} bytes, expected {expected_size}"
    print(f"  Received {len(pixels):,} bytes OK")

    return pixels


def check_not_blank(pixels, width, height, pixel_info):
    """Verify the frame isn't all one color (basic sanity check)."""
    rshift = pixel_info["rshift"]
    gshift = pixel_info["gshift"]
    bshift = pixel_info["bshift"]

    # Sample 100 pixels across the image
    unique_colors = set()
    for i in range(100):
        x = (i * 17) % width
        y = (i * 31) % height
        offset = (y * width + x) * BPP
        val = struct.unpack_from("<I", pixels, offset)[0]
        r = (val >> rshift) & 0xFF
        g = (val >> gshift) & 0xFF
        b = (val >> bshift) & 0xFF
        unique_colors.add((r, g, b))

    print(f"  Unique colors sampled: {len(unique_colors)}")
    if len(unique_colors) == 1:
        color = list(unique_colors)[0]
        print(f"  WARNING: Entire frame is one color: {color}")
        return False
    print(f"  Frame has visual content (not blank)")
    return True


def save_png(pixels, width, height, filename="frame.png"):
    """Save BGRA framebuffer as PNG using Pillow."""
    data = bytearray(pixels)
    # Swap B and R channels: BGRA -> RGBA
    data[0::4], data[2::4] = data[2::4], data[0::4]
    img = Image.frombytes("RGBA", (width, height), bytes(data))
    img = img.convert("RGB")  # drop alpha (mss sets it to 0 on X11)
    img.save(filename)
    print(f"  Saved frame to {filename}")


def main():
    print(f"Connecting to {HOST}:{PORT}...")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(30)
    sock.connect((HOST, PORT))
    print("Connected!")

    try:
        print("\n--- Handshake ---")
        width, height, pixel_info = test_handshake(sock)

        print("\n--- Framebuffer ---")
        pixels = test_framebuffer(sock, width, height)

        print("\n--- Visual Check ---")
        has_content = check_not_blank(pixels, width, height, pixel_info)

        print("\n--- Save PNG ---")
        save_png(pixels, width, height)

        print("\n" + "=" * 40)
        if has_content:
            print("RESULT: PASS - Handshake + framebuffer capture OK!")
            return 0
        else:
            print("RESULT: WARN - Frame captured but appears blank")
            return 0  # still a protocol success

    except Exception as e:
        print(f"\nRESULT: FAIL - {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        sock.close()


if __name__ == "__main__":
    sys.exit(main())
