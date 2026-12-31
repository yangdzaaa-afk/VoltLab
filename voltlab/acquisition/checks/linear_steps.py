"""Profile-0 fixed range SCV and Tafel. Keep fixture limits out of the encoder."""

from dataclasses import dataclass

from ..decoders.adc import single
from ..decoders.scan_axis import intervals, staircase
from ..ocpt import Timing, _clock
from ..requests import packet as _packet
from .common import RANGE, Internal, _finish, _setup
from .pulse_scan import delta


@dataclass(frozen=True, kw_only=True)
class Scan(Internal):
    end_mv: int
    step_mv: int
    sample_us: int
    turnaround: tuple = ()

    def settings(self):
        cfg = dict(
            method=self.method,
            start_mv=self.mv,
            end_mv=self.end_mv,
            step_mv=self.step_mv,
            segments=self.segments,
        )
        if self.method == "SCV":
            cfg.update(period_ms=self.period_ms, sample_us=self.sample_us)
        else:
            cfg.update(rate_uv_s=round(self.rate * 1000))
        return cfg

    def metadata(self):
        info = {
            "起始电位 / mV": self.mv,
            "终点电位 / mV": self.end_mv,
            "扫描段数": self.segments,
            "每段点数": self.count // self.segments,
            "步长 / mV": self.step_mv,
            "扫速 / (mV/s)": self.rate,
            "初始方向": "正向" if self.up else "负向",
        }
        if self.method == "SCV":
            info.update({"阶梯周期 / ms": self.period_ms, "采样宽度 / ms": self.sample_us / 1000})
        return info

    def coordinates(self, spec):
        if self.method == "SCV":
            yield from staircase(
                spec,
                dict(
                    start=self.mv / 1000,
                    stop=self.end_mv / 1000,
                    increment=self.step_mv / 1000,
                    legs=self.segments,
                ),
            )
        else:
            v = single(self.mv / 1000)
            increment = single(0.001 if self.up else -0.001)
            for i in range(spec.length):
                if self.turnaround and i == self.count // 2:
                    # The host reloads the exact nominal vertex, not the
                    # rounded sum of all preceding binary32 increments.
                    v = single(self.end_mv / 1000)
                    increment = -increment
                yield v
                v = single(v + increment)


def compile_plan(cfg):
    method = cfg.get("method")
    keys = {"method", "start_mv", "end_mv", "step_mv", "segments"}
    keys |= {"period_ms", "sample_us"} if method == "SCV" else {"rate_uv_s"}
    if (
        method not in ("SCV", "TAFEL")
        or set(cfg) != keys
        or any(type(cfg[k]) is not int for k in keys - {"method"})
    ):
        raise ValueError("阶梯或 Tafel 扫描设置不完整，需原始整数单位")
    a, b, step, legs = (cfg[k] for k in ("start_mv", "end_mv", "step_mv", "segments"))
    if abs(b - a) <= 10:
        raise ValueError("21.02 扫描跨度须大于 10 mV，较短扫描未进入主请求")
    width = max(abs(a), abs(b))
    if width > 3276 or not 1 <= step <= min(50, abs(a - b)) or not 1 <= legs <= 1000:
        raise ValueError("请核对扫描 DAC 范围、步长与段数")
    dac = 32768 + 10 * a
    words = [0] * 37
    words[0], words[1], words[7] = dac, 32768, RANGE
    words[24:26] = [legs, int(b > a)]
    if method == "SCV":
        ms, us = cfg["period_ms"], cfg["sample_us"]
        if not 1 <= ms <= 50000 or not 100 <= us <= 500 * ms:
            raise ValueError("阶梯采样窗需至少 100 µs，且不得超过周期一半")
        per = intervals(method, a / 1000, b / 1000, step / 1000)
        count = per * legs
        if count > 65535:
            raise ValueError("SCV 总点数超出已核对的 16 位计数字段")
        interval = ms / 1000
        tick = single(interval)
        rate = step * 1000 / ms
        # Separate 16.16 increments for the two directions, including
        # asymmetric truncation at e.g. a 9 mV step.
        words[3:7] = [*delta(step / 1000), *delta(-step / 1000)]
        words[15], words[17], words[18] = per, 1, count
        div = int(single(single(us / 1e6) / single(2e-6)) + 0.001)
        if not 1 <= div <= 0xFFFFFF:
            raise ValueError("SCV 采样窗超出 ADC 累积范围")
        mode = 3 if div < 256 else 4 if div <= 65535 else 5
        k = 3 if ms < 30 else 5 if ms < 300 else 6 if ms < 3000 else 7
        secondary = 3 if ms < 3 else 4 if ms < 30 else 8 if ms >= 29994 else k
        band = 4 if ms < 3 else 5 if ms < 30 else 6
        setup = _setup(k, dac, band, second_filter=secondary)
        slot = 20
    else:
        uv = cfg["rate_uv_s"]
        if not 30 <= uv <= 10000 or step != 1 or legs not in (1, 2):
            raise ValueError("Tafel 已核对 1–2 段、1 mV 步长、0.03–10 mV/s 定量程")
        ms = us = 0
        count = abs(b - a)
        interval, rate = 1000 / uv, uv / 1000
        tick = single(single(0.0001) / single(uv / 1e6))
        div = 50_000_000 // uv
        mode = 5 if uv <= 7629 else 4
        words[15], words[17], words[18], words[20], words[23] = count, count, count, 10, 1
        pole = 7 if uv <= 1002 else 6
        secondary = 8 if uv <= 501 else 7 if uv <= 5011 else 6
        setup = list(_setup(min(7, secondary), dac, 6, pole, second_filter=secondary))
        if pole == 7:
            setup[14] = (setup[14][0], 10000 if uv <= 100 else 1000)
        setup = tuple(setup)
        slot = 13
    if count < 2:
        raise ValueError("至少需要两个采样点")
    r, p, f = _clock(tick)
    words[9:12] = [r, p, f or 0]
    words[19] = mode
    words[21:23] = [div & 65535, div >> 16]
    turn = ()
    if method == "TAFEL" and legs == 2:
        reverse = words.copy()
        reverse[0], reverse[25] = 32768 + 10 * b, int(a > b)
        turn = ((_packet(3, reverse[0]), 2), (_packet(4, 32768), 2), (_packet(13, *reverse), 0))
        count *= 2
    total = div if method == "SCV" else 10 * div
    timing = Timing(single(interval), count, mode, r, p, f, total & 65535, total >> 16)
    return Scan(
        method,
        a,
        interval,
        count,
        timing,
        setup,
        _packet(slot, *words),
        _finish(),
        width=width,
        rate=rate,
        up=b > a,
        segments=legs,
        period_ms=ms,
        end_mv=b,
        step_mv=step,
        sample_us=us,
        turnaround=turn,
    )


def resolve(cfg, *, external=False):
    p = compile_plan(cfg)
    if p.turnaround and not external:
        raise ValueError("Tafel 往返切换仅核对外接 WE1 路径，内阻尚未支持")
    if p.width > 20:
        raise ValueError("当前电阻夹具扫描需在 ±20 mV 范围内")
    if p.count > 4000 or p.interval * p.count >= 3600:
        raise ValueError("当前扫描采集缓存限 4000 点，采集时长须短于 1 小时")
    if p.method == "TAFEL" and p.rate <= 0.1:
        raise ValueError("低扫速 Tafel 需要 10 秒预置，超过当前启动保护时限")
    return p
