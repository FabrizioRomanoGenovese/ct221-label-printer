"""TSPL over USB or Bluetooth for the CLabel CT221B. See NOTES.md.

Bluetooth is a plain RFCOMM socket on channel 1: no pairing, no PIN.
"""
import contextlib
import socket
import subprocess
import time

VENDOR, PRODUCT = 0x28E9, 0x0290
DOTS_PER_MM = 8  # 203 dpi
HEAD_DOTS = 384  # 48 mm, measured: starts at the left edge of the label
NAME = "CT221B"


class PrinterError(Exception):
    pass


def pack(gray, stride, width, height):
    """8-bit grayscale -> TSPL bitmap (bit 1 = white), cropped to the head.

    Returns (bytes per row, data).
    """
    width = min(width, HEAD_DOTS)
    row_bytes = (width + 7) // 8
    out = bytearray(b"\xff" * (row_bytes * height))
    for y in range(height):
        row = gray[y * stride:y * stride + width]
        for x, value in enumerate(row):
            if value < 128:
                out[y * row_bytes + x // 8] &= ~(0x80 >> x % 8) & 0xFF
    return row_bytes, bytes(out)


def job(gray, stride, width, height, copies=1, density=8):
    row_bytes, data = pack(gray, stride, width, height)
    head = (f"SIZE {width // DOTS_PER_MM} mm,{height // DOTS_PER_MM} mm\r\n"
            f"GAP 2 mm,0 mm\r\nDENSITY {density}\r\nSPEED 3\r\nCLS\r\n"
            f"BITMAP 0,0,{row_bytes},{height},1,").encode()
    return head + data + f"\r\nPRINT 1,{copies}\r\n".encode()


def _usb_device():
    import usb.core

    return usb.core.find(idVendor=VENDOR, idProduct=PRODUCT)


def find_bluetooth(scan_seconds=10):
    """Address of a nearby CT221B, or None."""
    def known():
        out = subprocess.run(["bluetoothctl", "devices"], capture_output=True,
                             text=True, timeout=10).stdout
        for line in out.splitlines():
            parts = line.split(maxsplit=2)
            if len(parts) == 3 and parts[2].startswith(NAME):
                return parts[1]

    try:
        address = known()
        if not address:
            subprocess.run(["bluetoothctl", "--timeout", str(scan_seconds),
                            "scan", "on"], capture_output=True,
                           timeout=scan_seconds + 10)
            address = known()
    except (OSError, subprocess.TimeoutExpired) as e:
        raise PrinterError(f"Could not search for Bluetooth devices: {e}") from e
    return address


@contextlib.contextmanager
def connect(mode="auto", address=None):
    """Yield send(payload, seconds_to_print). mode: auto, usb or bluetooth."""
    device = _usb_device() if mode in ("auto", "usb") else None
    if device is not None:
        import usb.core

        def send(payload, seconds=0):
            try:
                device.write(0x01, payload, timeout=60000)
            except usb.core.USBError as e:
                raise PrinterError(f"USB error: {e}") from e

        yield send
        return
    if mode == "usb":
        raise PrinterError("Printer not found on USB. Is it switched on and "
                           "the cable connected?")
    if not address:
        raise PrinterError("No printer on USB, and no Bluetooth printer chosen "
                           "yet. Use Printer ▸ Find Bluetooth printer.")
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM,
                       socket.BTPROTO_RFCOMM) as link:
        link.settimeout(60)
        pending = [0.0]  # when the printer should have finished

        def send(payload, seconds=0):
            try:
                link.sendall(payload)
            except OSError as e:
                raise PrinterError(f"Bluetooth error: {e}") from e
            pending[0] = max(pending[0], time.monotonic()) + seconds

        try:
            link.connect((address, 1))
        except OSError as e:
            raise PrinterError(f"Could not reach the printer over Bluetooth "
                               f"({e}). Is it on, and not in use by a phone?"
                               ) from e
        yield send
        # Closing straight away can cut off data still on its way.
        time.sleep(max(1.0, pending[0] - time.monotonic()))
