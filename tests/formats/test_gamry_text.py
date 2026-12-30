"""Synthetic inputs built from the published Gamry IVT/TABLE convention."""

import numpy as np
import pytest

from voltlab.desktop.app import Api
from voltlab.desktop.controllers.files import read_signals
from voltlab.formats.dataio import bundle
from voltlab.formats.portable_csv import encode


def sample(tag="CURVE", count=4):
    # No vendor experiment data: invented points include returning potentials,
    # repeated times, sign changes, and one overloaded reading.
    return (
        f"{tag}\tTABLE\t{count}\n"
        "\tPt\tT\tVf\tIm\tVu\tSig\tAch\tIERange\tOver\n"
        "\t#\ts\tV vs. Ref.\tA\tV\tV\tV\t#\tbits\n"
        "\t0\t0\t-.4\t-.002\t.2\t1.2\t.1\t3\t.............\n"
        "\t1\t1\t.3\t.004\t.6\t1.4\t.2\t4\t....i........\n"
        "\t2\t1\t.3\t.002\t.8\t1.6\t.2\t4\t.............\n"
        "\t3\t2\t-.4\t-.001\t.9\t1.8\t.3\t3\t.............\n"
    )


def write(tmp_path, body, name="synthetic.DTA", encoding="utf-8"):
    path = tmp_path / name
    path.write_text(body, encoding=encoding)
    return path


def head():
    return 'EXPLAIN\nTAG\tCV\nNOTES\tLABEL\tThis synthetic note has an unmatched " character\n'


def test_native_gamry_desktop_and_raw_csv_roundtrip(tmp_path):
    path = write(tmp_path, head() + sample())
    items, errors = read_signals([path])
    assert not errors
    assert [d[0] for _, d in items] == ["E", "t", "V"]
    e, t, current = [-0.4, 0.3, 0.3, -0.4], [0, 1, 1, 2], [-0.002, 0.004, 0.002, -0.001]
    for (name, (kind, x, y, f)), xp, yp in zip(items, [e, t, t], [current, current, e], strict=True):
        np.testing.assert_array_equal(x, xp)
        np.testing.assert_array_equal(y, yp)
        assert f is None
        assert name.technique is None and name.scan is None
        assert "测量条件" not in name.metadata
        assert name.metadata["过载或异常标志点数"] == 1
        np.testing.assert_array_equal(name.source["Over / 非正常标志位置掩码"], [0, 16, 0, 0])
        np.testing.assert_array_equal(name.source["Pt / #"], range(4))
        np.testing.assert_array_equal(name.source["Vu / V"], [0.2, 0.6, 0.8, 0.9])
        csv_path = tmp_path / f"{name.metadata['原始横坐标'][0]}-{name.metadata['原始纵坐标'][0]}.csv"
        csv_path.write_bytes(encode((name, (kind, x, y, f))))
        restored = bundle(csv_path)[0]
        assert restored[0].metadata["来源"] == name.metadata["来源"]
        assert "Over 有 1 点" in restored[0].metadata["恢复提示"]
        np.testing.assert_array_equal(restored[1][1], x)
        np.testing.assert_array_equal(restored[1][2], y)
        np.testing.assert_array_equal(restored[0].source["Over / 非正常标志位置掩码"], [0, 16, 0, 0])
    api = Api()
    api._add(items)
    result = api.call("metadata", {"ids": [0, 1, 2]})
    assert result["ok"]


def test_multiple_tables_not_stitched_or_sorted(tmp_path):
    body = head() + sample("CURVE1").replace("CURVE1\tTABLE", "TABLE\tCURVE1")
    body += "QUANT\tAFTER\t7\n" + sample("CURVE2")
    path = write(tmp_path, body)
    items = bundle(path)
    assert len(items) == 6
    assert [name.metadata["原始数据表"] for name, _ in items] == ["CURVE1"] * 3 + ["CURVE2"] * 3
    np.testing.assert_array_equal(items[0][1][1], items[3][1][1])


@pytest.mark.parametrize(
    "name,body,encoding",
    [
        ("explicit.csv", "Im/mA,T/s,Vf/V\n-2,0,-.4\n4,1,.3\n2,1,.3\n-1,2,-.4\n", "utf-8"),
        (
            "explicit.txt",
            "Vf (mV);Im (µA);T (min)\n-400;-2000;0\n300;4000;0,016666666666666666\n300;2000;0,016666666666666666\n-400;-1000;0,033333333333333333\n",
            "utf-16",
        ),
        (
            "pasted.txt",
            "Pt\tT\tVf\tIm\n#\ts\tV\tA\n0\t0\t-.4\t-.002\n1\t1\t.3\t.004\n2\t1\t.3\t.002\n3\t2\t-.4\t-.001\n",
            "utf-8",
        ),
    ],
)
def test_export_columns_convert_si_without_assuming_technique(tmp_path, name, body, encoding):
    path = write(tmp_path, body, name, encoding)
    items = bundle(path)
    assert [d[0] for _, d in items] == ["E", "t", "V"]
    np.testing.assert_allclose(items[0][1][1], [-0.4, 0.3, 0.3, -0.4])
    np.testing.assert_allclose(items[0][1][2], [-0.002, 0.004, 0.002, -0.001])
    np.testing.assert_allclose(items[1][1][1], [0, 1, 1, 2])
    for name, _ in items:
        assert name.technique is None and "测量条件" not in name.metadata


@pytest.mark.parametrize(
    "body,hint",
    [
        (head() + sample(count=5), "点数"),
        (head() + sample(count=3), "点数"),
        (head() + sample().replace("\tA\tV\tV", "\tmA/cm2\tV\tV"), "单位"),
        (head() + sample().replace("CURVE\tTABLE", "ZCURVE\tTABLE"), "阻抗"),
        (head() + sample().replace("Vf\tIm", "Vf\tVf"), "重复"),
        (head() + sample().replace("-.002", "nan"), "非有限"),
        (head() + sample().replace("....i........", "nan!"), "数据"),
    ],
)
def test_unsupported_or_damaged_native_fails_closed(tmp_path, body, hint):
    with pytest.raises(ValueError, match=hint):
        bundle(write(tmp_path, body))


def test_density_is_not_absolute_and_unlabelled_export_not_inferred(tmp_path):
    for body in (
        "T/s,Vf/V,Im/mA/cm2\n0,.2,-1\n1,.3,2\n",
        "T,Vf,Im\n0,.2,-1\n1,.3,2\n",
    ):
        with pytest.raises(ValueError, match="单位"):
            bundle(write(tmp_path, body, "unknown.csv"))


def test_open_circuit_no_fabricated_current(tmp_path):
    body = (
        head()
        + "OCVCURVE\tTABLE\t2\n\tPt\tT\tVf\tOver\n\t#\ts\tV\tbits\n\t0\t0\t.4\t.............\n\t1\t2\t.6\t.............\n"
    )
    ((_, (kind, t, v, _)),) = bundle(write(tmp_path, body))
    assert kind == "V"
    np.testing.assert_array_equal(t, [0, 2])
    np.testing.assert_array_equal(v, [0.4, 0.6])
