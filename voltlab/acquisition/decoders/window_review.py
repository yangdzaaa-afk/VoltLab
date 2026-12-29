"""Read a recorded VLRX FFT window using its original conversion conditions."""

import numpy as np

from .fft_adc import EIS_METHODS, SPECTRAL_FIELDS, Window


def available(item):
    label, _ = item
    info = getattr(label, "metadata", None) or {}
    return (
        info.get("格式") == "VoltLab 接收记录 VLRX/1"
        and info.get("方法") in EIS_METHODS
        and "原始采样窗 / B" in info
    )


def restore(item):
    label, (kind, x, y, f) = item
    if not available(item):
        raise ValueError("这条记录不含完整的离线双通道采样窗")
    meta, src = label.metadata, label.source
    method = meta["方法"]
    n = len(x)
    try:
        if (
            kind != {"IMP": "Z", "IMPE": "ZE", "IMPT": "ZT"}[method]
            or n != len(y)
            or len(label.frames) != n
        ):
            raise ValueError("阻抗窗与显示通道长度不符")
        frequency = f if kind == "Z" else src["频率 / Hz"]
        params = []
        for rate, period, div, sens, amp in zip(
            frequency,
            src["窗内采样周期 / s"],
            src["累积除数"],
            src["电流灵敏度 / (A V⁻¹)"],
            src["电压放大倍数"],
            strict=True,
        ):
            if div != int(div):
                raise ValueError("采样窗累积除数错误")
            params.append((float(rate), float(period), int(div), float(sens), float(amp)))
        if n != len(params):
            raise ValueError("采样窗参数不齐")
        window = Window(
            method,
            meta["采样模式"],
            n,
            meta["每路窗长"],
            meta["ADC 满标度 / V"],
            meta["ADC 零点 / V"],
            meta["ADC 增益"],
            meta["第二通道满标度 / V"],
            meta["第二通道零点 / V"],
            meta["第二通道增益"],
            params,
        )
        if meta["原始采样窗 / B"] != window.size:
            raise ValueError("采样窗字节数异常")
        return window
    except (AttributeError, TypeError, KeyError, OverflowError) as e:
        raise ValueError("逐窗复算缺少完整的原始条件") from e


def review(item):
    """Check spectral diagnostics as well as the signed displayed component."""
    spec = restore(item)
    label, (kind, x, y, _) = item
    data = np.empty((spec.length, 2))
    try:
        extra = [label.source[key] for key in SPECTRAL_FIELDS[1:]]
        for j, frame in enumerate(label.frames):
            pkt = spec.sample(frame, j + 1, None)
            re, im = pkt.values
            if kind == "Z":
                valid = (x[j], y[j]) == (re, -im)
            else:
                valid = y[j] == {"Re": re, "Im": im, "|Z|": pkt.auxiliary[14]}[label.metadata["通道"]]
            if not valid or any(c[j] != v for c, v in zip(extra, pkt.auxiliary[1:], strict=True)):
                raise ValueError(f"第 {j + 1} 对原始窗复算结果与保存的阻抗或频谱不符")
            data[j] = re, im
    except (IndexError, KeyError, TypeError) as e:
        raise ValueError("记录缺失阻抗通道或频谱列") from e
    return data.T
