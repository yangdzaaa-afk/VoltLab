"""Read-only online iR preflight for the same operating plan as sample review.

These globals are separate from a method's DDX fields and from post-run
potential correction. No test, positive feedback or relay may be activated.
"""

from math import isfinite

from voltlab.acquisition.checks import ohmic
from voltlab.acquisition.requests import packet

from .bench_impedance import number
from .methods import sensitivity_code

# Menu 0x8021, 0x50fc27..0x50fc65. A menu that is not greyed out does
# not establish an actual drive/receiver path for that method.
MENU_DISABLED = frozenset(("be", "eis", "cp", "psa", "cpcr", "ocp", "istep"))
REPLAYED = frozenset(("cv", "lsv", "it", "ca", "cc", "step"))
TEST = {"testPotentialV", "stepV", "levelPercent", "overshootPercent"}


def _finite(value):
    if isinstance(value, bool):
        raise ValueError("iR 设置需要有限数字")
    try:
        x = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("iR 设置需要有限数字") from None
    if not isfinite(x):
        raise ValueError("iR 设置需要有限数字")
    return x


def test_conditions(settings, offset):
    """Manual resistance has no compensation percentage. Only the test uses it."""
    test = _finite(settings["testPotentialV"]) - offset
    amp = _finite(settings["stepV"])
    level = _finite(settings["levelPercent"])
    limit = _finite(settings["overshootPercent"])
    if not -10 <= test <= 10 or not 0.01 <= amp <= 0.25:
        raise ValueError("iR 测试电位须在参比 ±10 V 内，阶跃幅值须为 0.01–0.25 V")
    if not 0 <= level <= 200 or not 0 <= limit <= 100:
        raise ValueError("自动补偿比例须为 0–200%，允许过冲须为 0–100%")
    return dict(testPotentialV=test, stepV=amp, levelPercent=level, overshootPercent=limit)


def preview(row, settings, *, capacitor, compensated_capacitor, hold=False, profile=0):
    """Compile only the affected positions, never a runnable experiment."""
    from .sample_route import resolve

    if not isinstance(settings, dict) or settings.get("mode") not in ("manual", "auto"):
        raise ValueError("请指定 iR 手动补偿或自动测试")
    auto = settings["mode"] == "auto"
    if set(settings) != {"mode", "enabled", "scope"} | (TEST if auto else {"resistanceOhm"}):
        raise ValueError("请核对 iR 条件，手动电阻与自动测试比例应分别设置")
    if type(settings["enabled"]) is not bool or settings["scope"] not in ("once", "always"):
        raise ValueError("请明确 iR 是否启用以及仅下次或每次")
    if type(profile) is not int or profile != 0 or hold is not False:
        raise ValueError("仅核对了标准配置且结束后断开。保持可能跳过反馈复位")
    if type(capacitor) is not bool or type(compensated_capacitor) is not bool:
        raise ValueError("请分别核对普通及补偿时的稳定电容设置")
    tech = row["tech"]
    if tech in MENU_DISABLED or tech == "tafel" and row["fields"].get("auto") == "on":
        raise ValueError("原厂在此方法或量程配置下禁用在线 iR 补偿")
    if tech not in REPLAYED:
        raise ValueError("该方法的 iR 设置与收尾尚未完成原厂回放")
    native, program, audit = resolve(row)
    fields = audit["operationalPlan"]["fields"]
    if fields.get("auto", "off") != "off":
        raise ValueError("尚未核对自动换档时的反馈电阻")
    code = sensitivity_code(number(fields["sens"]))
    if native.setup[2][0] != packet(0, code) or native.setup[3][0] != packet(8, 0, 0, 0):
        raise ValueError("当前采样时钟或额外增益改变了继电器，不能按标称灵敏度计算反馈")
    details = dict(
        dispatchable=False,
        method=program["method"],
        mode=settings["mode"],
        scope=settings["scope"],
        enabled=settings["enabled"],
        relay=code,
        sensitivityAV=number(fields["sens"]),
    )
    if auto:
        return dict(
            **details,
            test=test_conditions(
                settings, float(audit["referenceOffsetV"]) if row["basis"] == "rhe" else 0.0
            ),
            packets=[],
            reason="需要本次灵敏度下的溶液电阻和稳定性实测，换档后原结果失效。不下发自动测试或正反馈。",
        )
    resistance = _finite(settings["resistanceOhm"])
    if settings["enabled"] and resistance == 0:
        raise ValueError("补偿电阻为零时请关闭在线 iR")
    entered = ohmic.manual(code, resistance)
    active = entered if settings["enabled"] else ohmic.manual(code, 0)
    return dict(
        **details,
        requestedOhm=resistance,
        storedResistanceOhm=entered.resistance,
        enabledAfterRun=settings["enabled"] and settings["scope"] == "always",
        capacitor=capacitor,
        compensatedCapacitor=compensated_capacitor,
        feedbackResistorOhm=active.sense,
        nominalEncodedOhm=active.resolution * active.word,
        quantumOhm=active.resolution,
        feedbackBand=active.band,
        feedbackWord=active.word,
        packets=ohmic.settings(
            program["method"],
            native.setup,
            native.finish,
            active,
            capacitor=compensated_capacitor if settings["enabled"] else capacitor,
        ),
        reason="仅供核对原厂命令。正反馈稳定性和停止后端子状态未实测，不启用在线补偿。",
    )
