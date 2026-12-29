"""ESC drain provenance. A fragment can never create a synthetic extra point."""

from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.acquisition.test_ft_transport import capture, take
from tests.acquisition.test_ocpt_run import GOOD, RATE, Device, N
from voltlab.acquisition import trailer
from voltlab.data import TraceName
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.prefix import quality_notes, visible_name

pytest_plugins = ["tests.acquisition.test_ocpt_run"]


def info(n=63):
    tail = b"\x16\x7e" * (n // 2) + b"\x34" * (n % 2) + trailer.MARKER
    return dict(
        format=1, sent=2, tail_hex=tail.hex(), trailing_bytes=len(tail), marker_bytes=11, excess_bytes=n
    )


@pytest.mark.parametrize("n", [0, 1, 2, 3, 63, 64, 65, 128, 4096 - 11])
def test_complete_tail(n):
    stop = info(n)
    d = trailer.inspect(stop)
    assert len(d.tail) == n + 11 and d.missing == 0 and d.tail[n:] == trailer.MARKER
    assert bool(d.summary) == bool(n)


@pytest.mark.parametrize(
    "key,value",
    [
        ("tail_hex", "ff"),
        ("tail_hex", "gb" * 74),
        ("tail_hex", "ff" * 74),
        ("tail_hex", "00" * 64),
        ("sent", 1),
        ("trailing_bytes", -1),
        ("excess_bytes", True),
        ("format", 2),
        ("marker_bytes", 12),
        ("partial_bytes", 3),
        ("partial_hex", "abcd"),
    ],
)
def test_tail_discrepancies(key, value):
    with pytest.raises(ValueError):
        trailer.inspect({**info(), key: value})


def test_prefix_does_not_claim_a_complete_record():
    s = info()
    del s["format"]
    s["tail_hex"] = s["tail_hex"][:128]
    old = trailer.inspect(s)
    assert old.excess == 63 and len(old.tail) == 64 and old.missing == 10
    assert "旧记录" in old.summary
    with pytest.raises(ValueError):
        trailer.inspect(dict(s, format=1))


@pytest.mark.parametrize("n", [1, 2, 3])
def test_keep_a_short_read_separate(bench, n):
    go, trace, points = bench
    port = Device(RATE, N, GOOD * N)
    port.short = True

    def cancel():
        return len(points) >= 2 and port.in_waiting == (N - 2) * 4 - n

    go(port, cancel)
    stop = trailer.inspect(trace["stop"])
    assert len(points) == 2 and stop.interrupted == GOOD[:n]
    assert b"".join(points) + stop.interrupted + stop.tail == GOOD * N


@pytest.mark.parametrize("n", [0, 1, 63, 4096 - 11])
def test_full_tail_on_remote_channel(monkeypatch, n):
    p, rows, _ = capture(monkeypatch, 35)
    rows[-1]["stop"] = info(n)
    trace, data, *_ = take(p, rows, stop=35)
    assert len(data) == 35 and trace["stop"] == info(n)
    rows[-1]["stop"]["tail_hex"] = "00" * 64
    with pytest.raises(ValueError, match="收尾"):
        take(p, rows, stop=35)


def test_long_drain_is_preserved(bench):
    go, trace, points = bench
    port = Device(RATE, N, GOOD * 2 + bytes(range(256)) * 16)
    go(port, lambda: len(points) == 2)
    assert len(points) == 2
    stop = trailer.inspect(trace["stop"])
    assert stop.tail == bytes(range(256)) * 16 and stop.missing == 0


def test_partial_record_report_roundtrip():
    name = TraceName("空载")
    name.technique = "OCPT"
    name.scan = None
    name.metadata = {
        "格式": "VoltLab USB",
        "请求停止时已收点数": 35,
        "停止后收齐点数": 3,
        "有效点数": 38,
        "停止通信": dict(info(), partial_bytes=1, partial_hex="bb"),
    }
    x = np.arange(1, 39) / 10
    item = (name, ("V", x, np.sin(x), None))
    args = dict(mode="raw")
    result = prepare([item], args)
    assert any("收尾余量 63 字节" in v for v in result.checks)
    cut = visible_name(name, 30, bookmark=True)
    assert "停止通信" not in cut.metadata and not any("收尾余量" in v for v in quality_notes(cut))
    wb = load_workbook(BytesIO(book(result, [item], args)), data_only=True)
    rows = list(wb["停止核对"].values)
    assert rows[2][1:] == (35, 3, 38, 1, 63, 11, 0)
    assert bytes.fromhex("".join(v[1] for v in rows[3:])) == b"\xbb" + bytes.fromhex(info()["tail_hex"])
