"""Narrow IMP/Imp FT TXT candidate, based on the actual imp1 native header.

Only complete original records with corresponding template provenance are
accepted. No native BIN writer or undocumented binary parameter mapping.
"""

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from voltlab.formats import chi_text
from voltlab.formats.vendor_cv import acquisition_time, number
from voltlab.formats.vendor_cv_template import MAX_TEMPLATE
from voltlab.formats.vendor_imp_pair import COLUMNS, NORMALIZED, parse_template

REFERENCE_BIN = "0c86ec7771f974453c634a1e528201d83fc71032066c12e2e8cb646fa4eac574"
REFERENCE_TXT = "06c056a28c995b333cf423f7ea63577b304e81e9f416123748c9362b6f471076"
REFERENCE_TXT_AXIS = "3faf16335ce8b92622710a7a448d80b27f664ff13a41a8bbb0f4fb3de3852233"
REFERENCE_BIN_DATA = "d2a5680caf8c28cb7ead43bdc709810b59a3762f05d102a5386ea098069dbcc6"
REFERENCE_SETTINGS = (0.2, 1e5, 1.0, 0.005, 2.0)
PARAMETERS = (
    "Init E (V)",
    "High Frequency (Hz)",
    "Low Frequency (Hz)",
    "Amplitude (V)",
    "Quiet Time (sec)",
)
FIELDS = (
    "date",
    "method",
    "file",
    "source",
    "model",
    "header",
    "note",
    "parameter Init E (V)",
    "parameter High Frequency (Hz)",
    "parameter Low Frequency (Hz)",
    "Imp FT",
    "parameter Amplitude (V)",
    "parameter Quiet Time (sec)",
)
WARNING = (
    "只导出原始频率 Hz 和实/虚部 Ω；不改变符号、频点顺序或处理坐标。"
    "仅支持已核对 CHI920D Imp FT 单条原始记录和完全匹配的原厂 TXT。"
    "已核对 60 点数据互通，原厂另存 BIN 为单精度。重导出的频率上下限会改为实收首末频率，须保留 VLT。"
)


@dataclass(frozen=True)
class IMP:
    date: datetime
    x: np.ndarray
    y: np.ndarray
    f: np.ndarray
    origin_sha: str
    model: str
    parameters: tuple
    warning: str = WARNING


def parameters(info):
    try:
        values = tuple(number(info[k]) for k in PARAMETERS)
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ValueError("EIS 缺少可核对的完整原始采集参数") from None
    e, high, low, amplitude, quiet = values
    if not -10 <= e <= 10 or not 0 < low <= high or not 0 < amplitude <= 10 or quiet < 0:
        raise ValueError("EIS 原始采集参数不合理")
    return values


def checked(item):
    name, (kind, real, neg_imag, frequency) = item
    info = getattr(name, "metadata", None) or {}
    if getattr(name, "technique", None) != "IMP" or kind != "Z" or frequency is None:
        raise ValueError("仅支持完整单条原厂 EIS (IMP) 频率扫描")
    if info.get("方法") not in (None, "IMP"):
        raise ValueError("原始 EIS 方法标识冲突")
    if (
        any(info.get(k) for k in ("通道", "恢复提示", "核验范围", "未参与计算的尾部 / 字节", "内置电阻"))
        or "外接模拟电解池" in info
        or info.get("数据范围") == "导出片段"
        or info.get("接收状态") not in (None, "complete")
    ):
        raise ValueError("拒绝恢复、中断、诊断、多通道或附带未核验数据的 EIS")
    sha = info.get("SHA-256")
    if info.get("格式") == "CHI BIN · 21.02 布局" and sha == REFERENCE_BIN:
        # Only this independently paired actual source has verified settings.
        model, values = "CHI920D", REFERENCE_SETTINGS
    elif (
        info.get("格式") == "TXT / CSV"
        and info.get("Instrument Model") == "CHI920D"
        and info.get("Data Source") == "Experiment"
        and type(sha) is str
        and len(sha) == 64
    ):
        model, values = "CHI920D", parameters(info)
    else:
        raise ValueError(
            "EIS 须来自已核对的原厂 BIN/TXT 配对或同一原厂 Imp FT TXT；未知 BIN 参数不作猜测"
        )
    x, y, f = map(lambda a: np.asarray(a, dtype=float), (real, neg_imag, frequency))
    if (
        x.ndim != 1
        or x.shape != y.shape
        or x.shape != f.shape
        or not 2 <= len(x) <= 1_000_000
        or not all(np.isfinite(a).all() for a in (x, y, f))
        or np.any(f <= 0)
        or np.any(np.hypot(x, y) == 0)
    ):
        raise ValueError("EIS 原始频率、复阻抗或点数无效，零阻抗相角未核验")
    if sha == REFERENCE_BIN:
        if (
            hashlib.sha256(np.asarray(np.column_stack((f, x, y)), dtype="<f8").tobytes()).hexdigest()
            != REFERENCE_BIN_DATA
        ):
            raise ValueError("已核对原厂 BIN 的原始数组已变化")
    elif (
        len(f) != 60
        or hashlib.sha256(np.asarray(f, dtype="<f8").tobytes()).hexdigest() != REFERENCE_TXT_AXIS
    ):
        raise ValueError("仅支持已核对的 Imp FT 60 点频率布局")
    for label in ("每通道点数", "计划点数", "有效点数", "已记录点数"):
        if label in info:
            try:
                same = number(info[label]) == len(x)
            except (TypeError, ValueError, OverflowError):
                same = False
            if not same:
                raise ValueError("EIS 记录点数与原始参数不符：" + label)
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        for a in (x, y, f):
            narrowed = a.astype(np.float32)
            if not np.isfinite(narrowed).all() or np.any((a != 0) & (narrowed == 0)):
                raise ValueError("EIS 数值超出原厂 BIN 单精度可表示范围")
    return IMP(acquisition_time(info), x, y, f, sha, model, values)


def match_template(source, template):
    info, pairs, fields, observed, quantum = parse_template(template)
    if fields != FIELDS or info["Instrument Model"] != source.model:
        raise ValueError("仅支持已经核对的 Imp FT 原厂 EIS 五参数头部与型号")
    values = parameters(dict(pairs))
    if any(
        not math.isclose(a, b, rel_tol=2e-7, abs_tol=0)
        for a, b in zip(source.parameters, values, strict=True)
    ):
        raise ValueError("原始 EIS 与模板采集参数不一致")
    if source.date.replace(tzinfo=None, microsecond=0) != acquisition_time(info):
        raise ValueError("原始 EIS 与模板实验时间不一致")
    if (
        len(observed) != 60
        or hashlib.sha256(np.asarray(observed[:, 0], dtype="<f8").tobytes()).hexdigest()
        != REFERENCE_TXT_AXIS
    ):
        raise ValueError("仅支持已核对的原厂 Imp FT 60 点频率布局，不推断其他扫描或截断文件")
    if any(
        not math.isclose(a, b, rel_tol=2e-7, abs_tol=0)
        for a, b in zip(values, REFERENCE_SETTINGS, strict=True)
    ):
        raise ValueError("其他 Imp FT 采集参数尚未核验")
    digest = hashlib.sha256(template).hexdigest()
    expected = np.column_stack((source.f, source.x, -source.y))
    if observed.shape != (len(source.x), 5):
        raise ValueError("原始 EIS 与模板完整点数不一致")
    if source.origin_sha == REFERENCE_BIN:
        if digest != REFERENCE_TXT:
            raise ValueError("原始 BIN 尚无完整参数映射，仅允许已核对的同一原厂配套 TXT")
        if np.any(
            np.abs(expected - observed[:, :3])
            > np.minimum(quantum[:, :3] * 0.5000001, np.abs(expected) * 5e-4)
        ):
            raise ValueError("原始 EIS 逐点频率或复阻抗与原厂模板不一致")
    elif digest != source.origin_sha or not np.array_equal(expected, observed[:, :3]):
        raise ValueError("必须使用同一原始 EIS TXT 文件的完整频率和复阻抗")
    # Original native TXT prints finite precision. Validate magnitude and
    # angle against the rounding uncertainty of its signed Re/Im, rather than
    # falsely requiring equality to recalculated values from rounded columns.
    real, imag = observed[:, 1], observed[:, 2]
    magnitude = np.hypot(real, imag)
    uncertainty = np.hypot(quantum[:, 1], quantum[:, 2]) * 0.5000001
    if np.any(magnitude == 0) or np.any(uncertainty >= magnitude):
        raise ValueError("原厂 EIS 模长、相角无法由文本精度核定")
    angle = np.degrees(np.arctan2(imag, real))
    angle_delta = np.abs((observed[:, 4] - angle + 180) % 360 - 180)
    angle_uncertainty = np.degrees(np.arcsin(uncertainty / magnitude))
    if np.any(
        np.abs(observed[:, 3] - magnitude) > uncertainty + quantum[:, 3] * 0.5000001 + 1e-12
    ) or np.any(angle_delta > angle_uncertainty + quantum[:, 4] * 0.5000001 + 1e-12):
        raise ValueError("原厂 EIS TXT 的模长或相角与已记录实虚部冲突")
    return observed


def candidate(source, template, observed, *, synthetic=None):
    """Write after proven match; synthetic substitution is only for local verification."""
    real, imag = (source.x, -source.y) if synthetic is None else synthetic
    if synthetic is None and source.origin_sha != REFERENCE_BIN:
        # A native TXT prints rounded Re/Im and the independently computed
        # phase; retain its exact original reported derived values rather than
        # rederive precision never present in that file.
        mag, phase = observed[:, 3], observed[:, 4]
    else:
        mag = np.hypot(real, imag)
        phase = np.degrees(np.arctan2(imag, real))
    columns = np.column_stack((source.f, real, imag, mag, phase))
    if not np.isfinite(columns).all() or np.any(columns[:, 3] <= 0):
        raise ValueError("EIS 模长或相角无效")
    header = []
    for line in chi_text.decode(template).splitlines():
        clean = line.strip()
        if tuple(chi_text.norm(v) for v in clean.split(",")) == NORMALIZED:
            header.extend((", ".join(COLUMNS), ""))
            break
        if clean.startswith("File:"):
            line = "File: VoltLab-CHI-IMP.txt"
        if clean.startswith(("Header:", "Note:")):
            line = clean.partition(":")[0] + ": "
        header.append(line)
    result = "\r\n".join([*header, *(", ".join(f"{v:.17g}" for v in row) for row in columns)]) + "\r\n"
    try:
        return result.encode("ascii")
    except UnicodeEncodeError:
        raise ValueError("EIS 模板结构含未核对的非 ASCII 内容") from None


def encode(item, template, template_name="template.txt"):
    del template_name
    if len(template) > MAX_TEMPLATE:
        raise ValueError("原厂模板超出已核对范围")
    source = checked(item)
    observed = match_template(source, template)
    return candidate(source, template, observed), source.warning
