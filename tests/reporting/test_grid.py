import io
from pathlib import Path
from openpyxl import load_workbook
import numpy as np
import pytest

from voltlab.desktop.app import Api
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare
from voltlab.formats.dataio import bundle, TraceName
from voltlab.reporting.datagrid import page, table_of, delimited
from voltlab.workflow.sessions import Session, load


def fixture(tmp_path, body, encoding="utf-8-sig"):
    path = tmp_path / "t.txt"
    path.write_bytes(body.encode(encoding))
    return bundle(path)


@pytest.mark.parametrize(
    "header,kind,expected",
    [
        ("Time/ms;Current/µA", "t", [0.002, 3e-6]),
        ("Time/s,Charge/mC", "C", [2, 0.003]),
        ("Time/sec,Voltage/V", "U", [2, 3]),
        ("E/mV,I/nA", "E", [0.002, 3e-9]),
        ("Time (s),Potential (mV)", "V", [2, 0.003]),
        ('"potential/V","I (mA)"', "E", [2, 0.003]),
    ],
)
def test_unit_scaling(header, kind, expected, tmp_path):
    sep = ";" if ";" in header else ","
    ((n, (k, x, y, f)),) = fixture(tmp_path, header + ("\n2" + sep + "3") * 2, "utf-16")
    assert k == kind and n.metadata["每通道点数"] == 2
    np.testing.assert_allclose([x[1], y[1]], expected)


def test_long_export_rounding_and_no_hidden_loss(tmp_path):
    raw = "\r\r\n".join(
        ["Amperometric i-t Curve", "Sample Interval (s) = 1", "Time/sec, Current/A, Charge/C"]
        + [f"{i:.2e}, -0.002, {-i * 0.002:.4f}" for i in range(1, 2157)]
    )
    data = fixture(tmp_path, raw, "gb18030")
    assert [d[0] for _, d in data] == ["t", "C"]
    n, (_, x, y, f) = data[0]
    assert n.technique == "i-t" and "重建" in n.metadata["时间轴"]
    np.testing.assert_equal(x, np.arange(1, 2157))
    assert n.source["原表时间 / s"][-1] == 2160
    assert n.source["原表电量 / C"][-1] == pytest.approx(-4.312)
    items = data[:1]
    s = Session(items, {}, 1, tmp_path)
    s.save_analysis()
    restored, _, _ = load(s.path)
    assert restored[0][0].metadata == n.metadata
    for key, values in n.source.items():
        np.testing.assert_equal(restored[0][0].source[key], values)
    out = prepare(restored, {})
    assert "原表电量 -4.312 C" in out[2][0]
    wb = load_workbook(io.BytesIO(book(out, restored, {})), read_only=True)
    assert list(wb["原始1"].values)[-1] == (2156, -0.002, 2160, -4.312)
    wb.close()
    raw = raw.replace("1.00e+00,", "2.00e+00,", 1)
    bad = fixture(tmp_path, raw)
    assert "未重建" in bad[0][0].metadata["时间轴"]
    assert bad[0][1][1][-1] == 2160


def test_multi_channel_and_charge(tmp_path):
    items = fixture(
        tmp_path,
        "Cyclic Voltammetry\nScan Rate (V/s) = 0.02\n"
        + "Channel 1:\nPotential/V, Current/A, Charge/C\n0.10,2,3\n0.11,4,7\n"
        + "Channel 2:\nPotential/V, Current/A\n0.1,6\n0.11,7",
    )
    assert all(n.technique == "CV" and n.scan == 20 for n, _ in items)
    assert len(items) == 2
    assert items[0][0].source["Charge/C"][-1] == 7
    assert items[1][1][2][-1] == 7
    assert not items[1][0].source


def test_noise_and_malformed(tmp_path):
    data = fixture(tmp_path, "Time/sec, Current/A, Voltage/V\n1,2,3\n2,3,4")
    assert [d[0] for _, d in data] == ["t", "U"] and data[0][0].technique == "ECN"
    for body in ["t/s,I/A,b\n1,2\n2,3", "E/V,I/A\n1,2,3\n1,2,3", "t/s,I/A\n1,2\n2,inf"]:
        with pytest.raises(ValueError):
            fixture(tmp_path, body)


@pytest.mark.parametrize("kind", ["E", "t", "U", "V", "C", "Z", "ZE", "ZT", "Q"])
def test_delimited_si_round_trip(tmp_path, kind):
    n = TraceName("cal")
    items = [
        (
            n,
            (
                kind,
                np.array([0.02, 0.01]),
                np.array([3.4, -5.6]),
                np.array([100.0, 10.0]) if kind == "Z" else None,
            ),
        )
    ]
    for sep in [",", "\t"]:
        out = delimited(table_of(items)[0], sep)
        data = fixture(tmp_path, out.decode("utf-8-sig"))
        assert data[0][1][0] == kind
        for a, b in zip(data[0][1][1:], items[0][1][1:]):
            np.testing.assert_equal(a, b)


def test_table_safety_and_pages():
    n = TraceName("=table")
    n.source = {"=formula": np.arange(801)}
    items = [(n, ("t", np.arange(801), np.arange(801) * 0.001, None))]
    tables = table_of(items)
    assert b"'=formula" in delimited(tables[0])
    assert page(tables, 0, 800)["rows"] == [[800, 0.8, 800]]
    with pytest.raises(ValueError):
        page(tables, 0, 0, 10000)
    api = Api()
    api._add(items)
    p = {"ids": [0], "o": {"limit": 50, "mode": "raw"}}
    assert api._dispatch("dataTable", p)["total"] == 400
    assert len(api._dispatch("dataTable", p | dict(derived=True))["headers"]) == 2
