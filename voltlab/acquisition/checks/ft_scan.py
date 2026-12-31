"""FTACV direct-current sweep with a separately calibrated sine output."""

from dataclasses import dataclass, replace
from hashlib import sha256
from struct import unpack_from

from ..calibration import checked_record
from ..decoders.adc import single
from ..ocpt import Timing
from . import dac, fourier, sine
from .common import Program


@dataclass(frozen=True, kw_only=True)
class Scan(Program):
    grid: fourier.Fourier

    @property
    def identifier(self):
        return self.grid.key

    @property
    def band(self):
        return self.grid.band

    @property
    def initial(self):
        high = int.from_bytes(self.request[6:8], "little")
        return (high - 32768) * 10 * dac.scale(self.grid.ratio) / 32767

    @property
    def clock(self):
        t = self.timing
        divider = (65536 - t.reload) * (12 if t.prescale & 1 else 1) * (t.factor or 1)
        return 1e8 / (512 * divider)

    def extrema(self, peak):
        grid = self.grid
        scale = dac.scale(grid.ratio)
        fine = int.from_bytes(self.request[8:10], "little")
        first = self.initial + fine * (10 * scale / 32767 / 65536)
        step = int.from_bytes(self.request[10:14], "little", signed=True)
        last = first + step * (grid.count // grid.segments) * (10 * scale / 32767 / 65536)
        span = (grid.start, grid.end, self.initial, first, last)
        excursion = max(grid.amplitude, peak)
        return min(span) - excursion, max(span) + excursion


def encode(start, end, amplitude, frequency, points, total, segments, code, ratio):
    grid = fourier.ftacv(
        start, end, amplitude, frequency, points, total, segments, decade=code, ratio=ratio
    )
    if abs(single(grid.end - grid.start)) < 0.01:
        raise ValueError("原厂按单精度计算 FTACV 跨度后不足 10 mV，请调整起止电位")
    w = unpack_from("<37H", grid.request, 4)
    timing = Timing(grid.interval, total, grid.mode, w[9], w[10], w[11] or None, w[21], w[22])
    scan = Scan(timing, grid.setup, grid.request, grid.finish, grid=grid)
    if max(map(abs, scan.extrema(0))) > 10:
        raise ValueError("FTACV 数字扫幅与叠加信号超出电位范围")
    return scan


def waveform(native, factor):
    g = native.grid
    if type(factor) not in (float, int) or single(factor) != factor or not 0.9 <= factor <= 1.1:
        raise ValueError("FTACV 交流校准系数无效")
    band, unit, key, table = fourier.output_table(g.amplitude, factor)
    calibrated = replace(g, band=band, unit=unit, key=key, table=table, calibration=factor)
    if (
        calibrated.request != native.request
        or calibrated.band != native.band
        or calibrated.key != native.identifier
    ):
        raise ValueError("FTACV 校准后主请求或波形标识改变")
    words = unpack_from("<612H", calibrated.table)
    peak = max(32768 - min(words), max(words) - 32768) * calibrated.unit
    if abs(peak - g.amplitude) > calibrated.unit * 1.01:
        raise ValueError("FTACV 交流表实际峰值与设定幅度不匹配")
    tables = calibrated.tables
    digest = sha256(b"".join(header + data for header, data in tables)).hexdigest()
    return sine.Wave(tables, digest, peak, factor)


def bound_wave(native, record, envelope):
    selected = checked_record(record)["dac"][native.band - 2]
    if not selected["valid"] or selected["band"] != native.band:
        raise ValueError("FTACV 所选档的交流输出校准无效")
    wave = waveform(native, selected["factor"])
    low, high = native.extrema(wave.peak)
    if not max(-10, envelope["minPotentialV"]) <= low < high <= min(10, envelope["maxPotentialV"]):
        raise ValueError("FTACV 实际编码及叠加幅度超出电位范围")
    return wave


def extended_boundary(native, trace, receipt):
    """Detect the complete 22.02 slot-21 suffix before any fresh idle handshakes.

    An extra two bytes at a turnaround do not identify their sample index.
    In that case permit a verified exit only, never an automatic continuation.
    """
    if not isinstance(native, Scan):
        return False
    from ..trailer import FT_MARKER

    series = trace["series"]
    stop = trace["stop"]
    depth = stop.get("after_esc")
    before = stop.get("before_esc")
    n = len(receipt.tail)
    extra = n - len(FT_MARKER)
    return (
        trace["firmware"].get("version") == "22.02"
        and trace["firmware"].get("revision") == "2022-10-11"
        and series.get("load") == "sample"
        and series.get("external") is True
        and series["spec"]["method"] == "FTACV"
        and series["spec"]["length"] == series["received"] == series["conversions"] == native.grid.count
        and not series.get("window_prefix_hex")
        and not series.get("partial_hex")
        and not series.get("partial_bytes")
        and "rejected" not in series
        and native.request[:2] == bytes((21, 0))
        and series.get("request_hex") == native.request.hex()
        and stop.get("format") == 1
        and stop.get("sent") == 2
        and not receipt.marker
        and not receipt.interrupted
        and not receipt.missing
        and receipt.excess == n
        and receipt.tail.endswith(FT_MARKER)
        and extra == 2 * (native.grid.segments - 1)
        and type(before) is int
        and 0 <= before <= extra
        and type(depth) is list
        and len(depth) == 2
        and all(type(v) is int for v in depth)
        and before <= depth[0] <= depth[1] == n
        and type(stop.get("quiet_ms")) in (int, float)
        and 400 <= stop["quiet_ms"] <= 3500
        and "replies" not in stop
    )


def idle_confirmed(native, trace):
    """Every idle command must have its own post-drain 55/AA exchange."""
    steps = trace["steps"][-len(native.finish) :]
    if not steps or len(steps) != len(native.finish):
        return False
    for step, (pkt, _) in zip(steps, native.finish, strict=True):
        echoes = step.get("echo")
        if (
            step.get("request_hex") != pkt.hex()
            or step.get("complete") is not True
            or type(echoes) is not list
            or len(echoes) != 2
        ):
            return False
        for frame, token in zip(echoes, ("55", "AA"), strict=True):
            if not (
                type(frame) is dict
                and frame.get("tx") == frame.get("rx") == token
                and type(frame.get("ms")) in (float, int)
                and 0 <= frame["ms"] <= 110
            ):
                return False
    return True
