"""Synthetic numeric rows use documented BioLogic EC-Lab column names."""

import numpy as np
import pytest

from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.formats.dataio import bundle
from voltlab.formats.ec_lab_text import read


def file(tmp_path, text, encoding="utf-8", suffix=".txt"):
    path = tmp_path / ("ec-lab" + suffix)
    path.write_bytes(text.encode(encoding))
    return path


def test_control_status_columns_before_signals_and_three_direct_views(tmp_path, monkeypatch):
    # Documented EC-Lab process variables (AN13), synthetic numeric rows.
    body = (
        "EC-Lab ASCII FILE\nNb header lines : 3\n"
        "mode\tox/red\terror\ttime/s\tcontrol/V\tEwe/V\t<I>/mA\tcycle number\t\n"
        "0\t1\t0\t0\t0.2\t0.2\t-2.5\t1\t\n"
        "0\t1\t0\t1\t0.3\t0.1\t0.5\t1\t\n"
        "0\t0\t0\t1\t0.1\t0.2\t3\t2\t\n"
    )
    path = file(tmp_path, body)
    before = path.read_bytes()
    api = Api()
    monkeypatch.setattr(dialogs, "open_files", lambda *_, **__: [path])
    rows, errors = api._dispatch("open", {})
    assert not errors and len(rows) == 3
    data = api._items
    assert [d[0] for _, d in data] == ["E", "t", "V"]
    expected = [
        ([0.2, 0.1, 0.2], [-0.0025, 0.0005, 0.003]),
        ([0, 1, 1], [-0.0025, 0.0005, 0.003]),
        ([0, 1, 1], [0.2, 0.1, 0.2]),
    ]
    for (name, (_, x, y, f)), (u, v) in zip(data, expected, strict=True):
        np.testing.assert_array_equal(x, u)
        np.testing.assert_array_equal(y, v)
        assert f is None and name.technique is None and name.scan is None
        assert name.metadata["每通道点数"] == 3 and "测量条件" not in name.metadata
        assert len(name.source) == 6
        np.testing.assert_array_equal(name.source["cycle number"], [1, 1, 2])
        np.testing.assert_array_equal(name.source["control/V"], [0.2, 0.3, 0.1])
    # Derived raw CSV still roundtrips the original E-I data and all auxiliary
    # columns; analysis parameters supplied to the exporter aren't measurement metadata.
    output = tmp_path / "raw.csv"
    monkeypatch.setattr(dialogs, "save_as", lambda _name, content: output.write_bytes(content))
    api._dispatch("csv", dict(ids=[0], o=dict(area=99, ref=dict(kind="total", offset=3))))
    ((name, (k, x, y, _)),) = bundle(output)
    assert k == "E" and "测量条件" not in name.metadata
    assert "装置未验证" in name.metadata["来源"]
    np.testing.assert_array_equal(x, data[0][1][1])
    np.testing.assert_array_equal(y, data[0][1][2])
    assert name.source.keys() == data[0][0].source.keys()
    for key, col in name.source.items():
        np.testing.assert_array_equal(col, data[0][0].source[key])
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "head,separator,first,second,encoding",
    [
        ("<I>/mA,Ewe/V", ",", ["-2.5", "0.2"], ["1.75", "0.1"], "utf-8-sig"),
        ("<I>/µA;Ewe/mV", ";", ["-2500,0", "200,0"], ["1750,0", "100,0"], "cp1252"),
        ("Iwe(A)\tEwe(V)", "\t", ["-0.0025", "0.2"], ["0.00175", "0.1"], "utf-16"),
        ("<I>/uA;Ewe/V", ";", ["-2500", "0,2"], ["1750", "0,1"], "utf-8"),
        ("<I>/µA,Ewe/V", ",", ["-2500", "0.2"], ["1750", "0.1"], "utf-8"),
    ],
)
def test_explicit_voltage_current_units_and_separators(
    tmp_path, head, separator, first, second, encoding
):
    path = file(
        tmp_path,
        head + "\n" + separator.join(first) + "\n" + separator.join(second) + "\n",
        encoding,
        ".csv",
    )
    ((name, (kind, x, y, f)),) = bundle(path)
    assert kind == "E" and f is None
    np.testing.assert_allclose(x, [0.2, 0.1])
    np.testing.assert_allclose(y, [-0.0025, 0.00175], rtol=1e-13, atol=0)
    assert name.metadata["格式"] == "EC-Lab 表头 TXT / CSV"
    assert "测量条件" not in name.metadata


def test_explicit_time_only_and_multiple_current_columns(tmp_path):
    path = file(tmp_path, "time/ms,<I>/mA,I/mA\n2000,-2,1\n1000,3,4\n")
    data = bundle(path)
    assert [d[0] for _, d in data] == ["t", "t"]
    for _, (_, x, _, _) in data:
        assert x.tolist() == [2, 1]  # retain acquisition order even for restarted time
    np.testing.assert_allclose(data[0][1][2], [-0.002, 0.003])
    np.testing.assert_allclose(data[1][1][2], [0.001, 0.004])
    assert [n.metadata["原始纵坐标"] for n, _ in data] == ["<I>/mA", "I/mA"]


def test_density_column_is_not_absolute_current_and_no_reference_guess(tmp_path):
    path = file(tmp_path, "time/s,Ewe/V,<I>/mA/cm²\n0,-0.3,-10\n1,-0.2,-5\n")
    ((n, (k, x, y, _)),) = bundle(path)
    assert k == "V" and "测量条件" not in n.metadata
    np.testing.assert_array_equal(x, [0, 1])
    np.testing.assert_array_equal(y, [-0.3, -0.2])
    np.testing.assert_array_equal(n.source["<I>/mA/cm²"], [-10, -5])
    path = file(tmp_path, "Ewe/V,<I>/mA/cm²\n0.1,4\n0.2,6\n")
    with pytest.raises(ValueError, match="列名和单位"):
        bundle(path)


def test_impedance_with_dc_columns_remains_native_and_plain_files_unaffected(tmp_path):
    path = file(
        tmp_path,
        "Freq/Hz,Re(Z)/Ohm,-Im(Z)/Ohm,Ewe/V,<I>/mA,time/s\n100,5,3,0.1,2,0.1\n10,6,4,0.2,3,0.2\n",
    )
    assert read(path) is None
    ((name, (k, x, y, f)),) = bundle(path)
    assert k == "Z" and name.metadata["格式"] == "TXT / CSV"
    np.testing.assert_array_equal(x, [5, 6])
    np.testing.assert_array_equal(y, [3, 4])
    np.testing.assert_array_equal(f, [100, 10])
    path = file(tmp_path, "Cyclic Voltammetry\nPotential/V,Current/A\n0.1,1\n0.2,2\n")
    assert read(path) is None
    ((name, _),) = bundle(path)
    assert name.technique == "CV" and name.metadata["格式"] == "TXT / CSV"


@pytest.mark.parametrize(
    "body",
    [
        "Ewe/V,<I>/mA\n0.1,2\n0.2,NaN\n",
        "Ewe/V,<I>/mA,cycle number\n0.1,2,1\n0.2,3,\n",
        "Ewe/V,Ewe/mV,<I>/mA\n0.1,100,2\n0.2,200,3\n",
        "Ewe/V,<I>/mA,mode,mode\n0.1,2,1,1\n0.2,3,2,2\n",
    ],
)
def test_malformed_recognised_header_does_not_fall_back(tmp_path, body):
    path = file(tmp_path, body)
    with pytest.raises(ValueError, match="EC-Lab"):
        bundle(path)
