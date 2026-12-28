"""BIN conversion with bounded memory, file-by-file progress and a local audit table."""

import csv
from dataclasses import dataclass
from datetime import datetime
from itertools import count, islice
from pathlib import Path

from voltlab.analysis.convention import positive
from voltlab.analysis.measure import automatic
from voltlab.formats.snapshot import Stamp, read_bin, stamp
from voltlab.formats.text_export import Options, lines, tables
from voltlab.reporting.datagrid import literal

HEADINGS = (
    "源文件",
    "方法",
    "输出文件",
    "状态",
    "通道或段数",
    "原始数据行",
    "导出数据行",
    "有效数字",
    "取点间隔",
    "分隔符",
    "说明",
    "源文件 SHA-256",
)


@dataclass(frozen=True)
class Source:
    path: Path
    version: Stamp | None
    issue: str = ""

    @classmethod
    def select(cls, path):
        path = Path(path)
        try:
            return cls(path, stamp(path))
        except OSError as e:
            return cls(path, None, str(e))

    def load(self):
        if self.issue:
            raise OSError(self.issue)
        return read_bin(self.path, self.version)


def result_notes(items, opts):
    yield "VoltLab 重新分析 · 全部原始点 · 文件原始标度 · 未作 iR 校正"
    for name, data in items:
        title = name.metadata.get("通道") or name.technique
        kind, _, y, _ = data
        if kind not in ("E", "t"):
            unit = {
                "Z": "-Im / Ω",
                "ZE": "Z / Ω",
                "ZT": "Z / Ω",
                "V": "E / V",
                "U": "U / V",
                "C": "Q / C",
            }
            label = unit.get(kind, kind)
            if kind in ("ZE", "ZT"):
                label = "Ω"
            yield f"{title} · {label} · 最小 {y.min():.10g} · 最大 {y.max():.10g}"
            continue
        params = dict(mode="autopeak", shift="0", currentSign=opts.currentSign)
        if kind == "E":
            sign, how = positive(name, params)
            plus = "还原为正" if sign == "cathodic" else "氧化为正"
            rule = how if how.startswith("未标明") else f"{plus}（{how}）"
            yield f"{title} · 按方法寻峰 · 搜索宽度 0.5 V · {rule}"
        else:
            yield f"{title} · 计时峰向上 · 峰宽 0.1–10 s · 阈值 0 A"
        try:
            _, _, notes = automatic([(name, data)], params)
        except ValueError as e:
            yield f"{title} · 无法寻峰 · {e}"
            continue
        for note in notes:
            yield note.removeprefix(f"01  {name}  · ").strip()


def warnings_for(info, blocks, opts):
    if info.get("核验范围"):
        yield info["核验范围"]
    if info.get("未参与计算的尾部 / 字节"):
        yield f"仅转换已解析的通道，尾部 {info['未参与计算的尾部 / 字节']} 字节未使用"
    if opts.data:
        for block in blocks:
            if block.warning:
                yield block.warning
        if min(block.count(opts.interval) for block in blocks) < 2:
            yield "取点后有数据段不足两点，无法作为完整曲线重新导入"


class Document:
    def __init__(self, source, opts):
        self.items = source.load()
        self.name = self.items[0][0]
        self.blocks = tables(self.items)
        self.opts = opts
        self.rows = sum(b.count(1) for b in self.blocks)
        self.out_rows = sum(b.count(opts.interval) for b in self.blocks) if opts.data else 0
        self.warnings = "。".join(warnings_for(self.name.metadata, self.blocks, opts))

    def text(self):
        return lines(self.name, self.blocks, self.opts, result_notes(self.items, self.opts))

    def preview(self):
        sample = list(islice(self.text(), 32))
        if self.opts.data:
            first = self.blocks[0]
            numeric = lines(
                self.name,
                [first],
                Options(
                    separator=self.opts.separator,
                    digits=self.opts.digits,
                    interval=self.opts.interval,
                    memo=False,
                    parameters=False,
                ),
            )
            excerpt = list(islice(numeric, 5))
            if sample[: len(excerpt)] != excerpt:
                header = sample[: sample.index(excerpt[0])] if excerpt[0] in sample else sample
                sample = header[:4] + (["…"] if len(header) > 4 else []) + excerpt
        return dict(
            method=self.name.technique,
            channels=len(self.items),
            rows=self.rows,
            output=self.out_rows,
            warning=self.warnings,
            text="\n".join(sample[:14]),
        )


def new_folder(parent):
    base = "VoltLab 转换 " + datetime.now().strftime("%Y%m%d-%H%M%S")
    for i in count(1):
        target = parent / (base if i == 1 else f"{base} ({i})")
        try:
            target.mkdir()
        except FileExistsError:
            continue
        return target


def write_document(folder, stem, doc):
    for n in count(1):
        name = (stem if n == 1 else f"{stem} ({n})") + doc.opts.suffix
        dest = folder / name
        try:
            stream = dest.open("x", encoding="utf-8-sig", newline="\r\n")
        except FileExistsError:
            continue
        token = None
        try:
            with stream:
                token = stamp(dest)
                for line in doc.text():
                    stream.write(line + "\n")
        except BaseException:
            if token is not None and dest.is_file() and not dest.is_symlink():
                current = stamp(dest)
                if (current.device, current.file_id) == (token.device, token.file_id):
                    dest.unlink()
            raise
        return name


class Batch:
    """Keep native paths inside the desktop process. Convert one input per call."""

    def __init__(self, paths):
        self.sources = [Source.select(p) for p in dict.fromkeys(paths)]
        if not self.sources:
            raise ValueError("请先选择 BIN 文件")
        self.folder = None
        self.opts = None
        self.index = self.ok = self.failed = 0

    @property
    def active(self):
        return self.folder is not None and self.index < len(self.sources)

    def preview(self, index, opts):
        if type(index) is not int or not 0 <= index < len(self.sources):
            raise ValueError("请选择一个待转换文件")
        return Document(self.sources[index], opts).preview()

    def begin(self, parent, opts):
        if self.folder is not None:
            raise ValueError("本批次已经开始")
        dest = new_folder(parent)
        manifest = dest / "转换清单.csv"
        try:
            with manifest.open("x", encoding="utf-8-sig", newline="") as stream:
                csv.writer(stream).writerow(HEADINGS)
        except OSError:
            if not any(dest.iterdir()):
                dest.rmdir()
            raise
        self.folder = dest
        self.opts = opts
        return str(dest)

    def step(self, cancel=False):
        if not self.active:
            raise ValueError("没有正在转换的文件")
        opts = self.opts
        source = self.sources[self.index]
        doc = None
        output = ""
        state = "未转换" if cancel else "成功"
        comment = "用户停止" if cancel else ""
        if not cancel:
            try:
                doc = Document(source, opts)
                output = write_document(self.folder, source.path.stem, doc)
                self.ok += 1
                comment = doc.warnings
            except (OSError, ValueError, OverflowError) as e:
                state = "失败"
                comment = str(e) or type(e).__name__
                self.failed += 1
        self.index += 1
        entry = (
            source.path.name,
            doc.name.technique if doc else "",
            output,
            state,
            len(doc.items) if doc else "",
            doc.rows if doc else "",
            doc.out_rows if output else 0,
            opts.digits or "完整",
            opts.interval,
            opts.separator,
            comment,
            doc.name.metadata.get("SHA-256", "") if doc else "",
        )
        try:
            with (self.folder / "转换清单.csv").open("a", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerow([literal(v) for v in entry])
        except OSError as e:
            raise OSError(f"清单写入失败。已完成的文件位于 {self.folder} · {e}") from e
        return dict(
            source=source.path.name,
            output=output,
            state=state,
            comment=comment,
            index=self.index,
            total=len(self.sources),
            ok=self.ok,
            failed=self.failed,
        )

    def finish(self):
        while self.active:
            self.step(cancel=True)
        return dict(
            folder=str(self.folder or ""),
            total=len(self.sources),
            ok=self.ok,
            failed=self.failed,
            skipped=len(self.sources) - self.ok - self.failed,
        )
