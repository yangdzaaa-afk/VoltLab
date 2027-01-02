"""Fixed-range settings and static 660E internal resistor sequences."""

from dataclasses import dataclass
from time import perf_counter, sleep

from ..decoders.adc import Channel, single
from ..decoders.charge_adc import Charge
from ..decoders.pulse_adc import Pulse
from ..ocpt import Timing
from ..requests import packet as _packet

# This check is intentionally a fixed range. In the host the ADC conversion
# uses a floating sensitivity, while the relay and request use an integer.
RANGE = 4
SENSITIVITY = single(1e-4)
CHECK = _packet(12, 50000)
VERTEX_CURRENT = _packet(7, 0, 50000)
PERIODS = {"DPV": (100, 200), "NPV": (100, 200), "SWV": (50, 100, 200), "DNPV": (200, 300)}


@dataclass(frozen=True)
class Program:
    timing: Timing
    setup: tuple
    request: bytes
    finish: tuple
    reads: int = 1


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
    hold_ms: int = 0
    segments: int = 0
    period_ms: int = 0
    divisors: tuple = ()
    frequency: int = 0
    phase_count: int = 0

    @property
    def pulse(self):
        return self.method in PERIODS or bool(self.divisors or self.phase_count)

    def __post_init__(self):
        if self.range_code != RANGE or self.sensitivity != SENSITIVITY:
            raise ValueError("内部测试必须使用已核对的固定灵敏度与对应量程")
        if any(packet[:2] == b"\x02\x00" for packet, _ in (*self.setup, *self.finish)):
            raise ValueError("内部测试流程出现外部接通请求")

    @property
    def scan_step(self):
        return 0.001

    def channel(self, coeff):
        t = self.timing
        if self.pulse:
            return Pulse(
                method=self.method,
                mode=t.mode,
                length=self.count,
                full_scale=10.0,
                adc_zero=coeff["zero"],
                adc_gain=coeff["gain"],
                overflow_at=single(10 * single(0.98)),
                interval=t.interval,
                positive="anodic",
                sensitivity=self.sensitivity,
                divider=t.low,
                divisors=self.divisors,
                cycles=self.phase_count or None,
                pulse=single(0.005) if self.method == "DPV" else None,
            )
        if self.method == "CC":
            return Charge(
                method="CC",
                mode=t.mode,
                length=self.count,
                full_scale=10.0,
                adc_zero=coeff["zero"],
                adc_gain=coeff["gain"],
                interval=t.interval,
                overflow_at=single(10 * single(0.98)),
                sensitivity=self.sensitivity,
                positive="anodic",
                divider=t.low + 65536 * t.high,
            )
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
            sensitivity=None if t.mode == 14 else self.sensitivity,
            positive="anodic",
            step=self.scan_step if self.method in ("CV", "LSV") else None,
            rate=self.rate / 1000 if self.method in ("CV", "LSV") else None,
        )


def settle_before_check(setup, series, cancel):
    """Let the slow input filter settle before the single startup reading.

    The ordinary slot 46 wait occurs *after* the voltage check. Keep both
    waits on the disconnected side of slot 2. Never resample a failed check.
    """
    slow = False
    for packet, _ in setup:
        if packet == CHECK:
            break
        if packet[:2] == b"\x02\x00":
            return not cancel()
        if len(packet) == 10 and packet[:4] == b"\x06\x00\x03\x00":
            slow = int.from_bytes(packet[8:], "little") in (6, 7)
    else:
        return not cancel()
    if slow:
        series["preflight_settle_ms"] = 500
        until = perf_counter() + 0.5
        while (remaining := until - perf_counter()) > 0:
            if cancel():
                return False
            sleep(min(remaining, 0.025))
    return not cancel()


def _setup(k, dac, bandwidth, pole=1, *, second_filter=None):
    filters = _packet(6, pole, bandwidth, k)
    return (
        (filters, 100),
        (_packet(126, 0, k if second_filter is None else second_filter), 100),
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


def check_start(link, coeff, mv, preflight):
    """Retain the failed reading even when the first sample is never requested."""
    result = preflight(link.request(CHECK, size=4, timeout=0.55), coeff, mv)
    link.trace["connection_check"] = result
    if not result["passed"]:
        raise IOError(
            f"启动前电位核对未通过。实测 {1000 * result['potential_V']:.2f} mV，"
            f"设定 {mv:g} mV，允许偏差 ±100 mV。未发出采集请求。"
        )


def input_setup(code, base):
    """Apply a decade sensitivity on profile 0 without changing filter settings."""
    setup = list(base)
    setup[2] = (_packet(0, min(code, 9)), 18)
    setup[3] = (_packet(8, int(code >= 12), int(code >= 11), int(code >= 10)), 5)
    setup[5] = (_packet(43, int(code >= 9)), 0)
    setup[6] = (_packet(145, int(code <= 2)), 0)
    return setup


def step_input(k, dac, band, second, code):
    """No terminal selection here. Profile 0 uses relay 9 for its last four decades."""
    if type(code) is not int or code not in range(1, 13):
        raise ValueError("阶跃灵敏度超出已核对的量程")
    bandwidth = max(0, min(6, band - min(code, 9)))
    setup = input_setup(code, _setup(k, dac, bandwidth, second_filter=second))
    # 21.02, slot 46: settle the high-gain filter before connecting the cell.
    decade = min(code - 3, band - 9)
    if decade >= 2:
        setup[14] = (setup[14][0], 10**decade)
    return tuple(setup)
