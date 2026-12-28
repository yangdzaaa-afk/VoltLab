"""Round-trip application exports without starting CHI. Usage and evidence in the verification guide."""

import argparse
import csv
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

from tools.verify.formats.archive import trials
from voltlab.formats.dataio import bundle
from voltlab.formats.text_export import SEPARATORS, Options
from voltlab.workflow.conversion import Batch


def compare_files(source, dest):
    before = bundle(source)
    after = bundle(dest)
    total = 0
    for (n, a), (m, b) in zip(before, after, strict=True):
        if (n.technique, n.scan, a[0]) != (m.technique, m.scan, b[0]):
            raise ValueError(f"{source.name} · 方法、扫速或横轴不符")
        for x, y in zip(a[1:], b[1:], strict=True):
            if x is None and y is None:
                continue
            np.testing.assert_array_equal(x, y, err_msg=f"{source.name} · {n}")
            total += x.size
    return len(before), total


def verify(paths, folder, sep):
    job = Batch(paths)
    job.begin(folder, Options(separator=sep, results=sep in ("tab", "csv")))
    counts = Counter()
    while job.active:
        source = job.sources[job.index].path
        row = job.step()
        if not row["output"]:
            raise ValueError(f"{source.name} · {row['comment']}")
        channels, n = compare_files(source, job.folder / row["output"])
        counts.update(files=1, channels=channels, values=n)
    with (job.folder / "转换清单.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != counts["files"] or any(r["状态"] != "成功" for r in rows):
        raise ValueError("批次清单不完整")
    counts["methods"] = len({r["方法"] for r in rows})
    counts["rows"] = sum(int(r["导出数据行"]) for r in rows)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--samples", type=Path, help="Optional directory containing the original BIN samples"
    )
    parser.add_argument("--scratch", type=Path, default=Path("work"))
    args = parser.parse_args()
    args.scratch.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=args.scratch, prefix="table-roundtrip-") as tmp:
        root = Path(tmp)
        generated = []
        for i, (_, raw) in enumerate(trials()):
            file = root / f"generated-{i}.bin"
            file.write_bytes(raw)
            generated.append(file)
        groups = [("构造", generated)]
        if args.samples is not None:
            samples = sorted(
                p for p in args.samples.iterdir() if p.is_file() and p.suffix.lower() == ".bin"
            )
            if not samples:
                raise ValueError("没有原始样例")
            groups.append(("本机样本", samples))
        for title, files in groups:
            for sep in SEPARATORS:
                with tempfile.TemporaryDirectory(dir=root, prefix=sep) as out:
                    result = verify(files, Path(out), sep)
                    print(title, sep, dict(result), flush=True)


if __name__ == "__main__":
    main()
