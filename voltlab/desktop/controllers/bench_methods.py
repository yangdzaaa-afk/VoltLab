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
        title="CP 外接假电池已完成固定诊断",
        why="辰华 21.02 在启动 CP 前会拒绝内置电阻。WE1 外接负载已完成正反向和 1–4 段固定诊断，当前桌面入口仍仅供离线试读。任意参数和保持段尚未覆盖。",
        trial="观察恒流段的电位变化和保持段的电流。两路读数按各自的时间保存。",
    ),
    "CPCR": dict(
        title="电流斜坡已完成固定 WE1 诊断",
        why="WE1 已独立采集正反向斜坡并统一电流方向。当前桌面入口仍仅供离线试读，任意参数和越限停机尚未实测。",
        trial="查看电位随斜坡电流的变化。选择“模拟越限”可核对结束读数和曲线末点。",
    ),
    "ISTEP": dict(
        title="多电流阶跃已完成固定 WE1 诊断",
        why="WE1 已完成正反向三段低幅阶跃和 VLT 回放。当前桌面入口仍仅供离线试读，任意电流和电位保护尚未验收。",
        trial="按分步表观察各段电位响应。选择“模拟越限”可检查提前结束后保留的读数。",
    ),
    "PSA": dict(
        title="沉积和溶出已完成固定 WE1 诊断",
        why="WE1 沉积监测、恒流溶出和结束标记已独立采集并按各自时钟归档。当前桌面入口仍仅供离线试读，真实样品和任意参数尚未验证。",
        trial="核对沉积电流、电量及溶出电位。两段按各自的采样时刻保存。",
    ),
    "BE": dict(
        title="电解输出已完成固定 WE1 诊断",
        why="WE1 已完成正反向低幅 BE 采集和退出核对。当前桌面入口仍仅供离线试读，预电解、背景扣除与任意参数尚未实测。",
        trial="查看预电解和正式电解。可比较原始电量和扣除背景后的电量。",
    ),
    "HMV": dict(
        title="HMV 零转速已完成固定 WE1 诊断",
        why="背面两孔空置时，已完成零转速表与正反向各 12 点采集。当前桌面入口仍仅供离线试读，接口电压和实际电机转速尚未验证。",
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
