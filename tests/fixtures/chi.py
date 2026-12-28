"""Create small CHI-style BIN buffers in memory without an instrument or a vendor file."""

import struct

import numpy as np

from voltlab.formats.chi_archive import MAGIC, NUMBER


def raw_record(key="CV", n=300, p=None, mode=0, cols=1, explicit=False, notes="说明", tail=b""):
    def field(text):
        b = text.encode("gb18030")
        return struct.pack("<I", len(b)) + b

    strings = field(key) + field("title") + field(notes) + bytes(14 * 4)
    strings += struct.pack("<I", 1) + field(notes) + struct.pack("<I", 0)
    u = np.zeros(335, dtype="<u4")
    u[[73, 91, 96, 98, 164]] = 1, NUMBER[key], n, n, mode
    u[17] = int(explicit)
    u[99:105] = 2026, 3, 1, 17, 54, 12
    a = u.view("<f4")
    a[185:194] = p if p is not None else [0.5, 0, 0.5, -0.1, 0.1, 0.004, 0, 2, 0.004]
    a[246] = 0.02
    a[291] = n
    d = np.arange(n * cols, dtype="<f4").reshape(n, cols)
    if explicit:
        d = np.column_stack([np.tile(np.arange(n, dtype="<f4")[:, None], (1, cols)) * 0.01, d])
    return MAGIC + strings + a.tobytes() + d.tobytes() + tail
