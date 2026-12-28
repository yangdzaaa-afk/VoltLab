"""Read an isolated host-side CHI660E 21.02 request from a recording.

No writer or hardware interface. The echo belongs to the opposite direction.
Input must be delimited by the recorder, not by searching measurement bytes.
"""

import struct
from dataclasses import dataclass

# 0x7CA290: number of little-endian payload words, indexed by command slot.
# -1 jumps to the common return without a length field. It is NOT a valid
# zero-word request. These positions are deliberately unsupported.
# fmt: off
WORDS = (
    1, 0, 0, 1, 1, 2, 3, 2, 3, 2, 1, 1, 1, 37, 5, 37,
    37, 37, 1, 37, 37, 37, 37, 3, 37, 10, 37, 37, 37, 37, 37, 0,
    0, 1, 1, 0, -1, -1, 0, 0, 1, 0, -1, 1, -1, -1, 1, 0,
    0, 0, 0, 37, 37, 12, 12, 37, 37, 1, 12, 12, 4, 37, 0, 0,
    2, 0, -1, 0, 37, 56, 56, 56, 37, 9, 1, 25, 43, 1, 8, -1,
    30, 152, 152, 1, 1, 152, 1, 1, 152, 2, 5, 1, 1, 1, 1, 1,
    1, 0, 7, 17, 17, 0, 0, 1, -1, -1, -1, -1, -1, -1, -1, 2,
    2, -1, -1, -1, 1, 1, 1, -1, 1, 1, 3, 3, -1, -1, 2, -1,
    7, -1, -1, 6, 9, 6, 1, -1, -1, -1, -1, 0, -1, -1, -1, -1,
    -1, 1,
)
# fmt: on


@dataclass(frozen=True, slots=True)
class Request:
    slot: int
    words: tuple[int, ...]


def inspect_request(tx: bytes, echo: bytes) -> Request:
    """Validate one host transaction including its two outbound handshake bytes."""
    if type(tx) is not bytes or type(echo) is not bytes:
        raise TypeError("发送记录和回显必须分别提供为字节串")
    if echo != b"\x55\xaa" or tx[:2] != echo:
        raise ValueError("双字节回显不匹配，不能识别指令")
    if len(tx) < 6:
        raise ValueError("未记录完整的指令号和长度")
    slot, count = struct.unpack_from("<HH", tx, 2)
    if slot >= len(WORDS) or WORDS[slot] < 0:
        raise ValueError("该槽位没有已核对的长度字段")
    if WORDS[slot] != count:
        raise ValueError("参数字数与已核对的指令布局不符")
    if len(tx) != 6 + 2 * count:
        raise ValueError("发送记录已截断或含有额外字节")
    return Request(slot, struct.unpack_from(f"<{count}H", tx, 6))


@dataclass(frozen=True, slots=True)
class OpenCircuitFields:
    """Decoded numeric fields, not a claim about firmware or cell state."""

    count_field: int
    mode: int
    width: int


def open_circuit_fields(request: Request) -> OpenCircuitFields:
    """Read the shared 37-word layout only for the verified OCPT dispatch."""
    if request.slot != 26 or len(request.words) != 37:
        raise ValueError("请提供 OCPT 指令记录")
    words = request.words
    # +0x1B88 is used as an exact point limit only by modes 0 and 1.
    count = words[15] | (words[16] << 16)
    mode = words[19]
    if mode not in (0, 1, 2, 4, 5):
        raise ValueError("OCPT 采样模式未确认")
    return OpenCircuitFields(count, mode, max(2, mode))
