"""Small, bounded checks of the 660E internal dummy resistor.

Only for disconnected external leads and the verified high-speed 50 Hz
profile. No external cell, held output, pretreatment, custom byte input or
automatic retry. These readings belong to instrument checks, not samples.
"""

from dataclasses import asdict, dataclass

from . import ocpt_run
from .chi660 import isolated
from .decoders.adc import Channel, single, sweep, timed
from .ocpt import Timing, _clock
from .ocpt_run import _packet
from .spot import reading

# This check is intentionally a fixed range. In the host the ADC conversion
# uses a floating sensitivity, while the relay and request use an integer.
RANGE = 4
SENSITIVITY = single(1e-4)
CHECK = _packet(12, 50000)
CURRENT_LIMIT = 1e-4
LEVELS = (-10, -5, 0, 5, 10)


@dataclass(frozen=True)
class Internal:
    method: str
    mv: int
    interval: float
    count: int
    timing: Timing
    setup: tuple
    request: bytes
    finish: tuple
    sensitivity: float = SENSITIVITY
    range_code: int = RANGE
    width: int = 0
    rate: int = 0
    up: bool = True

    def __post_init__(self):
        if self.range_code != RANGE or self.sensitivity != SENSITIVITY:
            raise ValueError("内部测试必须使用已核对的固定灵敏度与对应量程")
        if any(packet[:2] == b"\x02\x00" for packet, _ in (*self.setup, *self.finish)):
            raise ValueError("内部测试流程出现外部接通请求")

    def channel(self, coeff):
        t = self.timing
        return Channel(
            self.method,
            t.mode,
            self.count,
            10.0,
            coeff["zero"],
            coeff["gain"],
            single(10 * single(0.98)),
            t.interval,
            divider=t.low + 65536 * t.high,
            sensitivity=self.sensitivity,
            positive="anodic",
            step=0.001 if self.method in ("CV", "LSV") else None,
            rate=self.rate / 1000 if self.method in ("CV", "LSV") else None,
        )


def _setup(k, dac, bandwidth, pole=1):
    filters = _packet(6, pole, bandwidth, k)
    return (
        (filters, 100),
        (_packet(126, 0, k), 100),
        (_packet(0, RANGE), 18),
        (_packet(8, 0, 0, 0), 5),
        (_packet(9, 1, 1), 5),
        (_packet(43, 0), 0),
        (_packet(145, 0), 0),
        (_packet(39), 0),
        (_packet(74, 1), 5),
        (_packet(3, dac), 2),
        (_packet(4, 32768), 2),
        (_packet(11, 32768), 2),
        (CHECK, 0),
        (_packet(57, 0), 0),
        (_packet(46, 0), 100 if pole == 6 else 0),
        (_packet(32), 100),
        (_packet(34, 0), 100),
        (filters, 100),
        (filters, 100),
    )


def _finish():
    return (
        (_packet(1), 17),
        (_packet(0, 1), 18),
        (_packet(3, 32768), 2),
        (_packet(4, 32768), 2),
        (_packet(11, 32768), 2),
        (_packet(39), 0),
        (_packet(11, 32768), 2),
        (_packet(46, 0), 0),
        (_packet(8, 0, 0, 0), 5),
        (_packet(123, 0, 0, 0), 5),
        (_packet(47), 0),
        (_packet(9, 1, 1), 5),
        (_packet(145, 0), 0),
    )


def amperometry(mv, interval, points):
    """Fixed range and voltages in mV. No user-specified waveforms."""
    t = ocpt_run.plan(interval, points)
    if type(mv) is not int or mv not in LEVELS:
        raise ValueError("仅允许已核对的内部测试电位")
    if interval * points > 30 or points > 600 or interval > 0.5:
        raise ValueError("内置电阻测试限 30 秒、600 点，间隔最多 500 ms")
    dac = 32768 + 10 * mv
    return Internal(
        "i-t",
        mv,
        interval,
        points,
        t,
        _setup(ocpt_run.FILTER[interval], dac, 5 if interval == 0.02 else 6),
        ocpt_run._series(t, dac=dac, range_code=RANGE, direction=int(mv < 0)),
        _finish(),
    )


SWEEPS = ("CV", "LSV", "TAFEL", "SCV")
RATES = (10, 20, 50, 100)
SPANS = (10, 20)


def sweep_check(method, width, rate, up):
    """Small scans on the built-in resistor. Width and rate are mV and mV/s."""
    if (
        type(method) is not str
        or method not in SWEEPS
        or type(width) is not int
        or width not in SPANS
        or type(rate) is not int
        or rate not in RATES
        or type(up) is not bool
        or (method == "SCV" and rate != 20)
    ):
        raise ValueError("仅支持已核对的内置电阻扫描条件")
    steps = 2 if method == "CV" else 1
    mv = 0 if steps == 2 else (-width if up else width)
    dac = 32768 + 10 * mv
    first = width if steps == 2 else 2 * width
    count = first + 2 * width * (steps - 1)
    args = [0] * 37
    args[0], args[1], args[7] = dac, 32768, RANGE
    args[24], args[25] = steps, int(up)
    if method == "SCV":
        # 4 mV steps, 200 ms per step, 16.7 ms integration time.
        count = 2 * width // 4
        period = 0.2
        args[4:7] = [40, 65535, 65495]
        args[9:12] = [177, 2, 306]
        args[17:19] = [1, count]
        args[21] = divider = 8350
        slot, k, pole = 20, 5, 1
    else:
        # The 0.1 mV DAC clock and the 1 mV sample clock differ by ten.
        period = 1 / rate
        reload, prescale, factor = _clock(single(period / 10))
        args[9:12] = [reload, prescale, factor or 0]
        args[17:19] = [first, 2 * width]
        args[20:22] = [10, 50000 // rate]
        divider = args[20] * args[21]
        args[23] = int(method == "TAFEL")
        slot, k, pole = 13, 5 if rate == 100 else 6, 6 if rate == 10 else 5
    args[15], args[19] = count, 4
    t = Timing(single(period), count, 4, args[9], args[10], args[11], divider, 0)
    return Internal(
        method,
        mv,
        period,
        count,
        t,
        _setup(k, dac, 6, pole),
        _packet(slot, *args),
        _finish(),
        width=width,
        rate=rate,
        up=up,
    )


def coordinates(plan, spec):
    """Host convention: do not extend the measured series by one endpoint."""
    if plan.method == "i-t":
        yield from timed(spec)
    elif plan.method in ("CV", "LSV"):
        a = plan.width / 1000
        yield from sweep(spec, plan.mv / 1000, -a, a, plan.up)
    else:
        pos = single(plan.mv / 1000)
        step = single(0.004 if plan.method == "SCV" else 0.001)
        for _ in range(spec.length):
            yield pos
            pos = single(pos + (step if plan.up else -step))


def preflight(raw, coeff, mv):
    observed = reading(raw, coeff)
    start = single(mv / 1000)
    observed["passed"] = start - 0.1 <= observed["potential_V"] <= start + 0.1
    return observed


def execute(link, plan, coeff, ready, received, cancel):
    spec = plan.channel(coeff)
    series = link.trace["series"] = dict(
        spec=asdict(spec),
        level_mV=plan.mv,
        width_mV=plan.width,
        rate_mV_s=plan.rate,
        up=plan.up,
        received=0,
        state="initializing",
        isolated=True,
        internal=True,
    )
    ready(spec)
    if cancel():
        series["state"] = "cancelled"
        return

    def checked_sample(raw, elapsed):
        p = spec.sample(raw, series["received"], 0)
        received(raw, elapsed)
        if p.overflow or abs(p.value) >= CURRENT_LIMIT:
            series["received"] += 1
            raise IOError("电流超出内部测试预期，已中止并保留异常点")

    launched = completed = False
    link.trace["exit_sequence"] = "pending"
    try:
        for packet, delay in plan.setup:
            if cancel():
                break
            if packet == CHECK:
                raw = link.request(packet, size=4, timeout=0.55)
                result = preflight(raw, coeff, plan.mv)
                link.trace["connection_check"] = result
                if not result["passed"]:
                    raise IOError("启动前检查与起始电位偏差超过 0.1 V，已取消测量")
            else:
                link.request(packet, wait_ms=delay)
        else:
            if not cancel():
                link.request(plan.request, stream=True)
                launched = True
                series["state"] = "receiving"
                completed = ocpt_run._collect(link, spec, checked_sample, cancel)
    except BaseException:
        series["state"] = "interrupted"
        raise
    finally:
        if link.aligned:
            try:
                if launched:
                    # A normally completed staircase has no ESC bytes. Allow
                    # its last conversion period to settle before the echo.
                    ocpt_run._stop(link, abort=plan.method != "SCV" or not completed)
                for packet, delay in plan.finish:
                    link.request(packet, wait_ms=delay)
                link.trace["exit_sequence"] = "sent"
            except BaseException:
                series["state"] = "interrupted"
                raise
    if completed and link.trace.get("stop", {}).get("excess_bytes"):
        series["state"] = "review"
        raise IOError("内置电阻读数后有额外字节，请核对")
    series["state"] = "complete" if completed else "cancelled"


def resolve(settings, interval=None, points=None):
    if not isinstance(settings, dict):
        raise ValueError("请选择内置电阻检查方法")
    if set(settings) == {"method", "mv"} and settings["method"] == "i-t":
        return amperometry(settings["mv"], interval, points)
    if set(settings) == {"method", "width", "rate", "up"}:
        p = sweep_check(**settings)
        if (
            interval is not None
            and (type(interval) not in (int, float) or interval != p.interval)
            or points is not None
            and (type(points) is not int or points != p.count)
        ):
            raise ValueError("扫描点数或间隔与计划不符")
        return p
    raise ValueError("内置电阻检查参数不完整或有多余选项")


def acquire(port, *, confirmed, interval, points, internal, trace, ready, received, cancel):
    plan = resolve(internal, interval, points)
    with isolated(port, confirmed=confirmed, trace=trace) as link:
        ratio, rows = link.read_calibration()
        trace["ratio"] = ratio
        if link.profile() != 0:
            raise ValueError("当前硬件配置与内置电阻检查不匹配")
        execute(link, plan, rows[0], ready, received, cancel)
