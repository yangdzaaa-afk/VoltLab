"""Isolated single-graph worker using only its separately pinned template."""

import sys
from pathlib import Path

from voltlab.reporting.origin import multicolumn, multicolumn_runtime, transfer, worker


def main():
    folder = Path(sys.argv[1]).resolve(strict=True)
    data = multicolumn_runtime.template_bytes()
    workbook = transfer.read(folder)
    multicolumn.validate_book(workbook)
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
