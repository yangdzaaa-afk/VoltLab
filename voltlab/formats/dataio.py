"""Strict readers for selected CHI exports. SI units internally."""

import numpy as np

from voltlab.data import TraceName as TraceName
from voltlab.data.fourier import reopen_axis
from voltlab.data.noise import pair as pair_noise
from voltlab.formats.chi_archive import WIDTHS as WIDTHS
from voltlab.formats.chi_archive import accumulated, sweep, unpack
from voltlab.formats.chi_text import read_text
from voltlab.formats.vendor_direct import remember as remember_exchange


def block(raw):
    record = unpack(raw)
    return record.key, record.p, record.data


def channels(raw):
    r = unpack(raw)
    return decode_block(r.key, r.p, r.data, r.axis)


def decode_block(key, p, data, axis=None):
    n = len(data)
    step = abs(p[8])
    if not np.isfinite(p).all() or (
        step <= 0 and axis is None and key not in ("IMP", "IMPT", "IMPE", "HMV", "TPA")
    ):
        raise ValueError("采样参数异常")
    x = np.arange(n)
    y = data[:, 0]
    t = step * (x + 1) if axis is None else axis
    if axis is not None and (len(axis) != n or not np.isfinite(axis).all()):
        raise ValueError("文件坐标列异常")
    if key == "ECN":
        mode = int(p[10])
        if mode == 1:
            return [("电压", ("U", t, y, None))]
        out = [("电流", ("t", t, y, None))]
        if mode == 2:
            out.append(("电压", ("U", t, data[:, 1], None)))
        return out
    if key == "TPA":
        if not p[5]:
            if axis is None and step <= 0:
                raise ValueError("缺少 TPA 采样间隔")
            return [("", ("t", t, y, None))]
        if axis is None:
            if p[10] == p[1] or p[5] < 0:
                raise ValueError("TPA 电位范围或增量异常")
            axis = accumulated(p[10], np.sign(p[1] - p[10]) * p[5], n)
        return [("", ("E", axis, y, None))]
    if key == "FTACV":
        if p[7] not in (1, 2) or p[10] != n:
            raise ValueError("FTACV 点数或扫描段数不符")
        if axis is None:
            axis = reopen_axis(p[0], p[8], n, p[7])
        return [("", ("E", axis, y, None))]
    if key == "HMV":
        if axis is None:
            if not p[5] or p[1] == p[0]:
                raise ValueError("缺少 HMV 电位范围或增量")
            axis = accumulated(p[0], np.sign(p[1] - p[0]) * abs(p[5]), n)
        return [("", ("E", axis, y, None))]
    if key == "SSF":
        # 6 alternating sweep/hold pairs. End counts include empty slots.
        if len(p) != 41 or p[-1] <= 0 or p[21] != n:
            raise ValueError("SSF 段表不完整")
        out = []
        prev = 0
        for j, stop in enumerate(p[10:22].astype(int)):
            if not prev <= stop <= n:
                raise ValueError("SSF 分段位置异常")
            if stop == prev:
                continue
            slot = j // 2
            idx = np.arange(1, stop - prev + 1)
            if j % 2:
                axis = idx * p[-1]
                kind, label = "t", "阶跃"
            else:
                start, end = p[22 + slot], p[28 + slot]
                if not np.isclose(abs(end - start), len(idx) * step, rtol=2e-5):
                    raise ValueError("SSF 扫描段与点数不符")
                # SSF uses successive float32 additions, visible near zero.
                increments = np.full(len(idx) + 1, np.sign(end - start) * step, dtype=np.float32)
                increments[0] = start
                axis = np.cumsum(increments)[1:].astype(float)
                kind, label = "E", "扫描"
            out.append((f"第 {j + 1} 段 · {label}", (kind, axis, y[prev:stop], None)))
            prev = stop
        return out
    if key in ("IMP", "IMPT", "IMPE"):
        if not np.allclose(data[:, 0], data[:, 1]):
            raise ValueError("阻抗坐标列不一致")
        re_z, im_z = data[:, 2], data[:, 3]
        if key == "IMP":
            if min(y) <= 0:
                raise ValueError("频率异常")
            return [("", ("Z", re_z, -im_z, y))]
        kind = "ZE" if key == "IMPE" else "ZT"
        return [
            (label, (kind, y, v, None))
            for label, v in [("|Z|", np.hypot(re_z, im_z)), ("Re", re_z), ("Im", im_z)]
        ]
    if key in ("i-t", "CP", "OCPT", "CA", "CC", "STEP", "ISTEP", "IPAD", "PSA", "CPCR"):
        kind = {"CP": "V", "OCPT": "V", "CC": "C", "ISTEP": "V", "PSA": "V", "CPCR": "V"}.get(key, "t")
        return [("", (kind, t, y, None))]
    if key == "BE":
        return [("首块 · 电流", ("t", t, data[:, 1], None)), ("首块 · 电量", ("C", t, y, None))]
    if key == "DPA":
        return [
            ("差值", ("t", t, y - data[:, 1], None)),
            ("正向", ("t", t, y, None)),
            ("反向", ("t", t, data[:, 1], None)),
        ]
    if key == "DDPA":
        return [(f"通道 {j + 1}", ("t", t, v, None)) for j, v in enumerate(data.T)]
    start, end, high, low = p[:4]
    if axis is not None:
        e = axis
    elif key in ("CV", "LSV", "SCV", "TAFEL"):
        e = sweep(key, p, n)
    else:
        if not np.isclose(abs(end - start), n * step, rtol=2e-5):
            raise ValueError("扫描区间与点数不符")
        # CHI pulse/AC files store the first measurement after one increment.
        offset = int(key in ("DPV", "NPV", "DNPV", "SWV", "ACV", "SHACV"))
        e = start + np.sign(end - start) * step * (x + offset)
    if key in ("ACV", "SHACV", "SWV"):
        check = data[:, 1] - data[:, 2] if key == "SWV" else np.hypot(data[:, 1], data[:, 2])
        if not np.allclose(y, check, rtol=1e-4, atol=1e-12):
            raise ValueError("多通道关系不符合示例")
        labels = ["差值", "正向", "反向"] if key == "SWV" else ["幅值", "同相", "正交"]
        return [(label, ("E", e, v, None)) for label, v in zip(labels, data.T)]
    return [("", ("E", e, y, None))]


def binary(raw):
    return channels(raw)[0][1]


def bundle(path, noise=None):
    if path.suffix.lower() == ".vlrx":
        from voltlab.acquisition import rx_capture

        return rx_capture.bundle(path, TraceName)
    if path.suffix.lower() == ".tmp":
        from voltlab.formats import recovery

        return recovery.bundle(path, TraceName, noise)
    if path.suffix.lower() != ".bin":
        return text_bundle(path)
    return binary_bundle(path.name, path.read_bytes())


def binary_bundle(filename, raw):
    rec = unpack(raw)
    key, p, data = rec.key, rec.p, rec.data
    out = []
    for label, d in decode_block(key, p, data, rec.axis):
        name = TraceName(filename + (" · " + label if label else ""))
        name.technique = key
        name.metadata = dict(rec.metadata)
        if rec.source:
            name.source = rec.source.copy()
        if key == "BE":
            # Two separately selectable curves share the same measured block.
            # Keep the paired column, even if only one trace is saved to VLT.
            name.source = {"原表电量 / C": data[:, 0]} if d[0] == "t" else {"原表电流 / A": data[:, 1]}
        if label:
            name.metadata["通道"] = label
        if key in ("CV", "LSV", "TAFEL") and p[4] > 0:
            name.scan = float(p[4]) * 1000
        out.append((name, d))
    if len(out) == 1 and "Instrument Model" in rec.metadata:
        remember_exchange(out[0])
    if len(out) == 4:
        from voltlab.data.pulse_pairs import pair

        pair(out)
    return pair_noise(out)


def read(path):
    return bundle(path)[0][1]


def text_bundle(path):
    if path.suffix.lower() == ".csv":
        from voltlab.formats import portable_csv

        if (items := portable_csv.read(path)) is not None:
            return items
    from voltlab.formats import ec_lab_text, gamry_text

    if (items := gamry_text.read(path)) is not None:
        return items

    if (items := ec_lab_text.read(path)) is not None:
        return items
    return read_text(path, TraceName, on_source=remember_exchange)
