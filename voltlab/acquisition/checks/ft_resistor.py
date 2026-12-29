"""Finite profile-0 FTACV programs for the detached internal resistor.

No caller-selected wave, gain, relay, calibration or table destination. The
nominal program fixes the timing and axes. The physical table is derived
from the same connection's raw converter words before each run.
"""

import hashlib
import struct
from dataclasses import dataclass

from ..calibration import converter_fields
from ..ocpt import Timing
from . import fourier
from .alternating import WAVE_QUERY
from .common import Internal

TOTAL = 8192
BATCH = 32
AMPLITUDE_MV = 5
WIDTHS = (12, 15)
# Every plan takes 6.4 to 25.6 seconds. Each reading is a 16-bit word.
RATES = {2: (256,), 5: (64, 128, 256), 10: (64, 128)}


@dataclass(frozen=True, kw_only=True)
class Program(Internal):
    native: fourier.Fourier

    @property
    def pulse(self):
        return True

    def settings(self):
        return dict(
            method=self.method,
            width=self.width,
            up=self.up,
            segments=self.segments,
            frequency=self.frequency,
            period_points=self.native.points,
        )

    def channel(self, coeff):
        return self.native.channel(dict(span=10.0, channel=1, zero=coeff["zero"], gain=coeff["gain"]))

    def coordinates(self):
        return (self.native.potential(i) for i in range(self.count))


def _build(settings, ratio, calibration):
    if (
        not isinstance(settings, dict)
        or set(settings) != {"method", "width", "up", "segments", "frequency", "period_points"}
        or settings["method"] != "FTACV"
    ):
        raise ValueError("请核对 FTACV 内阻检查设置")
    w, up, n, hz, k = (settings[key] for key in ("width", "up", "segments", "frequency", "period_points"))
    if (
        any(type(a) is not int for a in (w, n, hz, k))
        or type(up) is not bool
        or w not in WIDTHS
        or n not in (1, 2)
        or k not in RATES.get(hz, ())
    ):
        raise ValueError("FTACV 超出已核对的扫幅、段数或采样频率")
    native = fourier.ftacv(
        0,
        (w if up else -w) / 1000,
        AMPLITUDE_MV / 1000,
        hz,
        k,
        TOTAL,
        n,
        ratio=ratio,
        calibration=calibration,
    )
    words = struct.unpack_from("<37H", native.request, 4)
    if native.band != 5 or words[7] != 4 or words[15] != TOTAL or words[16] or native.key != 100:
        raise ValueError("FTACV 档位或采样数不符")
    timing = Timing(native.interval, TOTAL, native.mode, *words[9:12], *words[21:23])
    return Program(
        method="FTACV",
        mv=0,
        interval=native.interval,
        count=TOTAL,
        timing=timing,
        setup=native.setup,
        request=native.request,
        finish=native.finish,
        width=w,
        up=up,
        segments=n,
        frequency=hz,
        native=native,
    )


def resolve(settings):
    return _build(settings, 1.0, 1.0)


def canonical(p):
    return _build(p.settings(), p.native.ratio, p.native.calibration)


def calibrated(p, ratio, words):
    if (
        type(words) is not list
        or len(words) != 18
        or any(type(w) is not int or not 0 <= w <= 0xFFFFFFFF for w in words)
    ):
        raise ValueError("FTACV 需要同次连接的完整标定")
    data = struct.pack("<18I", *words)
    band = converter_fields(data[:4], data)["dac"][-1]
    if band["band"] != 5 or not band["valid"]:
        raise ValueError("FTACV 的 10 mV 交流档标定异常，未替换为默认值")
    return _build(p.settings(), ratio, band["factor"])


def verification(p):
    q = p.native
    return dict(
        ratio=q.ratio,
        dc=list(struct.unpack_from("<4H", q.request, 6)),
        band=q.band,
        calibration=q.calibration,
        wave_id=q.key,
        clock=list(struct.unpack_from("<3H", p.request, 22)),
        wave_sha256=hashlib.sha256(b"".join(a + b for a, b in q.tables)).hexdigest(),
    )


def recheck(p, report, words):
    if not isinstance(report, dict):
        raise ValueError("缺少 FTACV 输出设置")
    candidate = calibrated(p, report.get("ratio"), words)
    if report != verification(candidate):
        raise ValueError("FTACV 直流电位、时钟或交流表与本机复算不一致")
    return candidate


def prepare(link, p):
    # The legacy cache key only describes the amplitude. It cannot distinguish
    # an old calibration from today's. Always load a freshly generated table.
    before = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
    info = link.trace["wave"] = dict(previous=before, selected=p.native.key, replies=[])
    for packet, data in p.native.tables:
        reply = link.request(packet, table=data, size=1, timeout=1.0)
        info["replies"].append(reply[0])
    info["verified"] = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
    check_wave(p, info)


def check_wave(p, info):
    if (
        not isinstance(info, dict)
        or set(info) != {"previous", "selected", "replies", "verified"}
        or type(info["previous"]) is not int
        or not 0 <= info["previous"] <= 65535
        or info["selected"] != p.native.key
        or info["verified"] != p.native.key
        or type(info["replies"]) is not list
        or len(info["replies"]) != 2
        or any(type(b) is not int or not 0 <= b <= 255 for b in info["replies"])
    ):
        raise ValueError("FTACV 波形写入响应或回读编号不符")
