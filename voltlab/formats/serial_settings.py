"""Observed COM settings in a user-selected CHI660E 21.02 CFG prefix."""

import struct

HEADER = (62080, 40)
PORT, SPEED = 0x218, 0x2C4
PREFIX = SPEED + 4


def fields(prefix):
    """Read only the saved settings. A CFG does not identify a live device."""
    if len(prefix) < PREFIX or struct.unpack_from("<II", prefix) != HEADER:
        raise ValueError("配置头不匹配或配置前缀不完整")
    port = struct.unpack_from("<i", prefix, PORT)[0]
    flag = struct.unpack_from("<i", prefix, SPEED)[0]
    if port <= 0 or flag not in (0, 1):
        raise ValueError("保存的端口号或速率标志异常")
    return port, flag


def saved_link(prefix):
    port, flag = fields(prefix)
    return dict(port=f"COM{port}", baud=(19200, 115200)[flag])
