"""Text and CSV import. Preserve printed columns when rebuilding rounded times."""

import csv
import hashlib
import re

import numpy as np

from voltlab.data.noise import pair as pair_noise
from voltlab.formats.fourier import text_metadata, text_section

TITLES = {
    "CV": "Cyclic Voltammetry",
    "LSV": "Linear Sweep Voltammetry",
    "TAFEL": "Tafel Plot",
    "SCV": "Staircase Voltammetry",
    "CA": "Chronoamperometry",
    "CC": "Chronocoulometry",
    "CP": "Chronopotentiometry",
    "OCPT": "Open Circuit Potential - Time",
    "CPCR": "Chronopotentiometry with Current Ramp",
    "BE": "Bulk Electrolysis with Coulometry",
    "i-t": "Amperometric i-t Curve",
    "DPV": "Differential Pulse Voltammetry",
    "NPV": "Normal Pulse Voltammetry",
    "DNPV": "Differential Normal Pulse Voltammetry",
    "SWV": "Square Wave Voltammetry",
    "ACV": "A.C. Voltammetry",
    "SHACV": "2nd Harmonic A.C. Voltammetry",
    "FTACV": "FT A.C. Voltammetry",
    "HMV": "Hydrodynamic Modulation Voltammetry",
    "IPAD": "Integrated Pulse Amperometric Detection",
    "TPA": "Triple Pulse Amperometry",
    "DPA": "Differential Pulse Amperometry",
    "DDPA": "Double Differential Pulse Amperometry",
    "SSF": "Sweep-Step Functions",
    "IMP": "A.C. Impedance",
    "IMPT": "Impedance - Time",
    "IMPE": "Impedance - Potential",
    "STEP": "Multi-Potential Steps",
    "ISTEP": "Multi-Current Steps",
    "PSA": "Potentiometric Stripping Analysis",
    "ECN": "Electrochemical Noise Measurement",
}
NAMES = {v.lower(): k for k, v in TITLES.items()} | {k.lower(): k for k in TITLES}
CURRENT = {"a": 1.0, "ma": 1e-3, "ua": 1e-6, "na": 1e-9, "pa": 1e-12}
VOLT = {"v": 1.0, "mv": 0.001}
TIME = {"sec": 1.0, "s": 1.0, "ms": 0.001, "min": 60.0, "h": 3600.0}
CHARGE = {"c": 1.0, "mc": 1e-3, "uc": 1e-6, "nc": 1e-9}
NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"
IMP_REAL = ("z'/ohm", "zre/ohm", "re(z)/ohm", "zreal/ohm")
IMP_IMAG = ("z''/ohm", "zim/ohm", 'z"/ohm', "im(z)/ohm", "zimag/ohm")
IMP_REAL_KEYS = frozenset(x.partition("/")[0] for x in IMP_REAL) | {"re"}
IMP_IMAG_KEYS = frozenset(x.partition("/")[0] for x in IMP_IMAG) | {"im"}
IMP_FREQ_KEYS = {"frequency", "freq", "f"}
DECIMAL_COMMA = re.compile(r"[+-]?(?:\d+,\d+|,\d+)(?:[eE][+-]?\d+)?\Z")


def decode(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeError:
        return raw.decode("gb18030")


def norm(s):
    s = re.sub(
        r"\s+",
        "",
        s.lower()
        .strip()
        .replace("μ", "u")
        .replace("µ", "u")
        .replace("ω", "ohm")
        .replace("′", "'")
        .replace("″", '"')
        .replace("−", "-"),
    )
    s = re.sub(
        r"^(time|t|potential|e|current|i[1-4]?|voltage|charge|q|frequency|freq|zre|zim|-?z\'\'|-?z\")(?:\(|\[)([a-z]+)(?:\)|\])$",
        r"\1/\2",
        s,
    )
    return s


def unit(s, names, options):
    key, _, u = s.partition("/")
    return options.get(u) if key in names else None


def columns(line, sep):
    if sep == " ":
        return line.split()
    if line.lstrip().startswith('"') or sep + '"' in line:
        return [v.strip() for v in next(csv.reader([line], delimiter=sep, skipinitialspace=True))]
    return [v.strip() for v in line.split(sep)]


def resistance_gain(label):
    """Convert explicit absolute impedance units; never infer area normalization."""
    _, _, units = norm(label).partition("/")
    if units == "mohm":
        # Prefix case is significant: milli-ohm and mega-ohm are not equal.
        if re.search(r"(?:/|\(|\[)M(?:Ω|ω|[Oo][Hh][Mm])(?:\)|\])?$", re.sub(r"\s+", "", label)):
            return 1e6
        return 1e-3
    return {"ohm": 1.0, "kohm": 1e3, "uohm": 1e-6}.get(units)


def impedance_layout(names, h):
    """Explicit frequency plus real/imaginary impedance, independent of column order.

    A partial or ambiguous impedance header must not become an I-t or E-I
    trace using the auxiliary DC columns which some workstations export.
    """
    keys = [field.partition("/")[0] for field in h]
    freq = [i for i, key in enumerate(keys) if key in IMP_FREQ_KEYS]
    real = [i for i, key in enumerate(keys) if key in IMP_REAL_KEYS]
    imag = [i for i, key in enumerate(keys) if key.lstrip("-") in IMP_IMAG_KEYS]
    if not freq or not (real or imag):
        return None
    if len(freq) != 1 or len(real) != 1 or len(imag) != 1:
        raise ValueError("阻抗表需唯一的带单位频率、实部及虚部列，请核对缺列或重复列")
    fi, ri, ii = freq[0], real[0], imag[0]
    fscale = unit(h[fi], IMP_FREQ_KEYS, {"hz": 1.0, "khz": 1e3})
    rscale, iscale = resistance_gain(names[ri]), resistance_gain(names[ii])
    if not fscale or not rscale or not iscale:
        raise ValueError("阻抗单位不明确或不是绝对阻抗，请核对频率和实、虚部单位")
    # The native VoltLab Nyquist ordinate is -Im(Z), not Im(Z).
    sign = 1 if keys[ii].startswith("-") else -1
    return (fi, fscale), (ri, rscale), (ii, sign * iscale)


def header(line):
    if not line or line[0] == "#" or re.match(NUM, line):
        return None
    for sep in ("\t", ",", ";", " "):
        if sep not in line or (sep == " " and "=" in line):
            continue
        names = columns(line, sep)
        h = [norm(s) for s in names]
        if len(h) < 2 or len(h) > 128:
            continue
        if impedance_layout(names, h):
            # An explicit EIS table can have a trailing delimiter, but empty
            # named columns and duplicated headings are never accepted.
            while names and not names[-1]:
                names.pop()
                h.pop()
            if any(not name for name in h) or len(h) != len(set(h)):
                raise ValueError("阻抗表头存在空列或重名列")
            return sep, names, h, "ZExplicit", 1.0, len(h)
        fp = unit(h[0], ("e", "potential"), VOLT)
        ft = unit(h[0], ("time", "t"), TIME)
        ff = unit(h[0], ("freq", "frequency"), {"hz": 1.0, "khz": 1000.0})
        if not (ft or fp or ff):
            continue
        if h == ["potential/v", "i/a__or__time/sec", "i/a"]:
            return sep, names, h, "SSF", 1.0, 2
        return sep, names, h, "Z" if ff else "E" if fp else "t", ft or fp or ff, len(h)
    return None


def setting(title, body):
    match = re.search(re.escape(title) + r"\s*=\s*(" + NUM + ")", body, re.I)
    if not match or not np.isfinite(float(match[1])):
        raise ValueError("缺失或无效的参数 " + title)
    return float(match[1])


def ssf(meta, a):
    dv = setting("Sweep Smpl Int (V)", meta)
    dt = setting("Step Smpl Int (s)", meta)
    if min(dv, dt) <= 0:
        raise ValueError("SSF 采样间隔异常")
    segments = re.split(r"(?im)^Segment\s*=\s*(\d+)\s*$", meta)[1:]
    pos = 0
    for no, body in zip(segments[::2], segments[1::2]):
        if "Step Time (s)" in body:
            size = setting("Step Time (s)", body) / dt
            label, axis = "阶跃", "t"
        else:
            size = abs(setting("Final E (V)", body) - setting("Init E (V)", body)) / dv
            label, axis = "扫描", "E"
        stop = pos + round(size)
        if not np.isclose(size, round(size)) or stop - pos < 2 or stop > a.shape[1]:
            raise ValueError("SSF 分段点数不符")
        yield f"第 {no} 段 · {label}", (axis, a[0, pos:stop], a[1, pos:stop], None)
        pos = stop
    if pos != a.shape[1]:
        raise ValueError("SSF 分段与文件长度不符")


def quantum(token):
    digits, _, power = token.lower().partition("e")
    return 10.0 ** max(-300, min(300, int(power or 0) - len(digits.partition(".")[2])))


def time_axis(original, tokens, scale, dt, info, source):
    repeats = int(np.count_nonzero(np.diff(original) == 0))
    if not repeats:
        return original
    info["原表相邻重复时间数"] = repeats
    if dt and dt > 0 and np.all(np.diff(original) >= 0):
        half_width = np.fromiter((quantum(t) * 0.5 * scale for t in tokens), dtype=float)
        for first in (1, 0):
            ideal = dt * (np.arange(len(original), dtype=float) + first)
            if np.all(np.abs(ideal - original) <= half_width + np.abs(ideal) * 1e-12):
                info["时间轴"] = "按文件采样间隔重建，逐行符合原表显示精度"
                info["最大时间修正 / s"] = float(max(abs(ideal - original)))
                source["原表时间 / s"] = original
                return ideal
    info["时间轴"] = "原表时间有重复，未重建。时间积分和频谱需先核对采样间隔"
    return original


def settings(lines):
    info = {}
    method = None
    rate = dt = None
    for line in lines:
        title = line.lower()
        if line.startswith("# 实验时间 · "):
            info["实验时间"] = line.partition(" · ")[2][:60]
        elif line.startswith("# "):
            label, _, value = line[2:].partition(" · ")
            if (
                label
                in {
                    "起始电位 / V",
                    "上限电位 / V",
                    "下限电位 / V",
                    "终止电位 / V",
                    "终止电位设定 / V",
                    "电位间隔 / V",
                    "扫描段数",
                    "采样间隔 / s",
                    "灵敏度设定 / A V⁻¹",
                    "静置时间 / s",
                    "未参与计算的尾部 / 字节",
                    "取点间隔",
                }
                and re.fullmatch(NUM, value)
                and np.isfinite(float(value))
            ):
                info[label] = float(value)
            elif label in ("坐标来源", "起扫方向", "核验范围", "有效数字") and value:
                info[label] = value[:160]
            continue
        elif title in NAMES:
            method = NAMES[title]
        elif " = " in line and len(info) < 80:
            key, _, v = line.partition(" = ")
            if len(key) > 72 or len(v) > 96 or not key.isascii():
                continue
            info[key] = v
            if re.fullmatch(NUM, v) and np.isfinite(float(v)):
                if norm(key) in ("scanrate(v/s)", "scanrate(mv/s)", "scanrate(v/sec)"):
                    rate = float(v) * (1 if "mv/" in norm(key) else 1000)
                if norm(key) in ("sampleinterval(s)", "sampleinterval(sec)", "sampleinterval(ms)"):
                    dt = float(v) * (0.001 if norm(key).endswith("(ms)") else 1)
        elif title.startswith(("instrument model:", "data source:", "channel ")):
            label, _, v = line.partition(":")
            info[label] = v.strip() or label
        elif re.search(r"\d{4}\s+\d{1,2}:\d\d:\d\d$", line):
            info["实验时间"] = line[:60]
    if method:
        info["方法"] = method
    return info, method, rate, dt


def table(path, kind, names, h, a, scale, tokens, lines, base, trace, block, section=""):
    info, method, rate, dt = settings(lines)
    info.update(base)
    info["每通道点数"] = len(a[0])
    if section:
        if method not in (None, "FTACV") or kind != "E":
            raise ValueError("FTACV 分区与文件方法或坐标冲突")
        method = "FTACV"
    if method == "FTACV" and kind == "E":
        info.update(text_metadata(info, section))
    source = {}
    x = a[0] * scale
    if kind == "t":
        x = time_axis(x, tokens, scale, dt, info, source)
    out = []

    def add(label, k, values, *, f=None, coord=None, extras=None, tech=None):
        title = " · ".join(v for v in [path.name, block, label] if v)
        name = trace(title)
        name.technique = method or tech
        name.scan = rate if k == "E" and rate and rate > 0 else None
        name.metadata = info.copy()
        if name.technique:
            name.metadata["方法"] = name.technique
        if name.scan:
            name.metadata["扫速 / mV s⁻¹"] = rate
        if label:
            name.metadata["通道"] = label
        name.source = source | dict(extras or {})
        axis = x if coord is None else coord
        if not all(np.isfinite(arr).all() for arr in (axis, values)):
            raise ValueError("数据超出量程")
        name.metadata["每通道点数"] = len(axis)
        out.append((name, (k, axis, values, f)))

    if kind == "ZExplicit":
        if method not in (None, "IMP"):
            raise ValueError("频率扫描的阻抗列与文件声明的方法不符，请核对原始记录")
        (fi, fscale), (ri, rscale), (ii, iscale) = impedance_layout(names, h)
        freq = a[fi] * fscale
        if not np.isfinite(freq).all() or min(freq) <= 0:
            raise ValueError("频率必须为有限正数")
        info.update(
            {
                "原始横坐标": names[ri],
                "原始纵坐标": names[ii],
                "原始频率列": names[fi],
                "坐标来源": f"按明确列读取：{names[fi]}、{names[ri]}、{names[ii]}；保留原始采样顺序",
            }
        )
        add(
            "",
            "Z",
            a[ii] * iscale,
            coord=a[ri] * rscale,
            f=freq,
            extras={s: y for j, (s, y) in enumerate(zip(names, a, strict=True)) if j not in (fi, ri, ii)},
            tech="IMP",
        )
        return out
    if method == "IMP":
        raise ValueError("阻抗频率扫描需带单位的频率、实部和虚部")
    if h[1] == "z/ohm" and kind in ("t", "E"):
        if any(not name for name in h) or len(h) != len(set(h)):
            raise ValueError("阻抗表头存在空列或重名列")
        extras = dict(zip(names[2:], a[2:], strict=True))
        if source.keys() & extras.keys():
            raise ValueError("阻抗原表附加列与保留时间列重名")
        add("", "ZT" if kind == "t" else "ZE", a[1], extras=extras)
        return out
    if kind == "SSF":
        for label, (k, axis, values, _) in ssf("\n".join(lines), a):
            add(label, k, values, coord=axis, tech="SSF")
        return out
    if kind in ("t", "E") and len(h) > 2 and h[1] in IMP_REAL and h[2].lstrip("-") in IMP_IMAG:
        zreal = a[1]
        zimag = -a[2] if h[2].startswith("-") else a[2]
        k = "ZE" if kind == "E" else "ZT"
        has_magnitude = len(h) >= 4 and h[3] in ("z/ohm", "|z|/ohm")
        zmag = a[3] if has_magnitude else np.hypot(zreal, zimag)
        extra_start = 4 if has_magnitude else 3
        if any(not name for name in h) or len(h) != len(set(h)):
            raise ValueError("阻抗表头存在空列或重名列")
        extras = dict(zip(names[extra_start:], a[extra_start:], strict=True))
        if source.keys() & extras.keys():
            raise ValueError("阻抗原表附加列与保留时间列重名")
        for label, values in [("|Z|", zmag), ("Re", zreal), ("Im", zimag)]:
            add(
                label,
                k,
                values,
                tech="IMPE" if k == "ZE" else "IMPT",
                extras=extras,
            )
        return out
    if kind == "Z":
        raise ValueError("请提供带单位的阻抗实部和虚部")
    shared = {
        ("total(i/a)", "in-phase(i/a)", "out-of-phase(i/a)"): ["幅值", "同相", "正交"],
        ("diff(i/a)", "for(i/a)", "rev(i/a)"): ["差值", "正向", "反向"],
    }
    if tuple(h[1:]) in shared:
        labels = shared[tuple(h[1:])]
        technique = ("DPA" if kind == "t" else "SWV") if labels[0] == "差值" else None
        for j, label in enumerate(labels, 1):
            add(label, kind, a[j], tech=technique)
        return out
    currents = []
    others = []
    for j, c in enumerate(h[1:], 1):
        factor = unit(c, ("current", "i", "i1", "i2", "i3", "i4"), CURRENT)
        if factor:
            currents.append((j, a[j] * factor))
            continue
        potential = unit(c, ("e", "potential", "voltage", "u"), VOLT)
        charge = unit(c, ("charge", "q"), CHARGE)
        if potential and kind == "t":
            others.append(
                (j, "U" if c.startswith(("voltage/", "u/")) or method == "ECN" else "V", a[j] * potential)
            )
        elif charge and kind == "t":
            others.append((j, "C", a[j] * charge))
        elif c in ("df/hz", "δf/hz") and kind == "t":
            others.append((j, "Q", a[j]))
        elif len(c) > 0:
            key = names[j]
            if key in source:
                raise ValueError("原表有重名列 " + key)
            source[key] = a[j]
    multi = len(currents) + len(others) > 1
    if kind == "t" and (method == "DDPA" or (method is None and len(currents) == 4)):
        # A generic four-electrode export is not necessarily a DDPA run.
        # Treat explicit pulse numbers as identities, never as their file positions.
        keys = [h[j].partition("/")[0] for j, _ in currents]
        if len(keys) > 1 and any(k in ("i1", "i2", "i3", "i4") for k in keys):
            if sorted(keys) != ["i1", "i2", "i3", "i4"]:
                raise ValueError("四路脉冲表头应分别为 i1、i2、i3、i4，请检查缺号或重复编号")
            currents = [row for _, row in sorted(zip(keys, currents, strict=True))]
            method = "DDPA"
    if kind == "t" and currents and any(k == "U" for _, k, _ in others):
        method = method or "ECN"
    if kind == "t" and currents and any(k == "C" for _, k, _ in others):
        method = method or ("BE" if h[1] == "charge/c" else None)
    for idx, (j, y) in enumerate(currents, 1):
        title = f"通道 {idx}" if len(currents) > 1 else "电流" if multi else ""
        extra = {"原表电量 / C": v for _, k, v in others if k == "C"}
        add(title, kind, y, extras=extra)
    for j, k, values in others:
        title = {"U": "电压", "V": "电位", "C": "电量", "Q": "频移"}[k] if multi else ""
        extra = (
            {"原表电流 / A": currents[0][1]}
            if k == "C" and method == "BE" and len(currents) == 1
            else None
        )
        add(title, k, values, extras=extra)
    if not out:
        raise ValueError("未找到可识别的信号列和单位")
    if len(out) == 4:
        from voltlab.data.pulse_pairs import pair

        pair(out)
    return pair_noise(out)


def read_text(path, trace, *, on_source=None):
    raw = path.read_bytes()
    body = decode(raw).replace("\r\r\n", "\n").splitlines()
    sections = []
    meta = []
    fields = None
    values = []
    tokens = []
    shared = []
    vertical = False
    cells = []
    for i, row in enumerate(body, 1):
        line = row.strip().strip("\ufeff")
        if not line:
            continue
        if line == "# VoltLab · 每个数值单独一行" and fields is None:
            vertical = True
            continue
        section, heading = text_section(line)
        head = header(heading)
        if cells and (head or line.lower().startswith("channel ")):
            raise ValueError(f"第 {i} 行前有未完成的换行数据")
        if head:
            if fields:
                sections.append((fields, values, tokens, meta))
                meta = shared.copy()
                values = []
                tokens = []
            fields = (*head, section)
            if not shared:
                shared = [s for s in meta if not s.lower().startswith("channel ")]
            continue
        if not fields:
            meta.append(line)
            continue
        if re.fullmatch(r"(?i)channel\s+\d+\s*:", line):
            sections.append((fields, values, tokens, meta))
            fields = None
            vertical = False
            meta = shared + [line]
            values = []
            tokens = []
            continue
        sep, names, h, kind, scale, n, _ = fields
        if vertical:
            cells.append(line)
            if len(cells) < n:
                continue
            cols, cells = cells, []
        else:
            cols = columns(line, sep)
        try:
            if kind == "ZExplicit" and not vertical:
                # Handle explicit EC-Lab impedance ASCII conventions without
                # changing the generic CHI/current-time parsing rules.
                while len(cols) > n and not cols[-1]:
                    cols.pop()
                if sep != ",":
                    cols = [s.replace(",", ".") if DECIMAL_COMMA.fullmatch(s) else s for s in cols]
            if len(cols) != n:
                raise ValueError
            nums = [float(s) for s in cols]
        except ValueError:
            raise ValueError(f"第 {i} 行异常，应有 {n} 个数值。请核对列数和单位") from None
        values.append(nums)
        tokens.append(cols[0])
    if cells:
        raise ValueError("换行数据末尾缺少数值")
    if fields:
        sections.append((fields, values, tokens, meta))
    if not sections:
        raise ValueError("未找到可识别的列名和单位，请检查 TXT 或 CSV 的表头")
    base = {"格式": "TXT / CSV", "SHA-256": hashlib.sha256(raw).hexdigest()}
    items = []
    for j, ((sep, names, h, kind, scale, n, section), values, tokens, meta) in enumerate(sections, 1):
        if len(values) < 2:
            raise ValueError(f"第 {j} 个数据区有效点不足")
        a = np.asarray(values).T
        if not np.isfinite(a).all():
            raise ValueError(f"第 {j} 个数据区存在非有限数值")
        group = section or (f"第 {j} 组" if len(sections) > 1 else "")
        items.extend(table(path, kind, names, h, a, scale, tokens, meta, base, trace, group, section))
    if (
        on_source
        and len(items) == 1
        and len(sections) == 1
        and "Instrument Model" in items[0][0].metadata
    ):
        on_source(items[0], lines=meta, names=names, sep=sep)
    return items
