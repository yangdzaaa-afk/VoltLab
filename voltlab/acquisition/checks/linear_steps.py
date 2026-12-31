"""Profile-0 fixed range SCV and Tafel. Keep fixture limits out of the encoder."""

from dataclasses import dataclass

from ..decoders.adc import single
from ..decoders.scan_axis import staircase
from .common import RANGE, Internal
from .linear_adc import Parameters, encode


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
    ms, us = cfg.get("period_ms", 0), cfg.get("sample_us", 0)
    uv = cfg.get("rate_uv_s", 0)
    if method == "TAFEL" and (not 30 <= uv <= 10000 or step != 1 or legs not in (1, 2)):
        raise ValueError("Tafel 已核对 1–2 段、1 mV 步长、0.03–10 mV/s 定量程")
    native = encode(
        Parameters(method, a / 1000, b / 1000, step / 1000, legs, RANGE, ms / 1000, us / 1e6, uv)
    )
    interval = ms / 1000 if method == "SCV" else 1000 / uv
    rate = step * 1000 / ms if method == "SCV" else uv / 1000
    return Scan(
        method,
        a,
        interval,
        native.timing.count,
        native.timing,
        native.setup,
        native.request,
        native.finish,
        width=width,
        rate=rate,
        up=b > a,
        segments=legs,
        period_ms=ms,
        end_mv=b,
        step_mv=step,
        sample_us=us,
        turnaround=native.turnaround,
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
