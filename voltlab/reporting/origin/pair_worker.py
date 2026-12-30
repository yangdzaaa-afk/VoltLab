"""Isolated two-graph worker; same Orglab validation, separately pinned template."""

import sys
from pathlib import Path

from voltlab.reporting.origin import pair_runtime, transfer, worker


def main():
    folder = Path(sys.argv[1]).resolve(strict=True)
    data = pair_runtime.template_bytes()
    workbook = transfer.read(folder)
    if tuple(workbook) != pair_runtime.SCHEMA:
        raise ValueError("关联原图 OPJU 工作表架构无效。")
    path = folder / "empty.opju"
    with path.open("xb") as fp:
        fp.write(data)
    worker.produce(path, folder / "figure.opju", workbook)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error) or type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None
