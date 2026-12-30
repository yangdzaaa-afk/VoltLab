"""Independent synthetic common-method and explicit impedance-column checks.

These test VoltLab readers/writers, not the proprietary CHI text importer.
"""

import hashlib

import numpy as np
import pytest

from tests.fixtures.chi import raw_record
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.formats.chi_archive import MAGIC
from voltlab.formats.dataio import bundle
from voltlab.formats.portable_csv import encode
from voltlab.formats.text_export import SEPARATORS, Options, lines, tables


def save(tmp_path, data, name="impedance.txt", encoding="utf-8"):
    p = tmp_path / name
    p.write_text(data, encoding=encoding)
    return p


def assert_trace(item, expected):
    kind, x, y, f = item[1]
    assert kind == expected[0]
    for actual, wanted in zip((x, y, f), expected[1:], strict=True):
        if wanted is None:
            assert actual is None
        else:
            np.testing.assert_allclose(actual, wanted, rtol=1e-14, atol=0)


def test_ec_lab_arbitrary_order_desktop_raw_export(tmp_path, monkeypatch):
    path = save(
        tmp_path,
        "EC-Lab ASCII FILE\nNb header lines : 3\n"
        "time/s\tfreq/Hz\tRe(Z)/Ohm\t-Im(Z)/Ohm\tEwe/V\t<I>/mA\tcycle number\n"
        "0\t100\t2\t3\t0.5\t-1\t1\n"
        "1\t10\t4\t-2\t0.5\t0\t1\n"
        "2\t10\t5\t1\t0.4\t1\t2\n",
    )
    original = path.read_bytes()
    # Exercise the actual application's file-open command; a positive
    # frequency + impedance is not a voltage/current polarization curve.
    monkeypatch.setattr(dialogs, "open_files", lambda *_, **__: [path])
    api = Api()
    reply = api.call("open", {})
    assert reply["ok"], reply
    files, errors = reply["value"]
    assert not errors and len(files) == 1
    (item,) = api._items
    n, d = item
    assert_trace(item, ("Z", [2, 4, 5], [3, -2, 1], [100, 10, 10]))
    assert "测量条件" not in n.metadata
    assert n.metadata["原始纵坐标"] == "-Im(Z)/Ohm"
    assert n.metadata["原始频率列"] == "freq/Hz"
    assert n.technique == "IMP"
    for key, values in {
        "time/s": [0, 1, 2],
        "Ewe/V": [0.5, 0.5, 0.4],
        "<I>/mA": [-1, 0, 1],
        "cycle number": [1, 1, 2],
    }.items():
        np.testing.assert_array_equal(n.source[key], values)

    # The imported signal reaches the real Nyquist and Bode plotting paths,
    # retaining the raw frequency order (including repeats) and sign.
    for mode, expected_labels, xp, yp in [
        ("raw", ("Z′ (Ω)", "−Z″ (Ω)"), [2, 4, 5], [3, -2, 1]),
        ("bode", ("Frequency (Hz)", "|Z| (Ω)"), [100, 10, 10], np.hypot([2, 4, 5], [3, -2, 1])),
    ]:
        reply = api.call("preview", dict(ids=[0], o=dict(mode=mode, basis="original")))
        assert reply["ok"], reply
        assert reply["value"][-2] == expected_labels
        ((_, px, py, _),) = api._chart[0]
        np.testing.assert_array_equal(px, xp)
        np.testing.assert_allclose(py, yp, rtol=1e-14, atol=0)

    # An ordinary raw CSV is source-bound; don't reuse another experiment's
    # reference/area despite the deliberately conflicting analysis options.
    out = tmp_path / "raw.csv"
    monkeypatch.setattr(dialogs, "save_as", lambda _name, content: out.write_bytes(content))
    result = api.call("csv", dict(ids=[0], o=dict(mode="raw", area=99, ref=dict(kind="total", offset=3))))
    assert result["ok"], result
    (restored,) = bundle(out)
    assert_trace(restored, d)
    rn, _ = restored
    assert "测量条件" not in rn.metadata
    assert rn.metadata["原始来源 SHA-256"] == n.metadata["SHA-256"]
    assert rn.metadata["坐标来源"] == n.metadata["坐标来源"]
    assert rn.source.keys() == n.source.keys()
    for key in rn.source:
        np.testing.assert_array_equal(rn.source[key], n.source[key])
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "body,expected",
    [
        (
            "Re(Z)/Ohm,-Im(Z)/Ohm,Freq/Hz,Phase/deg\n2,3,100,-56\n4,-2,10,27",
            ("Z", [2, 4], [3, -2], [100, 10]),
        ),
        (
            "-Im(Z)/mOhm;Re(Z)/mOhm;Freq/kHz;Phase/deg;\n3,2;2;0,100;-56;\n-2;4;0,010;27;",
            ("Z", [0.002, 0.004], [0.0032, -0.002], [100, 10]),
        ),
        (
            "Freq/Hz,Zreal/Ohm,Zimag/Ohm,Phase/deg\n100,2,-3,-56\n10,4,2,27",
            ("Z", [2, 4], [3, -2], [100, 10]),
        ),
        (
            "Re/Ω,-Im/Ω,f/Hz,Phase/deg\n2,3,100,-56\n4,-2,10,27",
            ("Z", [2, 4], [3, -2], [100, 10]),
        ),
        (
            "Re(Z)/MOhm,Im(Z)/kOhm,Freq/Hz,Phase/deg\n1,-2,100,-56\n2,1,10,27",
            ("Z", [1e6, 2e6], [2000, -1000], [100, 10]),
        ),
    ],
)
def test_explicit_impedance_units_sign_order_and_auxiliary(tmp_path, body, expected):
    (item,) = bundle(save(tmp_path, body, encoding="utf-8-sig"))
    assert_trace(item, expected)
    np.testing.assert_array_equal(item[0].source["Phase/deg"], [-56, 27])
    out = tmp_path / "raw.csv"
    out.write_bytes(encode(item))
    assert_trace(bundle(out)[0], expected)


@pytest.mark.parametrize(
    "body,hint",
    [
        (
            "Freq/Hz,FREQ/kHz,Re(Z)/Ohm,Im(Z)/Ohm\n100,1,2,-3\n10,1,4,2",
            "唯一",
        ),
        (
            "Freq/Hz,Re(Z)/Ohm,-Im(Z)/Ohm,Im(Z)/Ohm\n100,2,3,-3\n10,4,-2,2",
            "唯一",
        ),
        (
            "EC-Lab ASCII FILE\nTime/s,Freq/Hz,Re(Z)/Ohm,Ewe/V,<I>/mA\n0,100,2,0.4,1\n1,10,4,0.4,2",
            "唯一",
        ),
        (
            "Freq/Hz,Re(Z)/Ohm cm2,Im(Z)/Ohm cm2\n100,2,-3\n10,4,2",
            "单位",
        ),
        (
            "Freq/Hz,Re(Z)/Ohm,Im(Z)/Ohm,Extra,Extra\n100,2,-3,7,8\n10,4,2,9,10",
            "重名",
        ),
        (
            "Freq/Hz,Re(Z)/Ohm,,Im(Z)/Ohm\n100,2,0,-3\n10,4,0,2",
            "空列",
        ),
        (
            "Freq/Hz,Re(Z)/Ohm,Im(Z)/Ohm\n100,2,-3\n0,4,2",
            "频率",
        ),
        (
            "Cyclic Voltammetry\nFreq/Hz,Re(Z)/Ohm,Im(Z)/Ohm\n100,2,-3\n10,4,2",
            "方法不符",
        ),
    ],
)
def test_ambiguous_impedance_never_silently_falls_back(tmp_path, body, hint):
    with pytest.raises(ValueError, match=hint):
        bundle(save(tmp_path, body))


@pytest.mark.parametrize(
    "axis,typ,kind,coordinates",
    [
        ("Time/s", "Impedance - Time", "ZT", [1, 2]),
        ("Potential/V", "Impedance - Potential", "ZE", [1, 2]),
    ],
)
@pytest.mark.parametrize("magnitude", [False, True])
def test_impt_impe_preserve_first_auxiliary_when_magnitude_absent(
    tmp_path, axis, typ, kind, coordinates, magnitude
):
    header = f"{axis},Re(Z)/Ohm,Im(Z)/Ohm," + ("Z/Ohm," if magnitude else "") + "Phase/deg"
    body = typ + "\n" + header + "\n"
    body += "1,2,-3," + ("3.606," if magnitude else "") + "-56\n"
    body += "2,4,2," + ("4.472," if magnitude else "") + "27"
    items = bundle(save(tmp_path, body))
    assert len(items) == 3
    expected_mag = [3.606, 4.472] if magnitude else np.hypot([2, 4], [-3, 2])
    for item, expected_y in zip(items, [expected_mag, [2, 4], [-3, 2]], strict=True):
        assert_trace(item, (kind, coordinates, expected_y, None))
        np.testing.assert_array_equal(item[0].source["Phase/deg"], [-56, 27])


def common_bin(method):
    # Independently constructed numeric fixtures following the documented
    # variable-length 21.02 BIN layout; no original files are needed here.
    if method == "IMP":
        data = np.array(
            [[100, 100, 2, -3], [10, 10, 4, 2], [1, 1, 6, -5], [0.1, 0.1, 8, 0]],
            dtype="<f4",
        )
        raw = raw_record("IMP", n=4, cols=4)
        return raw[: -data.nbytes] + data.tobytes()
    p = [0.4, 0.0, 0.4, 0.0, 0.2, 0.1, 0, 1, 0.1]
    return raw_record(method, n=4, p=p)


@pytest.mark.parametrize("method", ["LSV", "i-t", "CP", "IMP"])
@pytest.mark.parametrize("sep", SEPARATORS)
def test_common_bin_voltlab_conversion_roundtrip(tmp_path, method, sep):
    source = tmp_path / f"{method}.bin"
    source.write_bytes(common_bin(method))
    before = source.read_bytes()
    (native,) = bundle(source)
    n, d = native
    expected = {
        "LSV": ("E", [0.4, 0.3, 0.2, 0.1], [0, 1, 2, 3], None),
        "i-t": ("t", [0.1, 0.2, 0.3, 0.4], [0, 1, 2, 3], None),
        "CP": ("V", [0.1, 0.2, 0.3, 0.4], [0, 1, 2, 3], None),
        "IMP": ("Z", [2, 4, 6, 8], [3, -2, 5, 0], [100, 10, 1, np.float32(0.1)]),
    }[method]
    assert_trace(native, expected)
    opts = Options(separator=sep)
    out = tmp_path / ("converted" + opts.suffix)
    out.write_text("\r\n".join(lines(n, tables([native]), opts)) + "\r\n", encoding="utf-8-sig")
    (restored,) = bundle(out)
    assert restored[0].technique == method
    assert_trace(restored, d)
    for a, b in zip(restored[1][1:], d[1:], strict=True):
        if a is not None:
            np.testing.assert_array_equal(a, b)
    assert source.read_bytes() == before


def test_legacy_compact_lsv_preserves_source_hash_without_inventing_timestamp(tmp_path):
    # The existing reader defines a deliberately narrow compact layout:
    # method string, zero-filled preamble, year, point counts and raw values.
    n = 4
    raw = np.zeros(n + 363, dtype="<u4")
    bytes_view = raw.view(np.uint8)
    bytes_view[:4] = np.frombuffer(MAGIC, dtype=np.uint8)
    raw[1] = 3
    bytes_view[8:11] = np.frombuffer(b"LSV", dtype=np.uint8)
    raw[[124, 126, 127]] = n, n, 2021
    floats = raw.view("<f4")
    floats[[213, 214, 217, 221]] = 0.4, 0.0, 0.2, 0.1
    floats[363:] = [0, 1, 2, 3]
    p = tmp_path / "compact.bin"
    p.write_bytes(raw.tobytes())
    (item,) = bundle(p)
    name, d = item
    assert_trace(item, ("E", [0.4, 0.3, 0.2, 0.1], [0, 1, 2, 3], None))
    assert name.metadata["实验年份"] == 2021
    assert "实验时间" not in name.metadata
    assert name.metadata["SHA-256"] == hashlib.sha256(raw.tobytes()).hexdigest()
    out = tmp_path / "compact.csv"
    out.write_bytes(encode(item))
    (restored,) = bundle(out)
    assert_trace(restored, d)
    assert restored[0].metadata["原始来源 SHA-256"] == name.metadata["SHA-256"]
    assert "实验时间" not in restored[0].metadata


def test_explicit_impedance_keeps_channel_sections_separate(tmp_path):
    path = save(
        tmp_path,
        "A.C. Impedance\nChannel 1:\nRe(Z)/Ohm,Freq/Hz,Im(Z)/Ohm\n"
        "2,100,-3\n4,10,2\n"
        "Channel 2:\nFreq/Hz,-Im(Z)/Ohm,Re(Z)/Ohm\n"
        "100,5,6\n10,-4,8\n",
    )
    first, second = bundle(path)
    assert first[0].technique == second[0].technique == "IMP"
    assert "第 1 组" in first[0] and "第 2 组" in second[0]
    assert_trace(first, ("Z", [2, 4], [3, -2], [100, 10]))
    assert_trace(second, ("Z", [6, 8], [5, -4], [100, 10]))
