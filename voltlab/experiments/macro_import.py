"""CHI macro *reader*: build reviewable offline plans. Nothing is executed."""

import hashlib
import math
import re
import struct
from pathlib import PureWindowsPath

import numpy as np

from voltlab.experiments.methods import CODES, FIELDS, METHODS
from voltlab.experiments.station import validate
from voltlab.formats.chi_text import decode

TECH = {CODES.get(k, k).lower(): k for k in METHODS}
TECH.update({k: k for k in METHODS})
ALIASES = {
    "lssv": "lsv",
    "scp": "scv",
    "scsv": "scv",
    "dpp": "dpv",
    "dpsv": "dpv",
    "npp": "npv",
    "npsv": "npv",
    "swsv": "swv",
    "acp": "acv",
    "acsv": "acv",
    "shacp": "shacv",
    "shacsv": "shacv",
    "dnpp": "dnpv",
    "dnpsv": "dnpv",
}
TECH.update(ALIASES)
LIMITS = {
    "abortov": "overflow",
    "abortigt": "above",
    "abortilt": "below",
    "abortq": "charge",
    "abort10s": "steady",
}
DIRECT = set("ei eh el ef pn sens qt freq rpm".split())
PULSED = set("scv dpv npv dnpv swv acv shacv impe hmv".split())
FLAG = {
    "auxon": ("aux", "on"),
    "auxoff": ("aux", "off"),
    "autosens": ("auto", "on"),
    "impautosens": ("auto", "on"),
    "e1on": ("electrode", "on"),
    "e1off": ("electrode", "off"),
    "ecni": ("signal", "i"),
    "ecne": ("signal", "e"),
    "ecn2": ("signal", "both"),
    "priot": ("switch", "time"),
    "prioe": ("switch", "potential"),
}
for gain in (1, 10, 100, 1000):
    FLAG["ecngain" + str(gain)] = ("gain", str(gain))


def number(v):
    try:
        n = float(v)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("缺少有效数值") from None
    if not math.isfinite(n) or abs(n) > 1e12:
        raise ValueError("数值无效或过大")
    return n


def fmt(n):
    return format(float(n), ".12g")


def mv(value):
    # 21.02 uses an x87 divide by the float representation of a millivolt.
    units = float(np.float32(number(value))) / float(np.float32(0.001))
    return int(units + (0.5 if units >= 0 else -0.5)) * 0.001


def cv_limits(ei, eh, el, pn):
    start, high, low = map(mv, (ei, eh, el))
    if high == low:
        high, low = max(start, high), min(start, low)
    elif high < low:
        high, low = low, high
    if start >= high and high != low:
        pn = "n"
    elif start <= low and high != low:
        pn = "p"
    return start, high, low, pn


def read_commands(raw, mcr=False):
    if len(raw) > 3 * 1024 * 1024:
        raise ValueError("宏文件过大，请检查是否误选了实验数据")
    if mcr:
        if len(raw) < 4 or struct.unpack_from("<I", raw)[0] != len(raw) - 4:
            raise ValueError("MCR 文本长度不符")
        raw = raw[4:]
    body = decode(raw).replace("\r\r\n", "\n")
    if "\0" in body:
        raise ValueError("宏文本含不可解析字符")
    commands = []
    for i, s in enumerate(body.splitlines(), 1):
        line = re.split(r"[#;]", s, maxsplit=1)[0].strip()
        if not line:
            continue
        if re.match(r"(?i)^(?:[a-z]:\\|\\\\)", line):
            key, arg = "folder", line
        else:
            parts = re.split(r"[:=]", line, maxsplit=1)
            key = "".join(parts[0].split()).lower()
            arg = parts[1].strip() if len(parts) > 1 else ""
        if len(key) > 40 or len(arg) > 4096 or len(commands) > 20000:
            raise ValueError(f"第 {i} 行过长或命令数过多")
        if key == "end":
            break
        commands.append((i, key, arg))
    return commands


def expand(commands):
    loop = []
    count = 0
    total = 0
    for line, key, v in commands:
        if key == "for":
            if count:
                raise ValueError(f"第 {line} 行存在嵌套循环，无法确定实验顺序")
            n = number(v)
            if not n.is_integer() or not 1 <= n <= 999:
                raise ValueError(f"第 {line} 行循环次数应为 1 至 999 的整数")
            count = int(n)
        elif key == "next":
            if not count:
                raise ValueError(f"第 {line} 行缺少 for")
            if len(loop) * count + total > 50000:
                raise ValueError("循环展开后指令过多")
            for idx in range(1, count + 1):
                for command in loop:
                    total += 1
                    yield *command, idx
            count = 0
            loop = []
        elif count:
            loop.append((line, key, v))
        elif re.fullmatch(r"(?:for|next)[a-z]", key) or key in (
            "sub",
            "call",
            "ret",
            "goto",
            "if",
            "else",
        ):
            raise ValueError(f"第 {line} 行含 {key}，无法安全展开流程")
        else:
            total += 1
            yield line, key, v, 0
    if count:
        raise ValueError("缺少 next，无法展开循环")


def mapping(k, keyword):
    if keyword == "si":
        dest = {"ca": "fast", "cc": "fast", "impt": "zdt"}.get(
            k, "dt" if k in ("it", "be", "step", "istep", "cp", "cpcr", "ecn", "psa", "ocp") else "si"
        )
        return dest, 1000 if dest == "si" else 1
    if keyword == "st":
        return ("dt" if k == "ssf" else "duration"), 1
    if keyword == "cl":
        return (
            "count"
            if k in ("ca", "cc")
            else "cycles"
            if k in ("istep", "step", "hmv")
            else "segments"
            if k in ("cp", "scv", "tafel")
            else "cl"
        ), 1
    if keyword == "v":
        return ("rate" if k == "cpcr" else "slow" if k == "tafel" else "v"), 1000
    if keyword == "incre" and k in PULSED:
        return "si", 1000
    if keyword == "freq" and k == "hmv":
        return "modfreq", 1
    if keyword == "pw":
        return ("pulse" if k in ("ca", "cc") else "width"), 1
    if keyword == "ia" and k == "cpcr":
        return "final", 1000
    if keyword == "cl1" and k in ("impt", "impe"):
        return "zcycles", 1
    if k == "psa" and keyword == "depe":
        return "ei", 1
    if keyword in DIRECT:
        return keyword, 1
    return {
        "ht": ("hold", 1),
        "prod": ("period", 1),
        "amp": ("amp", 1000),
        "sw": ("sample", 1),
        "pw1": ("width1", 1),
        "pw2": ("width2", 1),
        "modamp": ("modulation", 1),
        "iratio": ("ratio", 1),
        "bepe": ("pre", 1),
        "bept": ("preTime", 1),
        "dept": ("deposit", 1),
        "fh": ("high", 1),
        "fl": ("low", 1),
        "i": ("current", 1000),
        "ic": ("current", 1000),
        "ia": ("anodic", -1000),
        "tc": ("cathTime", 1),
        "ta": ("anTime", 1),
        "heht": ("highT", 1),
        "leht": ("lowT", 1),
    }.get(keyword, (None, 1))


def series(k, values):
    if k not in ("ssf", "step", "istep"):
        return None
    dest, keys, limit = {
        "ssf": ("sequence", ["ei", "ef", "v", "es", "st"], 6),
        "step": ("steps", ["es", "st"], 12),
        "istep": ("currents", ["is", "st"], 12),
    }[k]
    rows = []
    for i in range(1, limit + 1):
        raw = [values.get(s + str(i)) for s in keys]
        if all(v is None for v in raw):
            continue
        if not k == "ssf" and raw[-1] is not None and number(raw[-1]) == 0:
            continue
        if any(v is None for v in raw):
            raise ValueError(f"第 {i} 组阶跃条件不全")
        rows.append(
            ":".join(fmt(number(v) * (1000 if key in ("v", "is") else 1)) for key, v in zip(keys, raw))
        )
    return (dest, ",".join(rows)) if rows else None


def translate(k, inputs, initial, limit):
    data = {key: FIELDS[key][1] for key in METHODS[k][1]}
    specified = set()
    notes = []
    unmapped = set()
    if initial:
        for key in data:
            if key in initial:
                data[key] = initial[key]
    for key, value in inputs.items():
        if re.fullmatch(r"(?:es|is|st|ei|ef|v)\d+", key) and k in ("step", "ssf", "istep"):
            continue
        if key in FLAG:
            dest, v = FLAG[key]
        else:
            dest, scale = mapping(k, key)
            if key == "pn" and k == "cp":
                dest = "initial"
                v = {"p": "c", "n": "a"}.get(value.lower())
                if not v:
                    raise ValueError("CP 极性需为 p 或 n")
            elif key == "pn":
                v = value.lower()
            elif not dest:
                unmapped.add(key)
                continue
            else:
                v = fmt(number(value) * scale)
        if dest not in data:
            unmapped.add(key)
            continue
        if dest == "ei" and key == "depe" and k != "psa":
            unmapped.add(key)
            continue
        data[dest] = v
        specified.add(dest)
    seq = series(k, inputs)
    if seq:
        data[seq[0]] = seq[1]
        specified.add(seq[0])
    if limit and limit["mode"] == "charge" and "charge" in data:
        data["charge"] = fmt(limit["value"])
        specified.add("charge")
    if k in ("cv", "ca") and {"ei", "eh", "el"} <= specified:
        old = [data[v] for v in ("ei", "eh", "el", "pn")]
        start, high, low, pn = cv_limits(*old)
        data.update(ei=fmt(start), eh=fmt(high), el=fmt(low), pn=pn)
        if start in (high, low) and high != low:
            specified.add("pn")
        if any(number(v) != w for v, w in zip(old, [start, high, low])) or old[-1] != pn:
            if old[1] == old[2] or number(old[1]) == number(old[2]):
                notes.append("原高低限相同，采用起点与该限值构成范围")
            if number(old[1]) < number(old[2]):
                notes.append("高低限已按原厂运行前规则调换")
            notes.append(
                f"整理后 {low:g} 至 {high:g} V，起点 {start:g} V，起扫"
                + ("正向" if pn == "p" else "负向")
            )
    elif k in ("cp", "cpcr", "istep", "ocp") and {"eh", "el"} <= specified:
        high, low = mv(data["eh"]), mv(data["el"])
        if high < low:
            notes.append("高低限已按原厂运行前规则调换")
        data.update(eh=fmt(max(high, low)), el=fmt(min(high, low)))
    assumed = [key for key in data if key not in specified and str(data[key]).strip()]
    return data, assumed, notes, sorted(unmapped)


def parse_macro(raw, filename, reference, area="", template=None):
    commands = read_commands(raw, filename.lower().endswith(".mcr"))
    digest = hashlib.sha256(raw).hexdigest()
    entries = []
    issues = []
    pending = {}
    actions = []
    controls = {}
    limit = None
    technique = None
    identifier = ""
    last = None
    delay = 0.0
    info = {}
    seen = set()

    def issue(line, text):
        if (line, text) not in seen:
            issues.append({"line": line, "text": text})
            seen.add((line, text))

    def target():
        return pending.setdefault(technique, {})

    for line, key, arg, loop in expand(commands):
        if key == "folder":
            info["folder"] = True
            continue
        if key == "tech":
            identifier = arg.lower().strip()
            technique = TECH.get(identifier)
            if not technique:
                issue(line, "未识别的方法 " + identifier[:32])
            elif identifier in ALIASES:
                issue(line, "按主方法展示 " + identifier + "，溶出或极谱附加设置须核对")
            continue
        if key in ("save", "tsave"):
            if not arg:
                issue(line, "保存名称为空")
            elif last is None:
                issue(line, "保存前没有可归属的 run")
            else:
                name = PureWindowsPath(arg.strip('"')).name
                if not name or name in (".", ".."):
                    issue(line, "没有有效的保存名")
                    continue
                if loop:
                    name = name[:5] + str(loop)
                mode = "bin" if key == "save" else "txt"
                item = {"kind": mode, "name": name, "line": line}
                if loop:
                    item["template"] = arg[:64] if not ("/" in arg or "\\" in arg) else name
                last["saves"].append(item)
                if (mode, name.casefold()) in info:
                    issue(line, "出现重复文件名 " + name + "，原宏可能覆盖同名记录")
                info[mode, name.casefold()] = True
                if len(last["saves"]) == 1 or key == "save":
                    last["name"] = name
                    if last["row"]:
                        last["row"]["name"] = name
            continue
        if key == "fileoverride":
            issue(line, "原宏允许覆盖已有文件，本次导入不采用此选项")
            continue
        if key in ("header", "note"):
            controls[key] = arg[:500]
            continue
        if key in ("delay", "purge", "stir"):
            t = number(arg)
            if not 1 <= t <= 32000:
                raise ValueError(f"第 {line} 行 {key} 时长超出范围")
            actions.append({"type": key, "seconds": t, "line": line})
            if key == "delay":
                delay += t
            else:
                issue(line, "保留 " + key + " 时长作记录，不执行附件操作")
            continue
        if key == "noabort":
            limit = None
            continue
        if key in LIMITS:
            high = {"abortq": 100000, "abort10s": 1}.get(key, 2)
            v = 0 if key == "abortov" else number(arg)
            if not 0 <= v <= high:
                raise ValueError(f"第 {line} 行 {key} 限值不在 0 至 {high} 之间")
            limit = {"mode": LIMITS[key], "value": v, "line": line}
            continue
        if key == "abortchgt":
            controls["interval"] = number(arg)
            continue
        if key == "run":
            if len(entries) >= 500:
                raise ValueError("宏超过 500 个实验，请分批编排")
            idx = len(entries) + 1
            title = f"{identifier.upper() or '实验'}_{idx:02}"
            last = dict(
                line=line,
                loop=loop,
                name=title,
                tech=technique,
                saves=[],
                row=None,
                missing=[],
                notes=[],
                error="",
            )
            entries.append(last)
            selected = technique
            fields = None
            if not selected and not identifier and template:
                from voltlab.experiments.current_units import current_rebase
                from voltlab.experiments.station import rebase

                selected = template["tech"]
                # CHI macro parameters always use physical current entry
                # units. Do not relabel a density-tagged template as mA.
                fields = current_rebase(dict(template, fields=rebase(template, "raw")), "absolute")
                last["tech"] = selected
                last["notes"].append("原宏未写方法，已按选定实验模板补入")
            if not selected:
                last["error"] = "缺少方法和原有参数" if not identifier else "未识别的方法 " + identifier
                actions = []
                continue
            try:
                specified = target().copy()
                data, missing, notes, unknown = translate(selected, specified, fields, limit)
                if unknown:
                    issue(line, "未映射的命令 " + ", ".join(unknown)[:200])
                last["notes"].extend(notes)
                last["missing"] = missing
                origin = dict(
                    file=filename,
                    sha256=digest,
                    line=line,
                    index=idx,
                    loop=loop,
                    inputs=specified,
                    saves=last["saves"],
                    assumed=missing,
                    notes=last["notes"],
                    unmapped=unknown,
                    controls=controls.copy(),
                    before=actions,
                    limit=limit,
                )
                row = dict(
                    version=2,
                    tech=selected,
                    ref=reference.copy(),
                    area=area,
                    basis="raw",
                    fields=data,
                    name=title,
                    macro=origin,
                )
                try:
                    summary = validate([row])[0]
                    last.update(row=row, summary=summary)
                except ValueError as e:
                    last["error"] = str(e)
                    last["draft"] = row
            except ValueError as e:
                last["error"] = str(e)
            actions = []
            continue
        if key in ("beep", "macrotest"):
            if key == "macrotest":
                issue(line, "原宏含 macrotest，仅供检查")
            continue
        if key in (
            "eiincr",
            "ehincr",
            "elincr",
            "efincr",
            "vincr",
            "pwincr",
            "deptincr",
            "rpmincr",
            "rpmsqrtincr",
        ):
            base = key[:-4]
            if base in target() and key in ("vincr", "pwincr", "deptincr"):
                target()[base] = fmt(number(target()[base]) + number(arg))
            elif number(arg) != 0:
                issue(line, "保留未确定的递增指令 " + key + "，更新条件前请核对")
                target()[key] = arg
            continue
        if key in ("auxon", "auxoff"):
            target().pop("auxoff" if key == "auxon" else "auxon", None)
        if key in ("noabort", "sens", "autosens"):
            target().pop("autosens", None)
        if key in ("eio", "eho", "elo", "efo", "eiocenter", "eioei", "eioef", "efoei", "efoef"):
            issue(line, "依赖开路实测电位 " + key + "，不能只据宏还原")
        if (
            key not in FLAG
            and mapping(technique, key)[0] is None
            and not re.fullmatch(r"(?:es|is|st|ei|ef|v)\d+", key)
        ):
            issue(line, "只记录命令 " + key + "，不执行")
        # Retain the spelling and value of method parameters for audit. Never
        # evaluate script text, expand environment variables or open paths.
        target().pop(key, None)
        target()[key] = arg[:256] if not re.search(r"[\\/:]", arg) else "（路径省略）"
    if not entries:
        raise ValueError("没有读取到 run。请选择含运行步骤的 MCR 或宏文本")
    for entry in entries:
        if not entry["saves"]:
            entry["notes"].append("该次 run 后没有明确的保存指令")
    return dict(
        file=filename,
        sha256=digest,
        runs=entries,
        issues=issues,
        delay=delay,
        bin=sum(any(v["kind"] == "bin" for v in e["saves"]) for e in entries),
        txt=sum(any(v["kind"] == "txt" for v in e["saves"]) for e in entries),
        folder=info.get("folder", False),
        unresolved=sum(not e["row"] for e in entries),
    )
