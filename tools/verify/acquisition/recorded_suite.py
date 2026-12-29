"""Offline cross-check of USB VLT files against 21.02, with optional local index.

No files are copied. Reports contain relative links to the supplied records.
This tool never contacts an instrument or reclassifies an interrupted run.
"""

import argparse
import hashlib
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime
from io import StringIO
from pathlib import Path
from urllib.parse import quote

import numpy as np

from voltlab.acquisition import dummy
from voltlab.experiments.methods import CODES, METHODS
from voltlab.workflow import sessions

from . import recorded_impedance as eis
from . import recorded_resistor
from .recorded_inputs import InputChecks

NAMES = {CODES.get(k, k.upper()): value[0] for k, value in METHODS.items()}
FINISH = {"已收齐": "complete", "手动停止": "stopped", "异常中断": "stopped"}


@dataclass(frozen=True)
class Entry:
    path: Path
    when: datetime
    method: str
    status: str
    n: int
    target: int
    channels: int
    marks: int
    exit_sent: bool
    closed: bool

    @property
    def finished(self):
        return self.status == "已收齐" and self.n == self.target and self.exit_sent and self.closed

    @property
    def end_status(self):
        if not self.closed:
            return "端口关闭未确认"
        return "已退出并关闭" if self.exit_sent else "退出未确认，已关串口"

    def link(self, root, text):
        return f"[{text}]({quote(self.path.relative_to(root).as_posix())})"


def reviewed_marks(path, items):
    marks = 0
    for m in sessions.timeline(path):
        if not m["note"]:
            continue
        short = sessions.load(path, m["seq"], cut=True, single_input=True)[0]
        for (_, prefix), (_, full) in zip(short, items, strict=True):
            assert prefix[0] == full[0]
            for values, source in zip(prefix[1:], full[1:], strict=True):
                if source is None:
                    assert values is None
                else:
                    assert np.array_equal(values, source[: m["points"]])
        marks += 1
    return marks


def check(path, hosts):
    with path.open("rb") as fp:
        digest = hashlib.file_digest(fp, "sha256").digest()
    summary = sessions.describe(path)
    assert summary["source"] == "instrument"
    items, _, state = sessions.load(path, single_input=True)
    md = items[0][0].metadata
    assert md["格式"] == "VoltLab USB" and md["固件"] == "22.02"
    n = len(items[0][1][1])
    method, finish, target = md["方法"], md["接收状态"], md["计划点数"]
    assert method in NAMES and 0 < n <= target and FINISH[finish] == state
    assert state != "complete" or n == target
    assert n == summary["points"] == md["有效点数"]
    assert len(items) == summary["count"] and summary["finish"] == finish
    for name, (_, x, y, f) in items:
        assert name.technique == method and name.metadata["方法"] == method
        assert len(x) == len(y) == n and (f is None or len(f) == n)
        for key in ("格式", "固件", "接收状态", "计划点数", "有效点数", "退出序列", "端口关闭"):
            assert name.metadata[key] == md[key]
    if method in ("IMP", "IMPE", "IMPT"):
        count = eis.compare_windows(
            hosts.host(eis.SpectralHost), hosts.host(eis.SweepHost), items, md, state
        )
    elif method in (*recorded_resistor.HOSTS, *dummy.amperometric.MEASURED, "FTACV"):
        count = recorded_resistor.check(hosts.exe, path)
    else:
        count = hosts.check(items)
    assert count == n
    marks = reviewed_marks(path, items)
    assert marks == summary["marks"]
    with path.open("rb") as fp:
        assert digest == hashlib.file_digest(fp, "sha256").digest()
    return Entry(
        path,
        datetime.fromisoformat(md["开始时间"]),
        method,
        finish,
        n,
        target,
        len(items),
        marks,
        md["退出序列"] == "已发送",
        md["端口关闭"] is True,
    )


def review(exe, paths):
    hosts = InputChecks(exe)
    out = []
    for path in paths:
        try:
            with redirect_stdout(StringIO()):
                result = check(path, hosts)
        except Exception as exc:
            raise ValueError(f"{path.name} 的原始数据或接收状态未能通过复核") from exc
        print(
            f"{result.method} {result.n}/{result.target} · {result.status} · {result.end_status}",
            flush=True,
        )
        out.append(result)
    if not out:
        raise ValueError("未选择 USB 采集记录")
    return out


def report(root, entries):
    rows = sorted(entries, key=lambda r: r.when, reverse=True)
    counts = Counter(r.status for r in rows)
    available = {r.method for r in rows if r.finished}
    points = sum(r.n for r in rows)
    marks = sum(r.marks for r in rows)
    pending = [key for key in NAMES if key not in available]
    lines = [
        "# CHI660E 实测记录核对",
        "",
        f"共 {len(NAMES)} 种方法，{len(available)} 种有收齐且退出手续完整的记录。{len(rows)} 份 VLT 共 {points:,} 个采样点、{marks} 处标记。多通道按同一采样时刻计一次。",
        "",
        f"按原文件状态统计，收齐 {counts['已收齐']} 份，手动停止 {counts['手动停止']} 份，异常中断 {counts['异常中断']} 份。{sum(not r.exit_sent for r in rows)} 份退出未确认，{sum(not r.closed for r in rows)} 份串口关闭未确认。",
        "",
        "用 VoltLab 打开表中的 VLT，点“回放”查看曲线。首次使用也可按 Ctrl+Shift+O 选取文件。下表按方法列出最近一次完整记录，文末列出全部文件。",
        "",
        "数据来自 CHI660E 固件 22.02 的断夹输入或内置电阻检查。实收数据已与 21.02 主机计算片段离线核对。采集状态按原记录保留，不能由此判断真实电解池的精度或外接端子的断电状态。",
        "",
    ]
    if pending:
        lines.extend(["本批尚无完整记录的方法为 " + "、".join(pending) + "。", ""])
    lines.extend(
        [
            "## 按方法打开",
            "",
            "| 方法 | 条件 | 收齐 | 手动停止 | 异常中断 | 最近完整记录 |",
            "|---|---|---:|---:|---:|---|",
        ]
    )
    for method, title in NAMES.items():
        batch = [r for r in rows if r.method == method]
        if not batch:
            continue
        ok = next((r for r in batch if r.finished), None)
        status = Counter(r.status for r in batch)
        load = {"OCPT": "断夹开路", "ECN": "断夹电流"}.get(method, "内置电阻")
        link = ok.link(root, f"打开 {ok.n:,} 点") if ok else "待补"
        lines.append(
            f"| {method}　{title} | {load} | {status['已收齐']} | {status['手动停止']} | {status['异常中断']} | {link} |"
        )
    for name, group in (
        (
            "需要核对的记录",
            [r for r in rows if r.status == "异常中断" or not r.exit_sent or not r.closed],
        ),
        ("收齐与手动停止", [r for r in rows if r.status != "异常中断" and r.exit_sent and r.closed]),
    ):
        if not group:
            continue
        lines.extend(
            [
                "",
                f"## {name}",
                "",
                "| 打开记录 | 方法 | 实收 / 计划 | 通道 | 标记 | 状态 | 退出与串口 |",
                "|---|---|---:|---:|---:|---|---|",
            ]
        )
        for r in group:
            label = r.link(root, r.when.strftime("%Y-%m-%d %H:%M:%S"))
            lines.append(
                f"| {label} | {r.method} | {r.n:,} / {r.target:,} | {r.channels} | {r.marks} | {r.status} | {r.end_status} |"
            )
    return "\n".join(lines) + "\n"


def main():
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("records", nargs="+", type=Path, help="USB VLT 文件或存放这些文件的目录，不递归")
    parser.add_argument("--index", type=Path, help="写入新建的 Markdown 索引，放在记录共同的上层目录内")
    opts = parser.parse_args()
    paths = list(
        dict.fromkeys(
            path.resolve()
            for source in opts.records
            for path in (sorted(source.glob("*.vlt")) if source.is_dir() else [source])
        )
    )
    if opts.index:
        dest = opts.index.resolve()
        if (
            opts.index.suffix.lower() != ".md"
            or opts.index.exists()
            or opts.index.is_symlink()
            or not all(path.is_relative_to(dest.parent) for path in paths)
        ):
            parser.error("请在记录所在位置或其上层指定一个未使用的 .md 文件名")
    rows = review(opts.exe, paths)
    print(
        f"实收点复核共 {len(rows)} 份，{sum(r.n for r in rows):,} 点，{sum(r.marks for r in rows)} 处标记。"
    )
    if opts.index:
        contents = report(dest.parent, rows)
        with dest.open("x", encoding="utf-8", newline="\n") as fp:
            fp.write(contents)


if __name__ == "__main__":
    main()
