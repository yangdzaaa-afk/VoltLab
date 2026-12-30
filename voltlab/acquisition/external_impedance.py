"""Provisional, bounded external WE1 impedance driver; no real sample mode."""

from dataclasses import replace

from voltlab.data.impedance_program import legacy_biases

from . import dummy
from .checks import fft_clock, frequency, imp_range, impt_clock, spectral
from .chi660 import isolated


def _dc(value):
    if type(value) not in (float, int) or not -10 <= value <= 10:
        raise ValueError("当前 WE1 无源模拟池的阻抗直流电位限 ±10 mV（实际参比）")
    return value


def check_fixed_load(plan):
    if type(plan.automatic) is not bool or plan.automatic and plan.range_code != 4:
        raise ValueError("自动量程起始档与原厂不一致")
    spectral.range_filter(plan.range_code)
    # The original WE1 fixture approaches 100 ohm in the split FFT band.
    # Convert requested RMS to peak-to-peak before applying the 4 V rule.
    # The calibrated pilot remains authoritative for the actual window.
    expected_pp = 2 * 1.414 * plan.amplitude_mv / 1000 / 100
    if plan.range_code > 4 and expected_pp >= 4 * 10**-plan.range_code:
        raise ValueError("原 WE1 模拟池在此激励、灵敏度下预计达到试读换档边界，请降低增益")


def require_plan(plan):
    _dc(plan.mv)
    if isinstance(plan, spectral.Check):
        check_fixed_load(plan)
    if (type(plan) is frequency.Sweep and plan.automatic is False
            and type(plan.amplitude_mv) is int and plan.amplitude_mv in (2, 5)
            and fft_clock.custom_band(plan.low, plan.high, plan.density) and 3 <= plan.count <= 101):
        return plan
    if (type(plan) is frequency.Sweep and
            type(plan.automatic) is bool and type(plan.amplitude_mv) is int and
            (not plan.automatic and plan.amplitude_mv == 5 or plan.amplitude_mv in (2, 5)
             and (plan.low, plan.high, plan.density) in imp_range.BANDS) and
            (plan.low, plan.high, plan.density) in frequency.BANDS and
            (plan.low >= 100 or (plan.low, plan.high, plan.density) in frequency.EXTERNAL_LOW_BANDS)):
        return plan
    if (type(plan) is spectral.Check and plan.method == "IMPE" and fft_clock.supported(plan.frequency)
            and type(plan.step_mv) in (float, int) and 1 <= plan.step_mv <= 10
            and type(plan.up) is bool and type(plan.count) is int and 2 <= plan.count <= 21):
        target = _dc(plan.target_mv if plan.target_mv is not None else -plan.mv)
        if plan.up != (target > plan.mv):
            raise ValueError("IMPE 方向和终点不一致")
        grid = legacy_biases(plan.mv / 1000, target / 1000, plan.step_mv / 1000)
        if tuple(plan.positions()) != tuple(grid) or max(map(abs, grid)) > 0.01000001:
            raise ValueError("IMPE 逐步电位与原厂窗口不一致或超出模拟池范围")
        return plan
    if type(plan) is spectral.Timed:
        impt_clock.bounds(plan.spacing_ms, plan.duration_ms)
        return plan
    raise ValueError("外接 WE1 支持已核对的 ≥100 Hz FFT 扫频及 0.1–100、1–1000、1–80000 Hz（每十倍频程5点），或 1001 至 9999 Hz 整数频率的 IMPE/IMPT 有限参数；其他低频尚未核对")


def resolve(config, interval=None, points=None):
    if (type(config) is dict and config.get("method") in ("IMPE", "IMPT")
            and ("range_code" in config or "automatic" in config)):
        base = config.copy()
        auto, code = base.pop("automatic", False), base.pop("range_code", 4)
        if ("automatic" in config and auto is not True or "range_code" in config and code == 4):
            raise ValueError("定频灵敏度配置无效")
        spectral.range_filter(code)
        plan = resolve(base, interval, points)
        return require_plan(replace(plan, range_code=code, automatic=auto))
    if type(config) is dict and config.get("method") == "IMP" and ("automatic" in config or "amplitude_mv" in config):
        base = config.copy()
        automatic = base.pop("automatic", False)
        amplitude = base.pop("amplitude_mv", 5)
        if ("automatic" in config and automatic is not True
                or "amplitude_mv" in config and (type(amplitude) is not int or amplitude != 2)):
            raise ValueError("扫频自动量程或激励幅值错误")
        return require_plan(replace(resolve(base, interval, points), automatic=automatic, amplitude_mv=amplitude))
    if type(config) is dict and "amplitude_mv" in config:
        base = config.copy()
        mv = base.pop("amplitude_mv")
        if (
            type(mv) not in (int, float) or not 1 <= mv < 5
            or base.get("method") not in ("IMPE", "IMPT")
            or not fft_clock.supported(base.get("frequency"))
        ):
            raise ValueError("原 WE1 模拟池定频激励限 1 至 5 mV、1001 至 9999 Hz")
        return replace(resolve(base, interval, points), amplitude_mv=mv)
    if type(config) is dict and "dc_mv" in config:
        base = config.copy()
        dc = _dc(base.pop("dc_mv"))
        if not dc or base.get("method") not in ("IMP", "IMPT"):
            raise ValueError("自定义直流电位仅适用于非零起点的 IMP / IMPT")
        plan = resolve(base, interval, points)
        return require_plan(replace(plan, **({"mv": dc} if plan.method == "IMP" else {"start_mv": dc})))
    if type(config) is dict and set(config) == {"method", "frequency", "step_mv", "up"}:
        f, step, up = config["frequency"], config["step_mv"], config["up"]
        if (config["method"] != "IMPE" or not fft_clock.supported(f) or type(up) is not bool
                or type(step) is not int or step not in spectral.STEPS):
            raise ValueError("外接阻抗的频率、方向或电位步长无效")
        n = 1 + 20 // step
        if (interval is not None and (type(interval) not in (int, float) or interval != 1.0)
                or points is not None and (type(points) is not int or points != n)):
            raise ValueError("IMPE 窗数或间隔不一致")
        return require_plan(spectral.Check("IMPE", f, n, step, up))
    if type(config) is dict and set(config) == {"method", "frequency", "start_mv", "end_mv", "step_mv", "up"}:
        a, b, step = _dc(config["start_mv"]), _dc(config["end_mv"]), config["step_mv"]
        if (config["method"] != "IMPE" or not fft_clock.supported(config["frequency"])
                or type(step) not in (int, float) or not 1 <= step <= 10):
            raise ValueError("WE1 外接 IMPE 使用 1001 至 9999 Hz 整数频率，模拟池步长范围 1 至 10 mV")
        n = len(legacy_biases(a / 1000, b / 1000, step / 1000))
        if (interval is not None and (type(interval) not in (int, float) or interval != 1.0)
                or points is not None and (type(points) is not int or points != n)):
            raise ValueError("IMPE 窗数或间隔不一致")
        return require_plan(spectral.Check("IMPE", config["frequency"], n, step, config["up"], start_mv=a, target_mv=b))
    if type(config) is dict and set(config) == {"method", "frequency", "spacing_ms", "duration_ms"}:
        if config["method"] != "IMPT" or not fft_clock.supported(config["frequency"]):
            raise ValueError("IMPT 定时支持 1001 至 9999 Hz 整数频率")
        windows, _ = impt_clock.bounds(config["spacing_ms"], config["duration_ms"])
        if (
            interval is not None and (type(interval) not in (int, float) or interval != 1.0)
            or points is not None and (type(points) is not int or points != windows)
        ):
            raise ValueError("IMPT 不能把设定时长转换为固定点数")
        return require_plan(spectral.Timed("IMPT", config["frequency"], windows, 0, True,
                                          config["spacing_ms"], config["duration_ms"]))
    if type(config) is dict and config.get("method") == "IMP" and fft_clock.custom_band(
            config.get("low"), config.get("high"), config.get("density")):
        plan = frequency.resolve(config, external=True)
        if (interval is not None and (type(interval) not in (int, float) or interval != plan.interval)
                or points is not None and (type(points) is not int or points != plan.count)):
            raise ValueError("阻抗实际频点数或间隔和已审核设置不一致")
        return require_plan(plan)
    return require_plan(dummy.resolve(config, interval, points))


def acquire(
    port, *, confirmed, interval, points, internal, trace, ready, received, cancel, window_status=None
):
    plan = resolve(internal, interval, points)
    if confirmed is not True:
        raise ValueError("需明确确认只接原 WE1 模拟电解池，未连接样品")
    if cancel():
        trace.update(closed=True, series=dict(state="cancelled"))
        return
    # The same exclusive firmware/USB gate as the external WE1 diagnostics.
    # "isolated" is its historical transport name, not a load assertion.
    with isolated(port, confirmed=True, trace=trace) as link:
        link.window_status = window_status
        ratio, rows = link.read_calibration()
        trace["ratio"] = ratio
        if link.profile() != 0:
            raise ValueError("硬件配置与外接 WE1 阻抗检查不符")
        spectral.execute(link, plan, ratio, rows, ready, received, cancel,
                         preflight=dummy.preflight, check=dummy.CHECK, external=True)
