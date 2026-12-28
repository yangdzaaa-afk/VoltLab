"""Exercise the real offline recorder and restore every channel from disk."""

import argparse
import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from voltlab.acquisition.examples import demonstration
from voltlab.acquisition.framing import CAP, descriptor, frame, pack
from voltlab.acquisition.rx_capture import read
from voltlab.acquisition.source import Source
from voltlab.data import TraceName
from voltlab.formats.chi_archive import NUMBER
from voltlab.workflow import sessions
from voltlab.workflow.streaming import Stream


def variants(raw):
    reader = io.BytesIO(raw)
    spec, _, _ = descriptor(reader)
    head = raw[: reader.tell()]
    data = b"".join(iter(lambda: frame(reader, CAP), None))
    assert len(data) == spec.size * spec.length
    last = pack(data[-spec.size :])
    prefix = head + pack(data[: -spec.size])
    yield "完整", raw, spec.length, ""
    yield "末点少一字节", prefix + pack(data[-spec.size : -1]), spec.length - 1, ""
    yield "末块截断", prefix + last[:-1], spec.length - 1, "截断"
    yield "末块校验失败", prefix + last[:-1] + bytes([last[-1] ^ 1]), spec.length - 1, "校验"


def verify(method, folder):
    raw, title = demonstration("method/" + method)
    expected = read(io.BytesIO(raw), title, TraceName)
    for label, payload, count, reason in variants(raw):
        source = Source(data=payload, title=title)
        assert source.method == method and source.origin == "synthetic"
        stream = Stream(source, {}, folder=folder, channel=len(expected) - 1)
        stream.start()
        try:
            stream.thread.join(timeout=15)
            assert not stream.thread.is_alive()
            preview, info = stream.snapshot()
        finally:
            stream.close()
        saved, settings, status = sessions.load(stream.path)
        assert status == info["state"] == ("complete" if count == source.planned else "stopped")
        assert info["points"] == count and settings["capture"]["method"] == method
        assert len(expected) == len(saved) and len(preview) == 1
        np.testing.assert_array_equal(preview[0][1][2], saved[-1][1][2])
        for (name, data), (_, reference) in zip(saved, expected, strict=True):
            assert name.metadata["设备结束"] == "没有设备确认"
            if status == "stopped":
                assert name.metadata["恢复提示"] and reason in name.metadata["恢复提示"]
            assert data[0] == reference[0]
            for column, target in zip(data[1:], reference[1:], strict=True):
                if target is None:
                    assert column is None
                else:
                    np.testing.assert_array_equal(column, target[:count])
        yield method, label, source.sample_bytes, source.planned, count, len(saved), status


def main():
    if not __debug__:
        raise SystemExit("检查依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description="31 种合成记录的保存与恢复，不连接仪器")
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="vlrx-") as tmp:
        rows = [r for key in NUMBER for r in verify(key, Path(tmp))]
    with args.report.open("x", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(["方法", "输入条件", "字节/点", "计划点数", "重开点数", "曲线数", "记录状态"])
        writer.writerows(rows)
    print(
        f"{len(NUMBER)} 种方法，{len(rows)} 次保存和重开，{sum(row[-2] for row in rows)} 条曲线与预期前缀逐列一致。"
    )


if __name__ == "__main__":
    main()
