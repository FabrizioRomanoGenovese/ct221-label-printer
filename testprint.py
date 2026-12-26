#!/usr/bin/env python3
"""Print one test label on a CLabel CT221B. USB needs pyusb, Bluetooth only the standard library.

usage: testprint.py usb [WxH]
       testprint.py bt AA:BB:CC:DD:EE:FF [channel] [WxH]
WxH is the label size in mm, default 40x30.
"""
import socket
import sys

DOTS_PER_MM = 8  # 203 dpi
HEAD_DOTS = 384  # 48 mm printable width


def job(w_mm, h_mm):
    """TSPL job: a black frame plus a solid square in the top-left corner."""
    w, h = min(w_mm * DOTS_PER_MM, HEAD_DOTS), h_mm * DOTS_PER_MM
    row_bytes = w // 8
    data = bytearray(b"\xff" * (row_bytes * h))  # bit 1 = white, 0 = black
    for y in range(h):
        for x in range(w):
            frame = 8 <= x < w - 8 and 8 <= y < h - 8 and (
                x < 12 or x >= w - 12 or y < 12 or y >= h - 12)
            corner = 24 <= x < 72 and 24 <= y < 72
            if frame or corner:
                data[y * row_bytes + x // 8] &= ~(0x80 >> x % 8) & 0xFF
    head = (f"SIZE {w_mm} mm,{h_mm} mm\r\nGAP 2 mm,0 mm\r\nDENSITY 8\r\n"
            f"SPEED 3\r\nCLS\r\nBITMAP 0,0,{row_bytes},{h},1,").encode()
    return head + bytes(data) + b"\r\nPRINT 1,1\r\n"


def main(argv):
    size = (40, 30)
    if argv and "x" in argv[-1] and argv[-1].replace("x", "").isdigit():
        size = tuple(map(int, argv.pop().split("x")))
    if argv[:1] == ["usb"]:
        import usb.core
        dev = usb.core.find(idVendor=0x28E9, idProduct=0x0290)
        if dev is None:
            sys.exit("CT221B not found on USB")
        dev.write(0x01, b"\x1b!?")  # TSPL status request
        try:
            print("status:", bytes(dev.read(0x81, 64, timeout=1000)).hex())
        except usb.core.USBTimeoutError:
            print("status: no reply")
        print("sent", dev.write(0x01, job(*size), timeout=10000), "bytes")
    elif argv[:1] == ["bt"] and len(argv) > 1:
        with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM,
                           socket.BTPROTO_RFCOMM) as s:
            s.settimeout(20)
            s.connect((argv[1], int(argv[2]) if len(argv) > 2 else 1))
            s.sendall(job(*size))
            input("Sent. Press Enter after the label stops moving. ")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
