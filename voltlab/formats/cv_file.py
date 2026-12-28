"""Read and independently serialize the 21.02 .sim numerical record.

The original has no magic bytes. Check all counts, the length, and the reaction
string before interpreting fixed slots. JSON retains all VoltLab-only controls.
"""

import json
import struct

import numpy as np

from voltlab.analysis.simulation.chemistry import PRESETS, Network, mechanism, preset, validate

HEADER = struct.Struct("<7H13f")
SIZE = 438


def pack(o):
    cfg = validate(o)
    Network(cfg)
    steps = cfg["steps"]
    species = cfg["species"]
    equations = [q["eq"] for q in steps]
    text = ("\r\n".join(equations) + "\r\n").encode("ascii")
    if len(text) > 198 or not 0.00099999 <= cfg["step"] <= 0.06400001:
        raise ValueError("CHI 模拟文件的采样间隔为 1 至 64 mV，机理文本最多 198 字节")
    chosen = next(
        (i for i, seq in enumerate(list(PRESETS.values())[:10], 1) if " ".join(equations) == seq), 0
    )
    flags = cfg.get("legacy", {})
    header = HEADER.pack(
        1,
        int(cfg["dimensionless"]),
        chosen,
        int(cfg["system"] == "surface"),
        len(species),
        len(steps),
        int(flags.get("delay", 10)),
        cfg["temp"],
        cfg["area"],
        cfg["ru"],
        cfg["cdl"],
        cfg["init"],
        cfg["high"],
        cfg["low"],
        cfg["segments"],
        int(cfg["positive"]),
        cfg["rate"],
        float(flags.get("setting", 2.0)),
        float(flags.get("sensitivity", 1.0e-6)),
        cfg["step"],
    )
    kinetics = np.zeros((14, 3), "<f4")
    kinetics[:, 2] = 0.5
    for i, q in enumerate(steps, 1):
        kinetics[i] = q["k"], q["p"], q["alpha"]
    conc = np.zeros((10, 2), "<f4")
    conc[:, 1] = 1.0e-5
    for i, q in enumerate(species, 1):
        conc[i] = q["c"], q["d"]
    letters = ("\0" + "".join(s["name"] for s in species)).ljust(11, "\0")
    slots = "".join(eq.ljust(8, "\0") for eq in equations).ljust(112, "\0")
    out = (
        header
        + kinetics.tobytes()
        + conc.tobytes()
        + letters.encode("utf-16le")[:10]
        + slots.encode("utf-16le")[:112]
        + struct.pack("<H", len(text))
        + text
    )
    unpack(out)
    return out


def unpack(raw):
    if not SIZE < len(raw) <= SIZE + 199 or struct.unpack_from("<H", raw, SIZE - 2)[0] != len(raw) - SIZE:
        raise ValueError("SIM 记录长度不正确，本版支持 CHI 21.02 的短记录")
    head = HEADER.unpack_from(raw)
    profile, dim, choice, ads, ns, nr, delay = head[:7]
    if ads > 1 or dim > 1 or profile > 1 or choice > 10 or not 2 <= ns <= 9 or not 1 <= nr <= 11:
        raise ValueError("SIM 文件的体系标记或反应数不正确")
    system = "surface" if ads else "diffusion"
    vals = head[7:]
    if not np.isfinite(vals).all() or vals[8] not in (0, 1):
        raise ValueError("SIM 扫描条件异常")
    try:
        text = raw[SIZE:].decode("ascii")
    except UnicodeError as exc:
        raise ValueError("SIM 机理应为单字母和反应符号") from exc
    spec = mechanism(text, system)
    if ns != len(spec["species"]) or nr != len(spec["steps"]):
        raise ValueError("SIM 文件的物种或反应数和文本不一致")
    kinetics = np.frombuffer(raw, "<f4", 42, HEADER.size).reshape(14, 3)
    conc = np.frombuffer(raw, "<f4", 20, HEADER.size + 42 * 4).reshape(10, 2)

    def clean(v):
        return float(f"{v:.8g}")

    for i, q in enumerate(spec["steps"], 1):
        q.update(zip(["k", "p", "alpha"], map(clean, kinetics[i])))
    for i, q in enumerate(spec["species"], 1):
        q.update(zip(["c", "d"], map(clean, conc[i])))
    cfg = preset("E", system)
    cfg.update(spec)
    cfg.update(
        dimensionless=bool(dim),
        positive=bool(vals[8]),
        name=list(PRESETS)[choice - 1] if choice else "自定义",
        legacy=dict(delay=delay, profile=profile, setting=vals[10], sensitivity=vals[11]),
    )
    for k, v in zip("temp area ru cdl init high low segments _ rate _ _ step".split(), vals):
        if k != "_":
            cfg[k] = clean(v)
    return validate(cfg)


def load(path):
    if path.stat().st_size > 1_000_000:
        raise ValueError("模拟设置文件过大")
    if path.suffix.lower() == ".sim":
        return unpack(path.read_bytes())
    return validate(json.loads(path.read_text(encoding="utf-8-sig")))


def dump(cfg):
    return json.dumps(validate(cfg), ensure_ascii=False, allow_nan=False, indent=2).encode("utf8")
