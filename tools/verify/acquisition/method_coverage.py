"""Generate a source-backed checklist. This tool never opens a device.

The tracked version uses only synthetic designs. An optional console-only
view augments it with aggregate results from explicitly supplied local folders.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from tests.desktop.method_cases import example
from tools.check import FAMILIES, ROOT
from voltlab.data import impedance_bands
from voltlab.experiments import sample_route
from voltlab.experiments.methods import (
    CODES,
    FIELDS,
    GROUPS,
    LABELS,
    METHODS,
    PAGES,
    VOLTAGES,
    option_choices,
)
from voltlab.experiments.native_program import compile_requests
from voltlab.experiments.profiles import Profile

from . import method_controls as controls
from . import method_dialogs as dialogs
from .method_catalog import CATALOG
from .method_evidence import collect

TARGET = ROOT / "docs/verification/样品功能清单.md"
ENCODING = {"primary": "主请求", "calibration": "需标定", "unmapped": "未映射"}
FLOW = "tests/desktop/test_sample_workflow_matrix.py"
MODULE = "tools.verify.acquisition.method_coverage"


COMMANDS = "docs/verification/命令覆盖.md"


def assess(details=None):
    """Use the same forms, operating unit conversion and compiler as the sample entry."""
    controls.validate()
    registered = [m for names in FAMILIES for m in names.split()]
    if len(registered) != len(set(registered)) or not all(
        set(source) == set(METHODS)
        for source in (registered, CATALOG, PAGES, sample_route.METHODS_SUPPORTED)
    ):
        raise ValueError("方法、手册索引、采集路由、专项或参数清单不一致")
    result = {}
    for tech, (_label, keys) in METHODS.items():
        row = example(tech)
        if row["tech"] != tech or set(row["fields"]) != set(keys):
            raise ValueError(f"{tech} 代表设计未覆盖当前表单字段")
        _, program, audit = sample_route.resolve(row)
        preview = compile_requests(audit)
        method = CODES.get(tech, tech.upper())
        if (
            method != program["method"]
            or method != preview["method"]
            or preview["fieldCount"] != len(keys)
            or preview["dispatchable"] is not False
            or preview["encoding"] not in ENCODING
            or not preview["editable"]
        ):
            raise ValueError(f"{tech} 预览和普通样品路由不一致")
        if details is not None:
            details[tech] = detail(tech, audit)
        result[tech] = (method, preview["fieldCount"], preview["encoding"])
    return result


def switches(tech):
    """Try each discrete design option under matching, documented prerequisites.

    This is a design/encode probe only. Do not infer independent hardware
    enforcement from a successful parse. Never change a user's plan.
    """
    for key in METHODS[tech][1]:
        for value, label in option_choices(tech, key):
            if key == "bias" and (value == "range" or tech in ("acv", "shacv") and value == "below001"):
                # Simulation-only or not present on the method's menu.
                continue
            row = example(tech)
            fields = row["fields"]
            if tech in ("cv", "lsv") and key == "auto":
                fields["v"] = "5"
            if tech == "cp" and key == "aux":
                fields.update(lowT="0", highT="0")
            if tech == "ssf" and key == "aux" and value == "on":
                # Use the dual-channel sweep clock here. The faster single-channel
                # case remains in the method example and must reject this switch.
                fields["sequence"] = ".24:.32:100:.318:.15,.32:.25:200:.267:.09"
            if tech == "ecn" and key == "signal":
                fields["gain"] = "1"
            fields[key] = value
            try:
                _, _, audit = sample_route.resolve(row)
                result = compile_requests(audit)["encoding"]
            except ValueError as exc:
                result = str(exc)
            yield key, value, label, result


class _Observed(Profile):
    """Observe actual editor validation on a synthetic, raw, absolute plan."""

    def __init__(self, audit):
        self.bounds = {}
        self.source = audit["operationalPlan"]
        super().__init__(audit["operationalPlan"], audit["referenceOffsetV"], True)
        self.render()
        self.table = self.table_fields()

    def num(self, key, lo=1e-12, hi=1e10, integer=False):
        value = super().num(key, lo, hi, integer)
        self.bounds.setdefault(key, ("int" if integer else "float", lo, hi))
        return value

    @staticmethod
    def matches(func, lower, upper):
        for value, accept in ((lower, True), (upper, True), (lower - 1e-5, False), (upper + 1e-5, False)):
            try:
                func(value)
            except ValueError:
                if accept:
                    return False
            else:
                if not accept:
                    return False
        return True

    def table_fields(self):
        """Probe the first row using the actual table editor and a valid second row.

        Group rows sharing a validator. These nominal bounds are test inputs only.
        Probe both sides because another row rule can also reject the endpoint.
        """
        axes = {
            "step": ("steps", {"seconds": (1, 0, 10000)}),
            "istep": ("currents", {"current": (0, -400, 400), "seconds": (1, 0, 100000)}),
            "ssf": ("sequence", {"v": (2, 0.1, 50000), "seconds": (4, 0, 10000)}),
        }
        if self.tech not in axes:
            return {}
        key, tests = axes[self.tech]
        source = self.source["fields"]
        first, *rest = source[key].split(",")

        def probe(index, value):
            row = first.split(":")
            row[index] = str(value)
            series = ",".join([":".join(row), *rest])
            plan = dict(self.source, fields={**source, key: series})
            Profile(plan, self.shift, True).render()

        return {
            part: ("float", lo, hi)
            for part, (column, lo, hi) in tests.items()
            if self.matches(lambda value, col=column: probe(col, value), lo, hi)
        }


def _compare(tech, form, code, key):
    part = controls.operand(key, code)
    ref = controls.reference(tech, code)
    title = LABELS.get(tech, {}).get(key, FIELDS.get(key, (key,))[0])
    if part == "endSwitch":
        title = "启用指定末段终点"
    screen = form.bounds.get(key)
    if key not in form.opts:
        note = "未单列"
        title = controls.UNMAPPED[tech, key]
    elif len(ref) == 1:
        # A radio group can have several choices, not necessarily all supported.
        note = "选项另核"
        screen = None
    elif tech == "eis" and key in impedance_bands.WIDTHS:
        # Exercise every position, including a zero-density skip. A single
        # shared input (e.g. all zero) is a separate operation.
        group = [k for k, field in controls.DIALOGS[tech].controls.items() if field == key]
        column = group.index(code)

        def parse(value):
            values = ["1"] * len(group)
            values[column] = str(value)
            return impedance_bands.parse(key, ",".join(values))

        if form.matches(parse, *ref[1:]):
            try:
                fractional = parse(ref[1] + 0.5)[column] == ref[1] + 0.5
            except ValueError:
                fractional = False
            screen = ("float" if fractional else "int", *ref[1:])
        note = "初检相同" if screen == ref else "独立约束"
    elif part in VOLTAGES:
        if key in ("steps", "sequence"):
            title = "段电位 / V"
        note = "电位边界" if form.matches(form.voltage, *ref[1:]) else "需核电位"
        screen = ref if note == "电位边界" else None
    elif key in ("steps", "sequence", "currents"):
        screen = form.table.get(part.split(".")[0])
        title = (
            ("首段时长 / s" if part == "seconds.first" else "后续段时长 / s")
            if part.startswith("seconds")
            else FIELDS[part][0]
        )
        note = ("初检相同" if screen == ref else "初检差异") if screen is not None else "序列表待核"
    elif not screen:
        note = "独立约束"
    else:
        if (tech, part) == ("psa", "current"):
            # controlled_current applies a non-negative magnitude after current().
            screen = (screen[0], max(0, screen[1]), screen[2])
        note = "初检相同" if ref == screen else "初检差异"
    return dict(
        id=code,
        key=key,
        operand=part,
        label=title,
        native=ref,
        editor=screen,
        comparison=note,
        shared=(tech, key) in controls.SHARED,
    )


def detail(tech, audit):
    dialog = controls.DIALOGS[tech]
    if tech == "be" and not audit["operationalPlan"]["fields"].get("beRunTime"):
        # Exercise optional native control 1681 without changing the base example.
        case = example(tech)
        case["fields"]["beRunTime"] = "10"
        _, _, audit = sample_route.resolve(case)
    form = _Observed(audit)
    return [_compare(tech, form, code, key) for code, key in dialog.controls.items()]


def _format_bounds(bounds):
    kind, lo, hi = bounds
    return f"{lo:.12g} 至 {hi:.12g}" + ("（整数）" if kind == "int" else "")


def _differences(rows, details, link):
    counts = Counter(field["comparison"] for fields in details.values() for field in fields)
    numeric = sum(len(field["native"]) == 3 for fields in details.values() for field in fields)
    counttext = "、".join(f"{k} {v}" for k, v in sorted(counts.items()))
    result = [
        "<details>",
        "<summary>按相同单位比较原厂输入范围和当前表单</summary>",
        "",
        f"原厂窗口有 {numeric} 个数值绑定及 {sum(counts.values()) - numeric} 个选项绑定。{counttext}。"
        f"使用合成方案运行{link('原始参比和绝对电流转换', 'voltlab/experiments/operating_plan.py')}，"
        f"记录{link('编辑器校验', 'voltlab/experiments/profiles.py')}的第一道数值范围。电位及序列表另试两端及略超两端，"
        "IMP 分段表逐列核对边界与小数，序列表保留第二行检验首行零时长。下表列出数值初检有差异或暂不能直接比较的字段。整组条件、量程及执行上限见逐方法说明。",
        "",
        "|方法|参数及单位|原厂初检|当前初检|",
        "|---|---|---|---|",
    ]
    for tech, (method, _, _) in rows.items():
        groups = Counter(
            (f["label"], f["native"], f["editor"] or f["comparison"])
            for f in details[tech]
            if len(f["native"]) == 3 and f["native"] != f["editor"]
        )
        for (name, ref, current), n in groups.items():
            count = f" × {n}" if n > 1 else ""
            actual = current if isinstance(current, str) else _format_bounds(current)
            result.append(f"|{method}|{name}{count}|{_format_bounds(ref)}|{actual}|")
    return result + [
        "",
        "STEP、ISTEP 和 SSF 的零时长段可跳过，具体取决于相邻行及采样周期。BE 的预览时段与原窗运行时间语义不同。电流栏上限受硬件约束，表单上限不能代替器件额定值。"
        "可输入不保证能测量，允许范围较宽也可能来自独立的原厂回放依据。",
        "",
        "</details>",
        "",
    ]


def _commands(rows, link):
    page = (ROOT / COMMANDS).read_text(encoding="utf-8")
    entries = dialogs.commands(page)
    enabled = [(tech, dialogs.routing(tech)) for tech in rows]
    total = len({code for code, _, _ in entries})
    result = [
        "## 参数窗外的命令和状态条件",
        "",
        f"{link('完整命令索引', COMMANDS)}包含 {len(entries)} 条映射、{total} 个编号。"
        "21.02 静态菜单、工具栏和快捷键合计能找到其中 149 个编号，另 9 个须查动态菜单或内部处理。"
        "127 个编号还关联状态更新处理。右键、快捷键和附件命令不能只按主菜单盘点。",
        "",
        "|当前可用的操作|需继续核实或开发|",
        "|---|---|",
        f"|{link('普通样品采集', 'voltlab/experiments/sample_route.py')}、停止、人工等待和序列恢复、i–t 与 BE 正式段修改截止条件、"
        f"{link('CV 连续读数手动反扫', 'voltlab/experiments/cv_reverse.py')}（转向由主机推算）、"
        f"{link('i–t、CV、LSV 连续读数暂停、恢复和暂停中止', 'voltlab/experiments/continuous_pause.py')}（i–t 支持相对读数归零，暂停中止核对双重固件响应和完整退出）|暂停和反扫的端子响应、仪器电流和计时归零及其他方法的动态截止|",
        f"|{link('测量参数', 'voltlab/experiments/methods.py')}、开路记录、预电解和文件参数读入|在线 iR 测量与补偿、独立电解池开关、搅拌、吹扫、硬件滤波和外设状态|",
        f"|{link('自动寻峰', 'docs/verification/analysis/自动寻峰核查.md')}、{link('曲线处理', 'docs/verification/analysis/数据处理核查.md')}及拟合|特定方法的参数组合、机理求解数值一致性与{link('未覆盖方程', 'docs/verification/analysis/方程与帮助核查.md')}|",
        f"|{link('原始记录重开', FLOW)}、批量转换、绘图导出|原厂任意 BIN 写回及各方法交换互认，特殊图的原生编辑能力|",
        "",
        "<details>",
        "<summary>原厂运行菜单逐方法条件</summary>",
        "",
        "下表只反映原厂菜单状态更新中的方法分支。常规分支也要求运行状态匹配。另核状态表示方法分支未排除，机型和附件仍可能使其不可用。"
        "零点列指运行中的电流及计时归零。所有列均不能用于判断 VoltLab 已能发送对应命令。",
        "",
        "|方法|暂停及恢复|反扫|零点|iR|溶出设置|",
        "|---|---|---|---|---|---|",
    ]
    for tech, flags in enabled:
        if not all(flags.values()):
            raise ValueError(f"{tech} 的运行菜单条件尚未核查")
        result.append(
            f"|{rows[tech][0]}|"
            + "|".join(flags[k] for k in ("pause", "reverse", "zero", "ir", "strip"))
            + "|"
        )
    return result + ["", "</details>", ""]


def _bindings(rows, link):
    total = sum(len(d.controls) for d in controls.DIALOGS.values())
    lines = [
        "## 原厂参数窗对照",
        "",
        f"21.02 单工作电极分支的{link('参数窗核查', 'tools/verify/acquisition/method_dialogs.py')}覆盖 {len(rows)} 种方法、"
        f"{total} 个数据绑定。{link('字段索引', 'tools/verify/acquisition/method_controls.py')}按方法和控件编号区分同名窗口。"
        "数值上下限是原厂窗口的初步检查，不等于设备允许输出。联动、灰显、单选组中的各档和仅在运行时读取的设置另验。",
        "",
        "|方法|原厂窗编号|绑定数|当前差异|",
        "|---|---:|---:|---|",
    ]
    notes = {
        "step": ["12 组电位与时长。无 E1 独立断开开关，保留并拦截旧方案的断开值"],
        "cp": ["辅助输入的电流控制选项待核，外部电压另验"],
    }
    for tech, (method, _, _) in rows.items():
        form = controls.DIALOGS[tech]
        missing = [value + "未单列" for (owner, _), value in controls.UNMAPPED.items() if owner == tech]
        merged = [value for (owner, _), value in controls.SHARED.items() if owner == tech]
        detail = "。".join(missing + merged + notes.get(tech, []))
        if detail:
            lines.append(f"|{method}|{form.resource}|{len(form.controls)}|{detail}|")
    return lines + ["", "这里只列已识别的结构差异。其余方法的参数组合及实测缺口见上表。", ""]


def _fields(rows):
    lines = [
        "<details>",
        "<summary>查看实际表单字段与选项核查结果</summary>",
        "",
        "依次切换表单的离散选项。CV、LSV 自动档使用 5 mV/s，"
        "CP 辅助输入不叠加电位保持，ECN 电流单通道采用单位增益。排除仅模拟或该方法不显示的选项。STEP 的旧版断开值另做拒绝检查。"
        "通过表示存在可编译的组合。数值输入、完整取值范围、所有交叉组合及校准后的实物输出另验。",
        "",
        "|方法|表单字段|离散选项达到主请求或需标定 / 检查数|未通过的选项|",
        "|---|---|---|---|",
    ]
    for tech, (method, _, _) in rows.items():
        names = "、".join(
            LABELS.get(tech, {}).get(key, FIELDS[key][0]).split(" /")[0]
            for key in METHODS[tech][1]
            if not (tech == "step" and key == "electrode")
        )
        variants = [item for item in switches(tech) if not (tech == "step" and item[0] == "electrode")]
        failed = [
            f"{LABELS.get(tech, {}).get(k, FIELDS[k][0])} · {label}"
            for k, _, label, state in variants
            if state not in ("primary", "calibration")
        ]
        fraction = f"{len(variants) - len(failed)} / {len(variants)}" if variants else "无"
        lines.append(f"|{method}|{names}|{fraction}|{'、'.join(failed) or '—'}|")
    return lines + ["", "</details>", ""]


def _link(title, path, local):
    if not (ROOT / path).is_file():
        raise ValueError(f"清单缺少对应源码 {path}")
    ref = (ROOT / path).as_uri() if local else "../../" + path
    return f"[{title}]({ref})"


def _local_table(rows, records):
    total = sum(records.rows.values(), Counter())
    groups = (
        ("complete", "正常"),
        ("stopped", "主动停"),
        ("incomplete", "不完整"),
        ("missing", "缺报文"),
        ("mismatch", "终态冲突"),
        ("unpaired", "缺序列"),
        ("invalid", "复核失败"),
    )
    names = "、".join(f"{label} {total[key]} 份" for key, label in groups if total[key])
    tests = sum(bool(r["complete"]) for r in records.rows.values())
    stops = sum(bool(r["stopped"]) for r in records.rows.values())
    lines = [
        "## 本地验收记录复核",
        "",
        f"已选目录有 {sum(total.values())} 份去重记录。{names}。正常结束涉及 {tests} 种方法，主动停止涉及 {stops} 种。",
        f"忽略 {records.ignored} 份非本入口或无法识别的文件，另去除 {records.duplicate} 份相同副本。",
        "",
        "只读重开原始 VLT，复算通道与退出证据，按原序列核对身份和终态。数字为文件数，未找到记录不等于该方法失败。"
        "缺报文时可以看图，无法据此自动续跑。终态冲突指数据文件与序列保存的状态不同。",
        "",
        "输入目录的接线和来源须由复核人确认。文件自身不能证明负载、独立精度、端子断电、化学体系或当前设备状态。",
        "",
        "|方法|" + "|".join(label for _, label in groups) + "|",
        "|---|" + "---:|" * len(groups),
    ]
    for tech, (method, _, _) in rows.items():
        counts = records.rows.get(tech, Counter())
        lines.append(f"|{method}|" + "|".join(str(counts[key] or "—") for key, _ in groups) + "|")
    return lines + [""]


def _json(records):
    """Return one ledger with binding IDs, not 379 inferred verification results."""
    details = {}
    rows = assess(details)
    result = {}
    for tech, (name, _, encoding) in rows.items():
        scope = CATALOG[tech]
        result[name] = dict(
            dialog=controls.DIALOGS[tech].resource,
            controls=details[tech],
            options=list(switches(tech)),
            representativeEncoding=encoding,
            operatorConstraints=scope.boundary,
            runtimeControls=scope.controls,
            nativeConditions=dialogs.routing(tech),
            nativeReplayTool=scope.replay,
            workflowSimulation=FLOW,
            selectedRecordResults=None if records is None else records.rows.get(tech, {}),
            needed=scope.next_check,
        )
    return json.dumps(result, ensure_ascii=False, indent=2)


def report(records=None):
    local = records is not None

    def link(title, path):
        return _link(title, path, local)

    details = {}
    rows = assess(details)
    totals = Counter(x[2] for x in rows.values())
    lines = [
        "# CHI660E 普通样品功能清单",
        "",
        "## 当前能做到哪一步",
        "",
        f"- {len(rows)} 种代表方案经普通样品入口编译。{totals['primary']} 种可在离线预览时核对主请求，"
        f"{totals['calibration']} 种须结合标定确定报文，{totals['unmapped']} 种未映射。主请求不包含全部准备、反馈和退出命令。",
        f"- 桌面控制器在 `bd0c147` 以模拟 USB 逐方法核对了普通样品审核、采集、归档、全通道重读、重新绘图和 PNG 输出。"
        f"可运行{link('同一验收', FLOW)}复核当前版本。此项不代表真人点击、真实仪器或电解实验。",
        f"- {link('中文窗口', 'tools/verify/desktop/sample_window.py')}另查输入、等待、确认、终止和重开。"
        "未逐一核实的组合继续列为待验。记录可打开与可以安全续跑分别判断。",
        "- 真实电解体系尚未整体验收。高灵敏度、独立输出精度、停止后端子状态及长时连续运行均需单独证据。"
        "表内参数是重点差异和约束，完整原厂取值组合仍需核查。",
        "",
    ]
    if local:
        lines += _local_table(rows, records)
    else:
        lines += [
            "原始验收文件仅留本机。运行下方的本地复核命令，可在本清单加入逐方法正常结束、停止、异常及缺失证据的数量。"
            f"早期{link('固定台架记录', 'docs/verification/方法覆盖.md')}按当时接线和版本解读。",
            "",
        ]
    lines += [
        "## 剩余工作",
        "",
        "按实际操作分组。下表与方法、参数和命令索引交叉引用，不相加计算完成率。",
        "",
        "|类别|仍需处理的范围|",
        "|---|---|",
        "|未实现|高速缓存扫描的运行时保护和派发、多频及恒流阻抗的完整采集、在线 iR 与硬件归零、"
        "保持和外设控制。文件和分析菜单尚有缺口，见下方命令索引。|",
        "|已实现待验证|新版连续测量及人工等待、长记录与恢复、变档及短脉冲、宏延时、"
        "原厂交换文件和方程试算。按逐方法现场列核对，已有等价证据直接复用。|",
        "|已发现缺陷|高速 CV 收尾有时多出原码。PSA、SWV 有旧序列终态与文件不一致的记录，"
        "须保留差异，不能自动续跑。初检差异按下方输入范围表逐项区分。|",
        "|需要外部条件|高增益和输出精度需已知负载与独立测量，停止后端子状态需独立观测。"
        "阻抗需已知阻容网络，噪声及附件需对应接线，实际电解需明确体系与允许范围。|",
        "",
        "核销依据为原厂协议及计算对照、代表参数、适用负载、保护和保存重开。"
        "关键缺陷解决、科研流程通过并且仅剩外部验收时，可交付相应阶段。"
        "缺外部证据的项目保留待验。完整替代须覆盖全部适用项。",
        "",
        "## 逐方法核对",
        "",
        f"字段数来自{link('编辑器', 'voltlab/experiments/methods.py')}，嵌套表算一项，参比和面积另计。"
        f"实际标度先经{link('单位换算', 'voltlab/experiments/operating_plan.py')}，再由{link('主请求', 'voltlab/experiments/native_program.py')}"
        f"与{link('样品路由', 'voltlab/experiments/sample_route.py')}分别核对。方法链接指向协议实现，预览列链接到对应的对照工具。"
        "页码对应随附 600E 手册。现场项标出还需要的证据，不表示可以直接启动这些操作。",
        "",
    ]
    for group, members in GROUPS.items():
        lines += [
            "### " + group,
            "",
            "|方法 · 手册页|字段|预览|可设置及控制|参数约束或待开发项|待核实的现场条件|",
            "|---|---:|---|---|---|---|",
        ]
        for tech, title, _ in members:
            method, count, encoding = rows[tech]
            status = CATALOG[tech]
            entry = link(method, f"voltlab/acquisition/checks/{status.encoder}.py")
            check = link(ENCODING[encoding], f"tools/verify/acquisition/{status.replay}.py")
            lines.append(
                f"|{entry} {title} · {PAGES[tech]}|{count}|{check}|{status.controls}|{status.boundary}|{status.next_check}|"
            )
        lines.append("")
    lines += _bindings(rows, link)
    lines += _differences(rows, details, link)
    lines += _fields(rows)
    lines += _commands(rows, link)
    lines += [
        "## 如何复核",
        "",
        "- 本地有原厂 21.02、pefile 和 capstone 时，用 `python -m tools.verify.acquisition.method_dialogs <exe> --method eis --json` 只读提取原单位输入范围。省略方法和 JSON 参数可核对所有绑定。",
        f"- 用 `python -X utf8 -m {MODULE} --bindings` 按控件编号查看各项换算后的原窗范围、设计约束、方法对应的回放入口和待验条件。实测只按方法列示，不能分摊到每个控件。",
        f"- 用 `python -X utf8 -m {MODULE} --check --exe <exe>` 只读比对本地 21.02 的各项绑定、原始单位、命令处理入口及运行菜单分派。",
        f"- 用 `python -X utf8 -m {MODULE} --check` 比对清单、源码和代表方案。此命令不会发起采集。",
        f"- 用 `python -X utf8 -m pytest -q {FLOW}` 检查当前版本的全部代表方案。只查一个方法可指定用例，如 `{FLOW}::test_sample_to_reopened_figure[cv]`。",
        f"- 用 `python -X utf8 -m {MODULE} --records <验收目录>` 只读核对本机 VLT 与同目录原序列，可选多个目录。只向控制台输出，不会写入仓库。",
        f"- 修改方法范围时更新{link('逐项依据', 'tools/verify/acquisition/method_catalog.py')}和{link('合成方案', 'tests/desktop/method_cases.py')}，"
        f"运行 `python -X utf8 -m {MODULE} --write` 重新生成公开清单。真实文件和本机记录不能参与此命令。",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--records", type=Path, nargs="+")
    parser.add_argument("--exe", type=Path, help="对照原厂 21.02 的参数绑定和菜单分派")
    parser.add_argument("--bindings", action="store_true", help="按控件和方法输出 JSON 到控制台")
    args = parser.parse_args(argv)
    if args.bindings and (args.write or args.check):
        parser.error("--bindings 仅向控制台输出")
    if args.exe:
        dialogs.Reader(args.exe).check_commands((ROOT / COMMANDS).read_text(encoding="utf8"))
    records = collect(args.records) if args.records else None
    if args.bindings:
        print(_json(records))
        return
    body = report(records)
    if args.write:
        TARGET.write_text(body, encoding="utf-8", newline="\n")
    elif args.check:
        if TARGET.read_text(encoding="utf-8") != body:
            parser.error("普通样品清单已过期，请核对新增字段和功能后重新生成")
        print("普通样品清单与代表方案一致")
    else:
        print(body, end="")


if __name__ == "__main__":
    main()
