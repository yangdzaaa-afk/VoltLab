"""Generate a source-backed checklist. This tool never opens a device.

The tracked version uses only synthetic designs. An optional console-only
view augments it with aggregate results from explicitly supplied local folders.
"""

import argparse
from collections import Counter
from pathlib import Path

from tests.desktop.method_cases import example
from tools.check import FAMILIES, ROOT
from voltlab.experiments import sample_route
from voltlab.experiments.methods import CODES, FIELDS, GROUPS, LABELS, METHODS, OPTIONS, PAGES
from voltlab.experiments.native_program import compile_requests

from . import method_controls as controls
from .method_catalog import CATALOG
from .method_evidence import collect

TARGET = ROOT / "docs/verification/样品功能清单.md"
ENCODING = {"primary": "主请求", "calibration": "需标定", "unmapped": "未映射"}
FLOW = "tests/desktop/test_sample_workflow_matrix.py"
MODULE = "tools.verify.acquisition.method_coverage"


def assess():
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
        result[tech] = (method, preview["fieldCount"], preview["encoding"])
    return result


def switches(tech):
    """Try each discrete design option under matching, documented prerequisites.

    This is a design/encode probe only. Do not infer independent hardware
    enforcement from a successful parse. Never change a user's plan.
    """
    for key in METHODS[tech][1]:
        for value, label in OPTIONS.get(key, ()):
            if key == "bias" and (value == "range" or tech in ("acv", "shacv") and value == "below001"):
                # Simulation-only or not present on the method's menu.
                continue
            row = example(tech)
            fields = row["fields"]
            if tech in ("cv", "lsv") and key == "auto":
                fields["v"] = "5"
            if tech == "cp" and key == "aux":
                fields.update(lowT="0", highT="0")
            if tech == "ecn" and key == "signal":
                fields["gain"] = "1"
            fields[key] = value
            try:
                _, _, audit = sample_route.resolve(row)
                result = compile_requests(audit)["encoding"]
            except ValueError as exc:
                result = str(exc)
            yield key, value, label, result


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


def report(records=None):
    local = records is not None

    def link(title, path):
        return _link(title, path, local)

    rows = assess()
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
    lines += _fields(rows)
    lines += [
        "## 如何复核",
        "",
        "- 本地有原厂 21.02、pefile 和 capstone 时，用 `python -m tools.verify.acquisition.method_dialogs <exe> --method eis --json` 只读提取原单位输入范围。省略方法和 JSON 参数可核对所有绑定。",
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
    args = parser.parse_args(argv)
    body = report(collect(args.records) if args.records else None)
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
