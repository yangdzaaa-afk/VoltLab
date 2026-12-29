"""Read-only importer for CHI660E 21.02 Retrieve snapshots and selected system flags.

The recovery file has no final length or end marker. A row boundary says
nothing about whether an experiment actually finished. Never overwrite it.
"""

import hashlib
import struct
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from voltlab.data.noise import pair as pair_noise
from voltlab.formats.chi_archive import NUMBER

HEADER = 169 * 4
VERSION = 105
TECH = {i: k for k, i in NUMBER.items()}
FIXED = {"IMP": 3, "IMPE": 3, "IMPT": 3, "DPA": 3, "DDPA": 5, "BE": 3, "ACV": 4, "SHACV": 4, "SWV": 4}
SCAN = {"CV", "LSV", "SCV", "TAFEL", "DPV", "NPV", "DNPV", "SWV", "ACV", "SHACV", "HMV", "FTACV"}
POTENTIAL = {"CP", "OCPT", "PSA", "CPCR", "ISTEP"}
MAX_BYTES = 192 * 1024 * 1024


def read_preferences(raw):
    if len(raw) < 520 or struct.unpack_from("<II", raw) != (0xF280, 40):
        raise ValueError("未识别的辰华配置版本")
    u = struct.unpack_from("<130I", raw)
    if any(u[j] not in (0, 1) for j in (23, 24, 25, 26, 27, 28, 129)):
        raise ValueError("辰华配置中开关字段异常")
    return dict(
        currentSign="cathodic" if u[23] else "anodic",
        positiveLeft=bool(u[24]),
        positiveUp=bool(u[25]),
        warnOverride=bool(u[26]),
        retrieve=bool(u[27]),
        text=bool(u[28]),
        autoSave=bool(u[129]),
        cellBetween=bool(u[54]) if u[54] in (0, 1) else None,
    )


@dataclass
class Snapshot:
    key: str
    metadata: dict
    data: np.ndarray
    layout: tuple
    counts: tuple
    rate: float | None


def layout(key, u, f, noise):
    dual = bool(u[13] or u[16])
    if key in ("CV", "LSV", "CA"):
        dual |= bool(u[20] or (key in ("CV", "LSV") and u[17]))
    if key == "i-t":
        dual = bool(u[14] or u[20])
    if key == "CP":
        dual = bool(u[20])
    if key == "ECN":
        if noise not in ("I", "V", "IV"):
            raise ValueError("ECN 临时记录未可靠保存通道标志，请在恢复记录时指定电流、电压或双通道")
        return {"I": ("t",), "V": ("U",), "IV": ("t", "U")}[noise]
    if key == "SWV" and dual:
        return ("E",) * 6
    if key in ("CV", "LSV", "SCV", "CA", "DPV", "NPV", "i-t", "CP", "TPA") and dual:
        return ("V" if key == "CP" else "E" if key in SCAN else "t",) * 2
    if key == "BE":
        return ("C", "t")
    if key in ("IMP", "IMPT", "IMPE"):
        return ("Z", "Z")
    kind = "V" if key in POTENTIAL else "C" if key == "CC" else "E" if key in SCAN else "t"
    return (kind,) * (FIXED.get(key, 2) - 1)


def unpack(raw, noise=None):
    if len(raw) > MAX_BYTES:
        raise ValueError("临时记录过大，请分段核查")
    if len(raw) < HEADER or struct.unpack_from("<I", raw)[0] != VERSION:
        raise ValueError("文件头截断或未识别的辰华临时记录")
    u = np.frombuffer(raw, "<u4", 169)
    f = u.view("<f4")
    key = TECH.get(int(u[7]))
    if not key:
        raise ValueError("临时记录方法编号不在 660E 列表中")
    try:
        when = datetime(*map(int, u[1:7]))
        if not 1990 <= when.year <= 2100:
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("临时记录实验时间异常") from None
    if any(u[i] not in (0, 1) for i in (13, 14, 16, 17, 20)) or u[23] or u[24]:
        raise ValueError("临时记录通道标志或预留位不匹配")
    kinds = layout(key, u, f, noise)
    width = 1 + len(kinds)
    counts = ()
    p = HEADER
    if key == "SSF":
        if len(raw) < p + 48:
            raise ValueError("临时记录扫描阶跃段表不完整")
        counts = struct.unpack_from("<12I", raw, p)
        if not 0 < sum(counts) <= 20_000_000:
            raise ValueError("临时记录扫描阶跃段表异常")
        p += 48
    n, tail = divmod(len(raw) - p, 4 * width)
    if n < 2:
        raise ValueError("临时记录还没有两个完整数据点")
    if n > 8_000_000 or (counts and n > sum(counts)):
        raise ValueError("临时记录点数异常")
    a = np.frombuffer(raw, "<f4", n * width, offset=p).reshape(n, width)
    if not np.isfinite(a).all():
        raise ValueError("临时记录含异常数值，未跳过或补点")
    rate = None
    if key in ("CV", "LSV", "TAFEL") and np.isfinite(f[73]) and 0 < f[73] <= 1.0e5:
        rate = float(f"{f[73]:.7g}") * 1000
    info = {
        "格式": "CHI Retrieve · 21.02 临时记录",
        "恢复状态": "仅恢复完整行，无法判断实验是否结束",
        "方法": key,
        "实验时间": when.isoformat(sep=" "),
        "每通道点数": n,
        "方法编号": int(u[7]),
        "坐标来源": "逐点写入的坐标列",
        "记录列数": width,
        "尾部未成行 / 字节": tail,
        "核验范围": "按程序读写结构恢复，需核对实测条件",
        "SHA-256": hashlib.sha256(raw).hexdigest(),
    }
    if key in SCAN:
        if not np.isfinite(f[67:78]).all():
            raise ValueError("临时记录扫描设置含无效数值")
        info["起始电位 / V"] = float(f"{f[67]:.7g}")
        if key == "CV":
            info["上限电位 / V"] = float(f"{f[71]:.7g}")
            info["下限电位 / V"] = float(f"{f[72]:.7g}")
    if rate:
        info["扫速 / mV s⁻¹"] = rate
    if key == "TPA" and f[74]:
        info["横轴说明"] = "原程序恢复文件写入时间，保留原始时间坐标"
    if key == "ECN":
        info["通道选择"] = "手动 · " + noise
        if "t" in kinds:
            info["电流记录说明"] = "该接收分支在显示平均、正负号切换之前写入，恢复值可能与屏幕不同"
    if counts:
        info["各段计划点数"] = ", ".join(map(str, counts))
    return Snapshot(key, info, a.astype(float), kinds, counts, rate)


def traces(rec):
    x = rec.data[:, 0]
    y = rec.data[:, 1:]
    key = rec.key
    if rec.counts:
        out = []
        j = 0
        for s, c in enumerate(rec.counts):
            if j >= len(x):
                break
            end = min(len(x), j + c)
            if end > j:
                out.append(
                    (
                        f"第 {s + 1} 段 · " + ("阶跃" if s % 2 else "扫描"),
                        ("t" if s % 2 else "E", x[j:end], y[j:end, 0], None),
                    )
                )
            j = end
        return out
    if key in ("IMP", "IMPE", "IMPT"):
        if key == "IMP":
            if min(x) <= 0:
                raise ValueError("恢复出的阻抗频率不是正值")
            return [("", ("Z", y[:, 0], -y[:, 1], x))]
        kind = "ZE" if key == "IMPE" else "ZT"
        return [
            (a, (kind, x, v, None))
            for a, v in (("|Z|", np.hypot(*y.T)), ("Re", y[:, 0]), ("Im", y[:, 1]))
        ]
    if key == "DPA":
        if len(x) > 1 and (np.diff(x) < 0).any():
            raise ValueError("DPA 时间列异常，可能是不同的恢复布局")
        return [
            ("差值", ("t", x, y[:, 0] - y[:, 1], None)),
            ("正向", ("t", x, y[:, 0], None)),
            ("反向", ("t", x, y[:, 1], None)),
        ]
    if key in ("ACV", "SHACV", "SWV"):
        labels = ["差值", "正向", "反向"] if key == "SWV" else ["幅值", "同相", "正交"]
        if y.shape[1] == 6:
            labels = [f"电极 {j} · " + s for j in (1, 2) for s in labels]
        for j in range(0, len(labels), 3):
            expected = y[:, j + 1] - y[:, j + 2] if key == "SWV" else np.hypot(y[:, j + 1], y[:, j + 2])
            if not np.allclose(y[:, j], expected, rtol=2e-4, atol=1e-12):
                raise ValueError("临时记录分量与差值或幅值不匹配")
    elif key == "BE":
        labels = ["电量", "电流"]
    elif key == "ECN":
        labels = ["电压" if k == "U" else "电流" for k in rec.layout]
    else:
        labels = [""] if y.shape[1] == 1 else [f"通道 {j + 1}" for j in range(y.shape[1])]
    return [(label, (k, x, row, None)) for k, row, label in zip(rec.layout, y.T, labels, strict=True)]


def bundle(path, name_type, noise=None):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("临时记录过大，请分段核查")
    rec = unpack(path.read_bytes(), noise)
    out = []
    for label, d in traces(rec):
        title = path.name + " · 恢复片段"
        if rec.metadata["尾部未成行 / 字节"]:
            title += "（末行不完整）"
        n = name_type(title + (" · " + label if label else ""))
        n.technique = rec.key
        n.scan = rec.rate
        n.metadata = dict(rec.metadata)
        if label:
            n.metadata["通道"] = label
        out.append((n, d))
    if len(out) == 4:
        from voltlab.data.pulse_pairs import pair

        pair(out)
    return pair_noise(out)
