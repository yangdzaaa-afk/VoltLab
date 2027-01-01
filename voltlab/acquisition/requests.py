"""Read an isolated host-side CHI660E 21.02 request from a recording.

No hardware interface. The echo belongs to the opposite direction.
Input must be delimited by the recorder, not by searching measurement bytes.
"""

import struct
from dataclasses import dataclass

# Verified zero rotation only, with empty RDE connectors. Every entry is midscale.
RDE_ZERO_HEADER = struct.pack("<HH", 50, 0)
RDE_ZERO_WORDS = struct.pack("<H", 32768) * 200
# Firmware 22.02, external HMV slot 50 and this exact idle table only.
# Different command tables can reply with W. Neither reply measures speed.
RDE_ZERO_EXTERNAL_ACK = 0x80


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

# Literal calls in the examined routines. Shared slots do not identify
# the method. The absence of a slot here does not prove it is impossible.
SITES = {
    "CV": (13, 14),
    "LSV": (13, 14),
    "SCV": (20,),
    "TAFEL": (7, 13),
    "CA": (16,),
    "CC": (16, 17),
    "DPV": (19,),
    "NPV": (19,),
    "SWV": (22,),
    "ACV": (23, 24, 67),
    "SHACV": (23, 24, 67),
    "i-t": (26,),
    "BE": (27,),
    "HMV": (50, 51),
    "IMP": (7, 23, 38, 40, 41, 43, 47, 48, 52, 53, 55, 56, 58, 67, 98, 99, 100),
    "CP": (28, 40, 41, 47, 48),
    "PSA": (28, 40, 41, 47, 48),
    "IMPT": (23, 38, 43, 53, 67, 99, 100),
    "DPA": (69,),
    "TPA": (71,),
    "DDPA": (70,),
    "CPCR": (40, 41, 47, 48, 68),
    "DNPV": (72,),
    "OCPT": (26, 47, 48),
    "SSF": (81,),
    "IMPE": (23, 38, 43, 53, 67, 99, 100),
    "STEP": (82,),
    "ISTEP": (40, 41, 88),
    "IPAD": (85,),
    "ECN": (7, 30, 47, 48),
    "FTACV": (21, 23, 67),
}


def check_method_slot(method, request):
    """Cross-check a parsed recording with a separately established method."""
    if type(method) is not str or method not in SITES:
        raise ValueError("请独立给出实验方法，不能从指令号猜测")
    if request.slot not in SITES[method]:
        raise ValueError("尚未在该方法的已查调用位置确认此槽位")
    if len(request.words) != WORDS[request.slot]:
        raise ValueError("记录长度不符")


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


def open_circuit_fields(request: Request, *, method: str) -> OpenCircuitFields:
    """OCPT must be established externally. Slot 26 also appears in i-t."""
    if method != "OCPT" or request.slot != 26 or len(request.words) != 37:
        raise ValueError("请提供 OCPT 指令记录")
    words = request.words
    # +0x1B88 is used as an exact point limit only by modes 0 and 1.
    count = words[15] | (words[16] << 16)
    mode = words[19]
    if mode not in (0, 1, 2, 4, 5):
        raise ValueError("OCPT 采样模式未确认")
    return OpenCircuitFields(count, mode, max(2, mode))


def packet(slot, *args):
    if WORDS[slot] != len(args):
        raise ValueError("指令长度不一致")
    return struct.pack("<" + "H" * (2 + len(args)), slot, len(args), *args)

