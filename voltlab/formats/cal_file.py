"""Strict interchange of the numeric sections of CHI analytical dialogs.

Names, titles and units from a legacy program must be reviewed. Several
21.02 writers count wide characters but pass that count to a byte writer.
"""

import json
import struct

import numpy as np

from voltlab.analysis.quantitation.calibration import clean, normalize_rows, scalar, single

METHODS = {100: "external", 101: "addition", 102: "report", 103: "time"}
SHAPES = ("gaussian", "diffusion", "sigmoid")
SIGNALS = ("raw", "semi", "derivative")
EXT = {"external": "cal", "addition": "sa", "xy": "xy", "report": "rep", "time": "td"}


class Reader:
    def __init__(self, raw):
        self.raw = raw
        self.pos = 0

    def read(self, n):
        if n < 0 or n > len(self.raw) - self.pos:
            raise ValueError("分析文件被截断或长度无效")
        self.pos += n
        return self.raw[self.pos - n : self.pos]

    def field(self, fmt):
        return struct.unpack("<" + fmt, self.read(struct.calcsize("<" + fmt)))

    def string(self, size="i", ansi=False):
        (n,) = self.field(size)
        if not 0 <= n <= (4095 if ansi else 255):
            raise ValueError("分析文件的文本字段过长")
        buf = self.read(n)
        if not ansi and (b"\0" in buf or buf.endswith(b"\x00\x00")):
            buf = buf[: len(buf) // 2 * 2]
            value = buf.decode("utf-16-le", "replace")
        else:
            value = buf.decode("gbk", "replace")
        return clean(value.split("\0")[0], 255)


def _strings(r, fields):
    out = {k: r.string() for k in fields}
    for _ in range(5):
        r.string()
    if r.pos != len(r.raw):
        raise ValueError("出现未识别的附加字段，请核对文件版本")
    return out


def unpack(raw):
    if len(raw) < 8 or len(raw) > 1000000:
        raise ValueError("分析文件大小异常")
    r = Reader(raw)
    key, version = r.field("ii")
    if key not in METHODS:
        return xy(raw)
    if version != 1:
        raise ValueError("未识别的分析文件版本")
    method = METHODS[key]
    out = dict(method=method)
    if key in (100, 101):
        r.read(40)
        pairs = np.array(r.field("20f")).reshape(-1, 2)
        r.read(20)
        out.update(_strings(r, ["xlabel", "xunit", "ylabel", "yunit", "title", "note"]))
        n = 6 if key == 100 else 5
        rows = []
        for i, (x, y) in enumerate(pairs[:n]):
            if i and x == 0 and y == 0:
                break
            rows.append(
                dict(
                    name="未加标" if i == 0 and key == 101 else "标准 " + str(i + 1),
                    role="standard",
                    x=0.0 if key == 101 and i == 0 else float(x),
                    y=float(y),
                )
            )
        if key == 100 and pairs[9, 1] != 0:
            rows.append(dict(role="sample", name="未知样品", y=float(pairs[9, 1]), x="", dilution=1))
        if not np.isfinite(pairs[: len(rows)]).all() or (key == 100 and not np.isfinite(pairs[9, 1])):
            raise ValueError("标定数据含无效数字")
        out.update(rows=rows, rule="chi21")
        return out
    if key == 102:
        n, shape, signal, report = r.field("4i")
    else:
        n = 1
        shape, signal, report = r.field("3i")
    if not (1 <= n <= 4 and 0 <= shape <= 2 and 0 <= signal <= 2 and report in (0, 1)):
        raise ValueError("报告设置或物种数无效")
    r.read(20)
    length = 4 if key == 102 else 1
    slopes = r.field("f" * length)
    offsets = r.field("f" * length)
    bounds = r.field("ff" * length)
    r.read(20)
    if key == 102:
        names = [r.string() for _ in range(4)]
        out.update(_strings(r, ["legacyFilename", "xunit", "title", "note"]))
    else:
        names = ["组分 1"]
        out.update(_strings(r, ["legacyFilename", "ylabel", "yunit", "title", "note"]))
        out["xunit"] = out["yunit"] if report == 0 else ""
    out.pop("legacyFilename", None)
    out.update(
        shape=SHAPES[shape],
        signal=SIGNALS[signal],
        quantity="height" if report else "concentration",
        policy="first",
        absolute=key == 102,
        scale="reference",
        unit="A",
        width=0.5,
        polarity="scan",
        segment=0,
        species=[
            dict(
                name=names[i] or f"组分 {i + 1}",
                slope=float(slopes[i]),
                intercept=float(offsets[i]),
                low=float(bounds[2 * i]),
                high=float(bounds[2 * i + 1]),
            )
            for i in range(n)
        ],
    )
    if not np.isfinite(
        [v[k] for v in out["species"] for k in ("slope", "intercept", "low", "high")]
    ).all():
        raise ValueError("报告参数含无效数字")
    return out


def xy(raw):
    r = Reader(raw)
    key, version = r.field("HH")
    if key != 0 or not 1 <= version <= 100:
        raise ValueError("请选择 CHI 标定、加标、报告、时间趋势或 XY 文件")
    size = "H" if version < 13 else "i"
    (n,) = r.field(size)
    if not 1 <= n <= 20000:
        raise ValueError("XY 点数不在支持范围")
    pairs = np.frombuffer(r.read(8 * n), dtype="<f4").reshape(n, 2)
    if not np.isfinite(pairs).all():
        raise ValueError("XY 数据含无效值")
    out = {
        k: r.string(size, True) for k in ("series", "xlabel", "xunit", "ylabel", "yunit", "title", "note")
    }
    r.read(12 + 10 * struct.calcsize("<" + size) + 40)
    if r.pos != len(raw):
        raise ValueError("未识别的 XY 附加字段")
    out.update(
        method="xy",
        rule="none",
        rows=[
            dict(name=str(i + 1), role="standard", x=float(x), y=float(y))
            for i, (x, y) in enumerate(pairs)
        ],
    )
    return out


def _string(s, ansi=False):
    s = str(s or "").replace("\0", "")
    if ansi:
        try:
            buf = s.replace("µ", "u").replace("μ", "u").encode("gbk")
        except UnicodeEncodeError:
            raise ValueError("旧版 XY 文本不支持这个字符，请调整单位或保存为 JSON") from None
    else:
        buf = (s + "\0").encode("utf-16-le") if s else b""
    if len(buf) > (254 if not ansi else 1023):
        raise ValueError("标题或备注超过旧版文件支持范围，请缩短或使用 JSON")
    return struct.pack("<i", len(buf)) + buf


def pack(o):
    method = o.get("method")
    if method == "xy":
        rows = normalize_rows(o)
        if not 1 <= len(rows) <= 1024:
            raise ValueError("旧版 XY 支持 1–1024 个坐标点")
        data = single([[d["x"], d["y"]] for d in rows]).astype("<f4")
        head = struct.pack("<HHi", 0, 100, len(rows))
        return (
            head
            + data.tobytes()
            + b"".join(
                _string(o.get(k, ""), True)
                for k in ("series", "xlabel", "xunit", "ylabel", "yunit", "title", "note")
            )
            + bytes(92)
        )
    if method not in METHODS.values():
        raise ValueError("体积校正仅能以 VoltLab 格式保存")
    head = struct.pack("<ii", next(k for k, v in METHODS.items() if v == method), 1)
    if method in ("external", "addition"):
        rows = normalize_rows(o)
        sample = [d for d in rows if d["role"] == "sample"]
        standards = [d for d in rows if d["role"] == "standard"]
        sa = method == "addition"
        if not (2 if sa else 3) <= len(standards) <= (5 if sa else 6):
            raise ValueError("旧版支持 3–6 个标准点或 1–4 次加标")
        if len(sample) > 1 or (sample and (sample[0]["y"] == 0 or sample[0]["dilution"] != 1)):
            raise ValueError("旧版外标法只支持一个非零未知样品且不保存稀释倍数")
        if sa and (standards[0]["x"] != 0 or standards[0]["y"] == 0):
            raise ValueError("首行应为非零的未加标信号，横坐标为 0")
        table = np.zeros((10, 2), dtype="<f4")
        for i, d in enumerate(standards):
            table[i] = single([d["x"], d["y"]])
            if i and not table[i].any():
                raise ValueError("原厂将中间的全零行视为结束")
        if sample:
            table[9, 1] = single(sample[0]["y"])
        raw = head + bytes(40) + table.tobytes() + bytes(20)
        values = [o.get(k, "") for k in ("xlabel", "xunit", "ylabel", "yunit", "title", "note")]
    else:
        items = o.get("species", [])
        n = len(items)
        num = 4 if method == "report" else 1
        if not 1 <= n <= num:
            raise ValueError("原厂报告支持 1–4 个组分，趋势文件仅支持 1 个")
        if (
            o.get("scale") != "reference"
            or bool(o.get("absolute")) != (num == 4)
            or o.get("policy") != "first"
        ):
            raise ValueError(
                "旧版要求参比电位、首峰，多组分报告取绝对值，时间趋势保留符号。其他设置请保存为 JSON"
            )
        if (
            o.get("polarity", "scan") != "scan"
            or scalar(o.get("segment", 0))
            or scalar(o.get("width", 0.5)) != 0.5
        ):
            raise ValueError("旧报告不能保留指定方向、扫描段或搜索宽度。请用 JSON 保存这些设置")
        q = int(o.get("quantity") == "height")
        gain = {"A": 1.0, "mA": 1e3, "µA": 1e6, "nA": 1e9}[o.get("unit", "A")]
        raw = head + (struct.pack("<i", n) if num == 4 else b"")
        raw += struct.pack("<3i", SHAPES.index(o["shape"]), SIGNALS.index(o["signal"]), q) + bytes(20)
        vals = np.zeros((num, 4), dtype="<f4")
        for i, d in enumerate(items):
            m = scalar(d.get("slope") or 0) / gain
            b = scalar(d.get("intercept") or 0) / gain
            if not q and single(m) <= 0:
                raise ValueError("原厂报告斜率必须为正")
            vals[i] = single([m, b, scalar(d.get("low")), scalar(d.get("high"))])
        raw += vals.T[0].tobytes() + vals.T[1].tobytes() + vals[:, 2:].tobytes() + bytes(20)
        names = [d.get("name", "") for d in items] + [""] * (num - n)
        values = (
            names + ["", o.get("xunit", "")]
            if num == 4
            else [
                "",
                o.get("ylabel", ""),
                {"raw": "A", "semi": "A/V^0.5", "derivative": "A/V"}[o["signal"]]
                if q
                else o.get("xunit", ""),
            ]
        )
        values.extend([o.get("title", ""), o.get("note", "")])
    return raw + b"".join(_string(s) for s in values) + bytes(20)


def load(path):
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("定量文件过大")
    raw = path.read_bytes()
    if path.suffix.lower() == ".json":
        d = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(d, dict) or d.get("format") != "VoltLab.Quant.1":
            raise ValueError("请选择 VoltLab 定量文件")
        config = d.get("config", {})
        if config.get("method") not in (*EXT, "volume"):
            raise ValueError("未识别的定量方式")
        if len(config.get("rows", [])) > 20000 or len(config.get("species", [])) > 12:
            raise ValueError("定量文件超过支持行数")
        return dict(config=config, notice="已载入 " + path.name)
    d = unpack(raw)
    return dict(config=d, notice="已读旧格式。请核对单位和文字，旧版本保存时可能截短文本。")
