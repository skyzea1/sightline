"""Export the isolated UI test buffers for visual review on the runner."""
import base64
from pathlib import Path
import struct
import sys
import zlib


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


for name in ["bar", "card", "pop", "native", "settings", "wide"]:
    raw = (Path(sys.argv[1]) / (name + ".rgba")).read_bytes()
    w, h = struct.unpack("<II", raw[:8])
    assert len(raw) == 8 + 4 * w * h and w > 0 and h > 0
    data = b"".join(b"\0" + raw[i:i + w * 4] for i in range(8, len(raw), w * 4))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(data)) + chunk(b"IEND", b"")
    print("PNG", name, base64.b64encode(png).decode("ascii"))
