"""External IMP FT transport for an already verified sample Link.

No port selection or dispatch. The callback receives a whole accepted segment
(raw I then U, tuple of 12 frequency/real/imaginary triples, elapsed seconds).
"""

import struct
from dataclasses import asdict, dataclass
from time import perf_counter, sleep

import numpy as np

from .calibration import checked_record
from .checks import dac, imp_range
from .checks import multisine as ft
from .checks.common import CHECK, _setup
from .checks.fourier import carrier
from .decoders.adc import _check, single
from .ocpt_run import _stop
from .requests import packet
from .sample_impedance import Limits, startup
from .trailer import check_phase_stop


@dataclass(frozen=True)
class Plan:
    low: float
    high: float
    density: int | tuple
    range_code: int | tuple
    amplitude_mv: float
    mv: float
    mode: str
    automatic: bool = False
    method = "IMP"

    def __post_init__(self):
        if self.automatic is not False:
            raise ValueError("自动 FT 需要独立的 52 号试读和换档")
        _check(self.mv, "偏置 / mV", -1000, 1000)
        for field in ("density", "range_code"):
            if isinstance(getattr(self, field), list):
                object.__setattr__(self, field, tuple(getattr(self, field)))
        self.bands

    @property
    def bands(self):
        return ft.segments(
            self.low, self.high, self.density, self.range_code, self.amplitude_mv, mode=self.mode
        )

    @property
    def drive(self):
        return single(8 * ft._peak(self.amplitude_mv))

    def setup(self, ratio):
        """Native requests and ordered waits. Insert the four banks at slot 67."""
        hi, _ = dac.bias(self.mv / 1000, ratio)
        base = list(_setup(1, 32768, 0)[:17])
        base[2] = (packet(0, 3), 18)
        base[10] = (packet(4, hi), 2)
        band, _ = carrier(self.drive, 1.0)
        # 7B3BBB..7B3DCC: four 40-bit sums and two 16-bit extrema,
        # before the relay. This is not a sample current or a stored point.
        words = [0] * 37
        words[:2] = [32768, 32768]
        words[7], words[9] = 3, 65336
        words[15], words[17], words[18] = 1, 5120, 32766
        words[21], words[23:26] = 1, [1, 100, int(self.mv < 0)]
        words[28:30] = [23232, 320]
        words[33] = 4
        freq = single(self.high)
        first = 34 if freq > 10000.1 else 66 if freq > 1000.1 else 3
        return (
            *((p, (ms,) if ms else (), 4 if p == CHECK else 0) for p, ms in base),
            (packet(74, band), (3,), 0),
            (packet(67), (), 2),
            (packet(4, 32768), (2,), 0),
            (packet(11, 32768), (2,), 0),
            (packet(9, 1, 1), (5,), 0),
            (packet(120, 3), (5, 20), 0),
            (packet(116, 2), (5,), 0),
            (packet(118, 2), (100,), 0),
            (packet(48), (), 0),
            (packet(11, 32768), (2,), 0),
            (packet(8, int(self.bands[0].voltage_gain == 100), 1, 1), (5,), 0),
            (packet(55, *words), (), 24),
            (packet(47), (5,), 0),
            (packet(3, 32768), (2,), 0),
            (packet(4, hi), (2,), 0),
            (packet(120, first), (5, 20, 1), 0),
            (packet(2), (17, 1), 0),
            (packet(6, 1, 0, 1), (100,), 0),
            (packet(6, 1, 0, 1), (100,), 0),
            (packet(63), (), 1),
        )


def _pilot(raw):
    if len(raw) != 24:
        raise ValueError("FT 接通前试读长度异常")
    sums = [int.from_bytes(raw[i : i + 5], "little") for i in range(0, 20, 5)]
    upper, lower = struct.unpack_from("<HH", raw, 20)
    if max(sums) > 65535 * 32000 or upper < lower:
        raise ValueError("FT 接通前试读原码异常")
    if max(upper - 32768, 32768 - lower, *(abs(v / 32000 - 32768) for v in sums)) >= 0.98 * 32768:
        raise IOError("FT 接通前试读饱和")
    if sums[0] == sums[2] and sums[1] == sums[3]:
        raise IOError("FT 接通前试读缺少有效分量")
    return dict(sums=sums, upper=upper, lower=lower)


def _prepare(link, plan, envelope, rows, ratio):
    trace = link.trace
    fw = trace.get("firmware", {})
    if (
        type(plan) is not Plan
        or not link.aligned
        or link.stop_reply
        or "stop" in trace
        or trace.get("envelope") != envelope
        or trace.get("closed") is not False
        or "connection_check" in trace
        or "series" in trace
        or "exit_sequence" in trace
        or trace.get("opened") is not True
        or (fw.get("version"), fw.get("revision")) != ("22.02", "2022-10-11")
    ):
        raise ValueError("需要已核验的独立 FT 样品连接")
    record = checked_record(trace.get("calibration"))
    if link.calibration != record or rows != record["rows"] or ratio != trace.get("ratio"):
        raise ValueError("FT 标定与当前连接不符")
    band, _ = carrier(plan.drive, 1.0)
    coeff = record["dac"][band - 2]
    if not coeff["valid"] or coeff["band"] != band:
        raise ValueError("FT 交流输出档标定无效")
    tables = ft.tables(plan.amplitude_mv, [r["factor"] for r in record["dac"]])
    _, unit = carrier(plan.drive, coeff["factor"])
    peak = max(abs(np.frombuffer(data, "<u2").astype(int) - 32768).max() for _, data in tables) * unit
    bias = plan.mv / 1000
    applied = (dac.bias(bias, ratio)[0] - 32768) * 10 * dac.scale(ratio) / 32767
    for key in ("minPotentialV", "maxPotentialV", "startupToleranceV", "maxCurrentA"):
        _check(envelope[key], key)
    headroom = min(
        min(bias, applied) - envelope["minPotentialV"], envelope["maxPotentialV"] - max(bias, applied)
    )
    if envelope["startupToleranceV"] <= 0 or headroom <= peak:
        raise ValueError("FT 实际多频峰值超出电位保护窗口或启动容差无效")
    return tables, applied, Limits(envelope["maxCurrentA"], headroom), float(peak)


def _install(link, tables, previous):
    key = int.from_bytes(tables[0][0][-2:], "little")
    info = link.trace["wave"] = dict(
        previous=int.from_bytes(previous, "little"), selected=key, replies=[]
    )
    # A matching cache ID can belong to a different waveform. As in the
    # sample IMP driver, replace all banks and verify before closing the relay.
    for header, data in tables:
        reply = link.request(header, table=data, size=1, timeout=2 + len(data) / 11520)
        info["replies"].append(reply[0])
        if reply != b"\0":
            raise IOError("FT 波形表回执未核对")
    sleep(0.1)
    info["verified"] = int.from_bytes(link.request(packet(67), size=2), "little")
    if info["verified"] != key:
        raise IOError("FT 波形表编号不符")


def probe_extrema(raw, segment, row, limits):
    """Decode slot 52, never accept a pilot as a measurement."""
    if len(raw) != 4:
        raise ValueError("FT 自动档极值试读长度异常")
    high, low = struct.unpack("<HH", raw)
    if low > high:
        raise ValueError("FT 自动档极值顺序异常")
    values = (np.array([high, low], dtype=float) - 32768) * 10 / 32768
    _protect(values, segment, 0, row, limits)
    return tuple(single(v) for v in values)


def _protect(volts, segment, index, row, limits):
    peak = max(float(np.abs(volts).max()), float(np.abs(volts - row["zero"]).max())) / row["gain"]
    if peak >= 9.8 or np.abs(volts).max() >= 9.8:
        raise IOError("FT ADC 饱和")
    if index == 0:
        span = float(np.ptp(volts)) / row["gain"]
        if max(peak, span) * imp_range.manual_sensitivity(segment.code) >= limits.current:
            raise IOError("FT 电流或峰峰值越限")
    elif peak / segment.voltage_gain >= limits.headroom:
        raise IOError("FT 实测电压越限")


def _abort(link):
    # The slot 56 byte loop at 7C9C27 sends ESC twice. A residual payload
    # or absent marker never authorizes another transaction.
    _stop(link)
    check_phase_stop(link.trace["stop"], check_echo=False)
    link.aligned = True


def _read(link, request, segment, index, row, limits, cancel):
    size = 4 * segment.n
    series = link.trace["series"]
    data = bytearray()
    link.request(request, stream=True)
    link.aligned = False
    step = link.steps[-1]
    step["complete"] = False
    began = perf_counter()
    deadline = (
        began
        + 2
        + size / 11520
        + segment.repeats[index] * segment.n / (500000, 100000, 10000)[segment.band - 1]
    )
    low, high = 65535.0, 0.0
    div = segment.divisors[index]
    try:
        link.port.timeout = 0.025
        while len(data) < size:
            if cancel():
                _abort(link)
                return None
            if perf_counter() > deadline:
                raise TimeoutError("FT 接收超时")
            start = len(data) // 4 * 4
            chunk = link.port.read(min(256, size - len(data)))
            data.extend(chunk)
            end = len(data) // 4 * 4
            if end > start:
                counts = np.frombuffer(data[start:end], "<u4")
                if np.any(counts > 65535 * div):
                    raise ValueError("FT 原码超出累积范围")
                low = min(low, float(counts.min()) / div)
                high = max(high, float(counts.max()) / div)
                _protect((np.array([low, high]) - 32768) * 10 / 32768, segment, index, row, limits)
        if link.port.in_waiting:
            raise IOError("FT 整段接收后有额外数据")
        if perf_counter() > deadline:
            raise TimeoutError("FT 接收超时")
        if cancel():
            # No acquisition bytes remain in flight. Preserve the full rejected block.
            link.aligned = True
            return None
        step["complete"] = True
        link.aligned = True
        return bytes(data)
    except BaseException:
        if "stop" not in link.trace:
            _abort(link)
        raise
    finally:
        step["read_ms"] = round((perf_counter() - began) * 1000, 3)
        step["bytes"] = len(data)
        if not step["complete"]:
            series["rejected"] = dict(
                band=segment.band, channel=index, raw=data.hex(), expected_bytes=size
            )


def _request(link, request, waits, size=0):
    data = link.request(
        request, size=size, wait_ms=waits[0] if waits else 0, timeout=2 if size == 24 else 0.55
    )
    for ms in waits[1:]:
        sleep(ms / 1000)
    return data


def _exit(link, stopped):
    steps = ft.finish(stopped=stopped)
    if link.stop_reply:
        # Link requires slot 1 first on an ESC marker. Release before
        # neutralizing slot 11, retaining both commands and all waits.
        steps = (steps[1], steps[0], *steps[2:])
        link.trace["series"]["release_first"] = True
    for i, (request, waits, _) in enumerate(steps):
        _request(link, request, waits)
        if i == 0 and "stop" in link.trace:
            check_phase_stop(link.trace["stop"])
    link.trace["exit_sequence"] = "sent"


def execute(link, plan, envelope, rows, ratio, ready, received, cancel):
    """Run only on an existing sample connection after calibration and profile validation."""
    tables, applied, limits, peak = _prepare(link, plan, envelope, rows, ratio)
    bands = plan.bands
    trace = link.trace
    series = trace["series"] = dict(
        spec=dict(method="IMP", **asdict(plan)),
        load="sample",
        internal=False,
        external=True,
        isolated=False,
        received=0,
        expected_points=len(bands) * 12,
        state="initializing",
        segments=[],
        peak_V=peak,
    )
    trace["dc_values_V"] = [applied]
    ready(bands)
    if cancel():
        series["state"] = "cancelled"
        return
    trace["exit_sequence"] = "pending"
    try:
        baseline = series["baseline_slots"] = []
        for slot, word in ((1, ()), (93, (0,)), (94, (0,)), (95, (0,)), (92, (1,)), (91, (1,))):
            if cancel():
                series["state"] = "cancelled"
                return
            link.request(packet(slot, *word), wait_ms=17 if slot == 1 else 3)
            baseline.append(slot)
        for p, waits, size in plan.setup(ratio):
            if cancel():
                series["state"] = "cancelled"
                return
            if p == packet(2) and not (
                trace["connection_check"]["passed"]
                and series.get("pilot")
                and trace["wave"]["verified"] == trace["wave"]["selected"]
            ):
                raise IOError("FT 缺少接通前检查")
            if p == packet(11, 32768) and "connection_check" not in trace:
                waits = (*waits, 40)
            raw = _request(link, p, waits, size)
            if p == CHECK:
                series["startup_raw_hex"] = raw.hex()
                check = trace["connection_check"] = startup(raw, rows[0], applied, envelope)
                if not check["passed"] or check["near_limit"]:
                    raise IOError("FT 启动电位超出保护窗口或容差")
            elif p == packet(67):
                _install(link, tables, raw)
            elif p[0] == 55:
                series["pilot_hex"] = raw.hex()
                series["pilot"] = _pilot(raw)
            elif p == packet(2):
                series["external_route"] = dict(slot=2, wait_ms=17)
            elif p == packet(63):
                series["profile"] = raw[0]
                if raw != b"\0":
                    raise IOError("FT 设备配置变化")
        series["state"] = "receiving"
        t0 = perf_counter()
        for segment in bands:
            blocks = []
            for p, waits, size in segment.steps(plan.mv, ratio):
                if cancel():
                    series["state"] = "cancelled"
                    return
                if size:
                    block = _read(link, p, segment, len(blocks), rows[0], limits, cancel)
                    if block is None:
                        series["state"] = "cancelled"
                        return
                    blocks.append(block)
                    series["pending_hex"] = "".join(b.hex() for b in blocks)
                else:
                    _request(link, p, waits)
            raw = b"".join(blocks)
            points = segment.decode(raw, rows[0]["gain"])
            elapsed = perf_counter() - t0
            received(raw, points, elapsed)
            series["segments"].append(
                dict(band=segment.band, raw_hex=series.pop("pending_hex"), elapsed_s=elapsed)
            )
            series["received"] += len(points)
        series["state"] = "complete"
    except BaseException as exc:
        series["failure"] = dict(stage=series["state"], message=str(exc))
        series["state"] = "interrupted"
        raise
    finally:
        if link.aligned:
            try:
                _exit(link, series["state"] != "complete")
            except BaseException:
                series["state"] = "interrupted"
                raise
