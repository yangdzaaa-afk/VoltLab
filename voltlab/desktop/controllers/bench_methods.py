"""Visibility of instrument checks in the desktop. Offline trials stay separate."""

from voltlab.acquisition import dummy

RESISTOR = (
    "i-t",
    *dummy.STEPS,
    "STEP",
    "IPAD",
    "SSF",
    "FTACV",
    *dummy.SWEEPS,
    *dummy.pulses.PERIODS,
    *dummy.amperometric.MEASURED,
    *dummy.alternating.WAVE_COUNTS,
    *dummy.spectral.METHODS,
    "IMP",
)
INPUTS = ("OCPT", "ECN")

# The CP warning is the host's Run check (menu and macro), independent
# of the later packet comparison. The other cases have separate limits.
LIMITS = {
    "CP": dict(
        title="CP 需要外接假电池验证",
        why="辰华 21.02 在启动 CP 前会拒绝内置电阻。外接负载的电流方向、电位保护和停止动作仍待现场核对。",
        trial="观察恒流段的电位变化和保持段的电流。两路读数按各自的时间保存。",
    ),
    "CPCR": dict(
        title="电流斜坡尚未接入 USB",
        why="切换内置电阻后，原厂主程序在斜坡段发出相同的指令。输出接线、电流方向和越限停止仍待核对。",
        trial="查看电位随斜坡电流的变化。选择“模拟越限”可核对结束读数和曲线末点。",
    ),
    "ISTEP": dict(
        title="多电流阶跃尚未接入 USB",
        why="正式阶跃的指令无法确认是否接入内置电阻。各段的电流、换向和电位保护仍待实测。",
        trial="按分步表观察各段电位响应。选择“模拟越限”可检查提前结束后保留的读数。",
    ),
    "PSA": dict(
        title="沉积和溶出仍待分段验证",
        why="已核对沉积时的内置电阻选择。溶出段切换到恒流控制，输出接线和终止条件仍待实测。",
        trial="核对沉积电流、电量及溶出电位。两段按各自的采样时刻保存。",
    ),
    "BE": dict(
        title="电解输出仍待验证",
        why="原厂电解指令不随内置电阻选项改变。负载、残余电流与停止条件仍待实测。",
        trial="查看预电解和正式电解。可比较原始电量和扣除背景后的电量。",
    ),
    "HMV": dict(
        title="还需核对 RDE 转速控制口",
        why="即使选择零转速，工作站仍会收到转速控制表。背面控制口和转速响应尚未通过实测。",
        trial="对照转速设定与两路电流，检查差值。离线试读不会控制旋转装置。",
    ),
}


def require_resistor(settings):
    """Restrict this desktop entry even when called without the HTML form."""
    method = settings.get("method") if isinstance(settings, dict) else None
    if type(method) is not str or method not in RESISTOR:
        if type(method) is str and method in LIMITS:
            raise ValueError(LIMITS[method]["title"] + "。可在实验设计中离线试读。")
        raise ValueError("请在工作站检查中选择已核对的内置电阻方法")
