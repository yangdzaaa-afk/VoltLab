"""Read the variable-length 21.02 CHI archive, retaining the acquisition context.

The application never calls the vendor program. verify_archive.py independently
exercises its in-memory numeric reader as a development check.
"""

import hashlib
import struct
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from .fourier import bin_axis

MAGIC = bytes.fromhex("80f21c00")
NWORDS = 335
NAMES = "CV LSV SCV TAFEL CA CC DPV NPV SWV ACV SHACV i-t BE HMV IMP CP PSA IMPT DPA TPA DDPA CPCR DNPV".split()
NUMBER = {name: i for i, name in enumerate(NAMES)} | dict(
    OCPT=26, SSF=27, IMPE=28, STEP=29, ISTEP=32, IPAD=33, ECN=37, FTACV=41
)
TRIAL = {"HMV", "PSA", "TPA", "CPCR", "STEP", "ISTEP", "IPAD", "ECN", "FTACV"}
MULTI = {"IMP": 4, "IMPT": 4, "IMPE": 4, "ACV": 3, "SHACV": 3, "SWV": 3, "DPA": 2, "DDPA": 4, "BE": 2}
WIDTHS = {name: MULTI.get(name, 1) for name in NUMBER}
Z = {"IMP", "IMPT", "IMPE"}
# Verified native 21.02 TXT import/Save As sample, not a general import flag.
IMP_TEXT_FREQ_SHA256 = "b81db04a797057959fad80756b438a846e245d8cea2fa185a0c5e67e4dceb04c"


def prefix(raw):
    if raw[:4] != MAGIC:
        raise ValueError("未验证的 BIN 版本")
    pos = 4

    def number():
        nonlocal pos
        if pos + 4 > len(raw):
            raise ValueError("BIN 文件头截断")
        value = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        return value

    def field():
        nonlocal pos
        n = number()
        if n > 1048576 or n > len(raw) - pos:
            raise ValueError("BIN 文字长度异常")
        pos += n
        return raw[pos - n : pos]

    fields = [field() for _ in range(17)]
    for _ in range(2):
        count = number()
        if count > 10000:
            raise ValueError("BIN 字符串表计数异常")
        for _ in range(count):
            field()
    key = fields[0].decode("ascii", "replace")
    if key not in NUMBER:
        raise ValueError("未验证的 BIN 方法 " + key[:24])
    return key, fields, pos


def params(key, a):
    def value(v):
        return float(f"{v:.7g}")

    u = a.view("<u4")
    p = np.array([value(v) for v in a[185:195]])
    if key == "SSF":
        p = np.r_[p, u[128:140], [value(v) for v in a[273:291]], value(a[199])]
    if key == "ECN":
        p = np.r_[p, int(u[164])]
    if key == "TPA":
        p = np.r_[p, value(a[246])]
    if key == "FTACV":
        p = np.r_[p, value(a[291])]
    if not np.isfinite(p).all():
        raise ValueError("BIN 采样设置含非有限数值")
    return p


@dataclass
class Record:
    key: str
    p: np.ndarray
    data: np.ndarray
    metadata: dict
    axis: np.ndarray | None = None
    source: dict | None = None


def chrono_steps(key, p, a, n):
    """Only attach boundaries when all independent fields describe the same trace."""
    width = float(a[197])
    points = int(a.view("<u4")[114])
    initial, final, high, low = map(float, p[:4])
    direction, count, dt = map(float, p[6:9])
    if (
        not 1 <= count <= 320
        or not count.is_integer()
        or not 1 <= points <= n
        or points * int(count) != n
        or not np.isfinite(width)
        or width <= 0
        or dt <= 0
        or not np.isclose(width, points * dt, rtol=2e-6, atol=0)
    ):
        return {}
    if key == "CA":
        if direction not in (0, 1) or not low <= initial <= high or low == high:
            return {}
        pair = (high, low) if direction else (low, high)
    else:
        pair = (final, initial)
    if pair[0] == initial:
        return {}
    return {
        "初始电位 / V": initial,
        "阶跃段数": int(count),
        "每段点数": points,
        "脉宽 / s": float(f"{width:.7g}"),
        "阶跃序列 / V vs. Ref.": [pair[i % 2] for i in range(int(count))],
        "设定值说明": "BIN 保存的阶跃程序，按段末采样点计数，非端子电位实测。",
    }


def details(key, fields, u, a, p, raw, n, tail, explicit):
    try:
        when = datetime(*map(int, u[99:105]))
        if not 1990 <= when.year <= 2100:
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("BIN 实验日期不完整或超出范围") from None
    info = {
        "格式": "CHI BIN · 21.02 布局",
        "方法": key,
        "原厂名称": fields[1].decode("gb18030", "replace")[:160],
        "实验时间": when.isoformat(sep=" "),
        "每通道点数": n,
        "方法编号": NUMBER[key],
        "坐标来源": ("文件坐标列" if explicit or key in Z else "原始采样参数"),
        "SHA-256": hashlib.sha256(raw).hexdigest(),
    }
    if key in ("CV", "LSV", "i-t") and not explicit and not tail:
        # Numeric header slot -> archive object -> 21.02 text converter.
        # 185/+310 and 199/+37C feed 0x597980 and 0x59A120, respectively.
        # Retain the time setting itself, not a guess from the last sample.
        if key == "i-t":
            info["起始电位 / V"] = float(p[0])
            if np.isfinite(a[199]) and a[199] > 0:
                info["运行时间设定 / s"] = float(f"{a[199]:.7g}")
        # 0x4CDD09/1B -> 0x50EA01/13 -> 0x59546C, A...F indexed from 1.
        # Only publish the model/source pair for the verified direct layout.
        model = {(920, 4): "CHI920D", (660, 5): "CHI660E"}.get((int(u[107]), int(u[157])))
        # No fitted, processed, dummy, RDE, preconditioned, stripping, auto
        # sensitivity, four-electrode, centered or compensated data.
        # The active Final E slot belongs only to CV (0x597DE0).
        # Center E and stripping conditions are read only on the LSV branch.
        special = (key == "CV" and u[82]) or (key == "LSV" and u[[19, 20, 46]].any())
        if special or u[5:19].any() or u[21:29].any() or u[[2, 77, 78, 88]].any() or a[215:217].any():
            info["原厂交换附加设置"] = "文件含额外设置、处理或非普通实验标志"
        elif model and u[1] == 1:
            info.update({"Data Source": "Experiment", "Instrument Model": model})
    if tail:
        info["未参与计算的尾部 / 字节"] = tail
    if key in ("CA", "CC") and not explicit:
        info.update(chrono_steps(key, p, a, n))
    if key in TRIAL or explicit:
        info["核验范围"] = "结构推断 · 缺少同布局原厂实文件对照"
    if key in {"CV", "LSV", "SCV", "TAFEL", "DPV", "NPV", "DNPV", "SWV", "ACV", "SHACV", "HMV", "FTACV"}:
        info["起始电位 / V"] = float(p[0])
        if key == "CV":
            info.update(
                {
                    "上限电位 / V": float(p[2]),
                    "下限电位 / V": float(p[3]),
                    # The stored final slot can be disabled; preserve its value
                    # without labelling it an actually measured endpoint.
                    "终止电位设定 / V": float(p[1]),
                }
            )
        else:
            info["终止电位 / V"] = float(p[1])
        info["电位间隔 / V"] = abs(float(p[8] if key in {"CV", "LSV", "SCV", "TAFEL", "FTACV"} else p[5]))
    if key in ("CV", "LSV", "SCV", "TAFEL"):
        info.update({"起扫方向": "正向" if p[6] else "负向", "扫描段数": float(p[7])})
    if key in ("CV", "LSV", "TAFEL") and p[4] > 0:
        info["扫速 / mV s⁻¹"] = float(p[4]) * 1000
    if key in {
        "CA",
        "CC",
        "CP",
        "STEP",
        "ISTEP",
        "IPAD",
        "PSA",
        "CPCR",
        "OCPT",
        "i-t",
        "BE",
        "DPA",
        "DDPA",
        "ECN",
    } or (key == "TPA" and not p[5]):
        info["采样间隔 / s"] = float(p[8])
    if key in {
        "CV",
        "LSV",
        "SCV",
        "TAFEL",
        "DPV",
        "NPV",
        "DNPV",
        "SWV",
        "ACV",
        "SHACV",
        "CA",
        "CC",
        "i-t",
    }:
        for i, label in [(195, "灵敏度设定 / A V⁻¹"), (196, "静置时间 / s")]:
            if np.isfinite(a[i]) and a[i] >= 0:
                info[label] = float(f"{a[i]:.7g}")
    return info


def compact_lsv(raw):
    # Legacy compact records without title or timestamp beyond the year.
    # Keep this layout narrowly defined rather than scanning arbitrary offsets.
    if len(raw) < 1460 or raw[11:496].strip(b"\0") or (len(raw) % 4):
        raise ValueError("缺失方法名称或不支持的精简 BIN")
    a = np.frombuffer(raw, "<f4")
    u = a.view("<u4")
    n = int(u[124])
    if n < 2 or n + 363 != len(a) or u[125] or u[126] != n or not 1990 <= u[127] <= 2100:
        raise ValueError("精简 BIN 点数或长度异常")
    p = a[213:223].astype(float).round(7)
    p[6] = float(p[1] > p[0])
    p[2], p[3] = max(p[:2]), min(p[:2])
    p[7] = 1
    y = a[363:].astype(float).reshape(n, 1)
    if not np.isfinite(y).all():
        raise ValueError("记录中存在非法数值")
    return Record(
        "LSV",
        p,
        y,
        {
            "格式": "精简 LSV",
            "方法": "LSV",
            "实验年份": int(u[127]),
            "每通道点数": n,
            "坐标来源": "原始采样参数（精简布局）",
            "SHA-256": hashlib.sha256(raw).hexdigest(),
            "核验范围": "无完整实验时间",
        },
    )


def imp_text_import_signature(key, fields, u, raw, pos, n):
    """Match only the observed single IMP 60-point native TXT-import layout.

    The validation slot is zero in the actual native imported file. Do not
    treat that as a universal missing count sentinel: the observed header
    signature, exact payload length and independent frequency coordinates
    must all agree. No guessed field semantics or inferred sampling axes.
    """
    if (
        key != "IMP"
        or n != 60
        or u[97] != 0
        or u[98] != 0
        or fields[1] != b"A.C. Impedance"
        or fields[9] != b""
        or any(u[i] for i in (48, 49, 84, 124, 125, 126, 127))
        or u[183] != 1
        or u[326] != 0x3F800000
        or u[73] != 1
    ):
        return False
    start = pos + NWORDS * 4
    if len(raw) != start + 60 * 4 * 4:
        return False
    data = np.frombuffer(raw, "<f4", count=60 * 4, offset=start).reshape(60, 4)
    if not np.isfinite(data).all() or not np.array_equal(data[:, 0], data[:, 1]):
        return False
    return hashlib.sha256(data[:, 0].astype("<f4").tobytes()).hexdigest() == IMP_TEXT_FREQ_SHA256


def _it_text_import(key, fields, a, u, raw, pos, n):
    """21.02 File → Import TXT → Save As, one current channel.

    A zero redundant count alone is never enough. Require the native
    empty annotation tables, paired clock words, separately written run
    time and a complete matrix. Never relabel this as an original acquisition.
    """
    if (
        key != "i-t"
        or n < 2
        or u[97]
        or u[98]
        or fields[1] != b"Amperometric i-t Curve"
        or any(fields[2:])
        or pos != len(MAGIC) + 19 * 4 + len(fields[0]) + len(fields[1])
        or len(raw) != pos + (NWORDS + n) * 4
        or any(u[j] for j in (17, 24, 27, 28, 48, 49, 84, 124, 125, 126, 127))
        or u[73] != 1
        or u[1] != 1
        or u[183] != 1
        or a[326] != 1
        or u[193] != u[194]
        or not np.isfinite(a[[185, 193, 195, 196, 199]]).all()
        or a[193] <= 0
        or a[195] <= 0
        or a[196] < 0
        or a[199] <= 0
    ):
        return False
    count = float(a[199]) / float(a[193])
    return abs(count - n) <= min(0.125, 2e-7 * n)


def unpack(raw):
    key, fields, pos = prefix(raw)
    if key == "LSV" and not fields[1] and pos == 83:
        return compact_lsv(raw)
    if len(raw) < pos + 4 * NWORDS or not fields[1]:
        raise ValueError("BIN 数值头截断或方法名缺失")
    a = np.frombuffer(raw, "<f4", count=NWORDS, offset=pos)
    u = a.view("<u4")
    if int(u[91]) != NUMBER[key]:
        raise ValueError("方法名与 BIN 内部方法编号不匹配")
    n = int(u[96])
    imported_imp = imported_it = False
    if n < 2 or u[97] != 0 or u[98] != n:
        imported_imp = imp_text_import_signature(key, fields, u, raw, pos, n)
        imported_it = _it_text_import(key, fields, a, u, raw, pos, n)
        if not (imported_imp or imported_it):
            raise ValueError("BIN 点数不一致或有附加记录")
    # Separate potential/time columns appear before the dependent channels.
    if any(u[i] for i in (2, 32, 42, 45, 77, 86)) or (u[27] and key != "DDPA"):
        raise ValueError("包含尚未核验的附加通道或拟合记录")
    explicit = bool(u[17] or u[24])
    if explicit and key in ({"SSF", "FTACV"} | Z):
        raise ValueError("当前未核验此方法的独立坐标标志")
    if u[73] not in (0, 1) or (not u[73] and key != "FTACV"):
        raise ValueError("无法确认测量列是否存在")
    p = params(key, a)
    width = WIDTHS[key]
    if key == "ECN":
        if p[10] not in (0, 1, 2):
            raise ValueError("不支持的电化学噪声模式")
        width = 1 + int(p[10] == 2)
    if key == "FTACV":
        # The first two reads are unconditional. A present +0xec measurement
        # column supersedes the first Y value. The standard X is then rebuilt.
        width = 2 + int(u[73])
    if explicit:
        width *= 2
    start = pos + NWORDS * 4
    tail = len(raw) - start - 4 * n * width
    if tail != 0 and not ((key == "IMP" and tail == 5) or (key == "BE" and u[28] and tail == 8 * n + 1)):
        raise ValueError("BIN 通道数或文件长度不符，文件可能尚未写完")
    data = np.frombuffer(raw, "<f4", count=n * width, offset=start).astype(float).reshape(n, width)
    if not np.isfinite(data).all():
        raise ValueError("记录中存在非法数值")
    axis = None
    if explicit:
        axis = data[:, 0]
        if not np.array_equal(data[:, : width // 2], np.broadcast_to(axis[:, None], (n, width // 2))):
            raise ValueError("不同通道的显式坐标不一致")
        data = data[:, width // 2 :]
    info = details(key, fields, u, a, p, raw, n, tail, explicit)
    if imported_it:
        info["原厂点数校验槽"] = 0
        info["核验范围"] = "原厂 TXT 导入另存的 i–t 单通道布局 · 按运行时间和采样间隔复核，非原始采集"
        info.pop("Data Source", None)
    if imported_imp:
        info["原厂点数校验槽"] = 0
        info["核验范围"] = "原厂 TXT 导入另存的 60 点 IMP 数值布局 · 采集参数未证，不视为原始仪器采集"
    source = None
    if key == "FTACV":
        data = data[:, -1:]
        axis, source = bin_axis(a, info, n)
    return Record(key, p, data, info, axis, source)


def sweep(key, p, n):
    start, end, high, low = p[:4]
    if key == "LSV":
        high, low = max(start, end), min(start, end)
        direction = np.sign(end - start)
        segments = 1
    else:
        direction = 1 if p[6] else -1
        segments = round(p[7])
        if p[6] not in (0, 1) or segments != p[7] or not 1 <= segments <= 1000000:
            raise ValueError("扫描段数或起扫方向异常")
    span = high - low
    if span <= 0 or not low <= start <= high:
        raise ValueError("起始电位超出扫描范围")
    step = abs(p[8])
    if step <= 0 or step > span * (1 + 2e-6):
        raise ValueError("扫描采样间隔异常")
    first = high - start if direction > 0 else start - low
    nominal = first + (segments - 1) * span
    if first <= 0 or not np.isclose(n * step, nominal, rtol=2e-5, atol=step * 1e-5):
        raise ValueError("扫描设定与记录点数不符")
    # CHI 21.02 0x46E146. CV alone centres samples for larger spacings.
    # The cast truncates toward zero, including for a negative potential.
    dv = float(np.float32(p[8]))
    if key == "CV" and dv >= 0.002:
        start = int((float(np.float32(start)) + direction * dv / 2) / 0.001 + 0.5) * 0.001
    if dv > 0:
        step = int(dv / 0.0001 + 0.5) * 0.0001
        if not step > 0:
            raise ValueError("低于已核验的 BIN 电位分辨率")
    x = np.arange(n)
    if key == "LSV":
        return start + direction * step * x
    distance = step * x
    if np.isclose(start, high, atol=1e-12, rtol=0) and direction < 0:
        return high - (span - abs(distance % (2 * span) - span))
    return low + span - abs((start - low + direction * distance) % (2 * span) - span)


def accumulated(start, inc, n):
    increments = np.full(n + 1, inc, dtype=np.float32)
    increments[0] = start
    return np.cumsum(increments)[1:].astype(float)
