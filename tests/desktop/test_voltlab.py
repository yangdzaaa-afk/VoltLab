import io

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.analysis.core import process
from voltlab.experiments.plans import compile_plan
from voltlab.formats.dataio import binary, read
from voltlab.reporting.paper import chart
from voltlab.reporting.workbook import book


def test_macro():
    row = dict(
        tech="cv",
        ei="0",
        eh=".3",
        el="-.2",
        v="50",
        pn="p",
        cl="2",
        si="1",
        sens="1e-4",
        qt="2",
        name="CV_1",
    )
    s = compile_plan([row])
    assert "run" not in s and "v = 0.05" in s and "si = 0.001" in s
    assert compile_plan([row, dict(row, tech="lsv", name="b", ef="1")], True).count("run") == 2
    for bad in [dict(name="x\nrun"), dict(si="0"), dict(cl="2.2"), dict(ei=".3"), dict(v="nan")]:
        with pytest.raises(ValueError):
            compile_plan([row | bad])
    with pytest.raises(ValueError):
        compile_plan([row, row])


def test_binary():
    a = np.zeros(124 + 239 + 5, dtype="<f4")
    u = a.view("<u4")
    u[124:128] = [5, 0, 5, 2025]
    a[213:215] = [1, 1.005]
    a[221] = 0.001
    raw = bytes.fromhex("80f21c0003000000") + b"LSV" + a.tobytes()[11:]
    np.testing.assert_allclose(binary(raw)[1], np.arange(5) * 0.001 + 1)
    with pytest.raises(ValueError):
        binary(raw[:-4])


def test_text_book(tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("Time/sec, Current/mA\n0,1\n1,3\n", encoding="utf8")
    items = [("test", read(path))]
    result = process(items, dict(area="2"))
    np.testing.assert_allclose(result[1][0][2], [0.5, 1.5])
    assert "积分 1 mC" in result[2][0]
    wb = load_workbook(io.BytesIO(book(result, items, {})))
    assert wb["原始1"]["B4"].value == 0.003
    assert wb["结果1"]["B4"].value == 1.5
    assert chart(result, "png").startswith(b"\x89PNG")
    assert chart(result, "pdf").startswith(b"%PDF")
    path.write_text("Potential/V,Current/A\n1,0\n2,nan", encoding="utf8")
    with pytest.raises(ValueError):
        read(path)


def test_tafel():
    x = np.arange(6) * 0.06
    items = [("LSV", ("E", x, 0.001 * 10 ** (x / 0.12), None))]
    result = process(items, dict(mode="tafel", area="1", low="0", high="1", eq="0"))
    assert "120 mV/dec" in result[2][0]
    result = process(items, dict(shift=".2", r="3"))
    assert result[1][0][1][0] == pytest.approx(0.197)


def test_cap():
    x = np.array([-1.0, 0, 1, 0, -1])
    items = [(str(v), ("E", x, np.array([1, 1, 0, -1, -1]) * v * 1e-6, None)) for v in [10, 20, 50]]
    result = process(items, dict(mode="cap", target="0", rates="10,20,50", cs="40"))
    assert "Cdl 1 mF" in result[2][0] and "ECSA 25 cm²" in result[2][0]


def test_eis():
    f = np.geomspace(1e5, 0.1, 60)
    z = 4 + 50 / (1 + 2j * np.pi * f * 50 * 1e-5)
    result = process([("a", ("Z", z.real, -z.imag, f))], dict(mode="eis"))
    assert "Rs 4 Ω · Rct 50 Ω · C 10 μF" in result[2][0]


def test_mcr_byte_count():
    from voltlab.experiments.plans import encode_mcr

    body = "folder:样品\r\ntech: cv\r\n"
    data = encode_mcr(body)
    assert data[:4] == len(body.encode("gbk")).to_bytes(4, "little")
    assert data[4:].decode("gbk") == body


def test_port_candidates():
    from voltlab.acquisition.usb_info import describe

    rows = [
        dict(InstanceId=r"USB\VID_10C4&PID_EA60\secret", FriendlyName="CP210x (COM7)", Status="OK"),
        dict(InstanceId=r"USB\VID_OTHER", FriendlyName="Other (COM8)", Class="Ports"),
        dict(InstanceId=r"PCI\X", FriendlyName="COM2", Class="Ports"),
    ]
    report = describe(rows)
    assert "COM7" in report and "COM8" in report
    assert "secret" not in report and "COM2" not in report
    assert "未发现" in describe([])



def test_descriptor_failure_is_not_a_port_or_a_device_identity():
    from voltlab.acquisition.usb_info import describe

    failed = dict(
        InstanceId=r"USB\VID_0000&PID_0002\private",
        FriendlyName="Unknown USB Device (Device Descriptor Request Failed)",
        Status="Error",
    )
    result = describe([failed])
    assert "描述符" in result and "无法判断" in result
    assert "private" not in result and "CP210x 候选" not in result
    assert "描述符" not in describe([dict(failed, Status="Unknown")])
