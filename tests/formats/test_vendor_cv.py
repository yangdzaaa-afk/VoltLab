"""Check CV source eligibility against the native implicit sweep contract."""

import numpy as np
import pytest

from tests.fixtures.chi import raw_record
from voltlab.formats.dataio import binary_bundle
from voltlab.formats.vendor_cv import checked


def make_curve(*, step=0.001, up=True, start=0.2):
    high, low = 0.8, 0.0
    segments = 2
    first = high - start if up else start - low
    n = round((first + (segments - 1) * (high - low)) / step)
    p = [start, low, high, low, 0.05, step, int(up), segments, step]
    item = binary_bundle("synthetic-cv.bin", raw_record(n=n, p=p))[0]
    name, (kind, x, _, f) = item
    name.metadata.update({"灵敏度设定 / A V⁻¹": 0.0001, "静置时间 / s": 2})
    y = np.sin(np.arange(n)) * 1e-6
    return name, (kind, x, y, f)


@pytest.mark.parametrize("step,up,start", [(0.001, True, 0.2), (0.001, False, 0.6), (0.004, True, 0.2)])
def test_native_implicit_axis_can_be_rebuilt_from_its_record(step, up, start):
    item = make_curve(step=step, up=up, start=start)
    source = checked(item)
    assert (
        source.initial == start and source.positive == up and source.rate == 0.05 and source.step == step
    )
    assert source.date.year == 2026 and source.date.month == 3
    assert source.segments == 2
    np.testing.assert_array_equal(source.x, item[1][1])
    np.testing.assert_array_equal(source.y, item[1][2])


def test_missing_or_conflicting_fields_never_guessed():
    item = make_curve()
    name = item[0]
    name.metadata.pop("静置时间 / s")
    with pytest.raises(ValueError, match="缺少原始实验参数.*静置时间"):
        checked(item)
    name.metadata["静置时间 / s"] = 2
    name.metadata["Quiet Time (sec)"] = 1
    with pytest.raises(ValueError, match="冲突"):
        checked(item)


@pytest.mark.parametrize(
    "field,value",
    [
        ("数据范围", "导出片段"),
        ("接收状态", "stopped"),
        ("通道", "第二通道"),
        ("计划点数", 1),
        ("起扫方向", "反向"),
        ("核验范围", "未核验布局"),
    ],
)
def test_ambiguous_or_incomplete_curve_is_refused(field, value):
    item = make_curve()
    item[0].metadata[field] = value
    with pytest.raises(ValueError):
        checked(item)


def test_wrong_method_and_edited_coordinates_and_unrepresentable_current_are_rejected():
    name, (kind, x, y, f) = make_curve()
    name.technique = "LSV"
    with pytest.raises(ValueError, match="其他方法尚未核验"):
        checked((name, (kind, x, y, f)))
    name.technique = "CV"
    after = x.copy()
    after[57] += 0.001
    with pytest.raises(ValueError, match="不能按原厂.*重建"):
        checked((name, (kind, after, y, f)))
    with pytest.raises(ValueError, match="单精度"):
        checked((name, (kind, x, np.full_like(y, 1e100), f)))
    with pytest.raises(ValueError, match="单精度"):
        checked((name, (kind, x, np.full_like(y, 1e-300), f)))


def test_raw_values_and_additional_source_data_are_not_modified():
    name, data = item = make_curve()
    orig = data[1].copy(), data[2].copy()
    name.source = {"原码": np.arange(len(data[1]))}
    source = checked(item)
    assert "额外源列" in source.warning and "原厂 BIN" in source.warning
    for x, old in zip(data[1:3], orig, strict=True):
        np.testing.assert_array_equal(x, old)
    np.testing.assert_array_equal(name.source["原码"], np.arange(len(data[1])))


def synthetic_template(item, *, memo="private template memo", result="private stale note", changed=False):
    """Synthetic CHI-style fixture, not proof of a real receiver's syntax."""
    name, (kind, x, y, f) = item
    source = checked(item)
    lines = [
        f"March {source.date.day}, {source.date.year}   {source.date:%H:%M:%S}",
        "Cyclic Voltammetry",
        "File: private source filename",
        "Data Source:  Experiment",
        "Instrument Model:  CHI920D",
        "Header: " + memo,
        "Note: " + result,
        "",
        f"Init E (V) = {source.initial}",
        f"High E (V) = {source.high}",
        f"Low E (V) = {source.low}",
        "Init P/N = " + ("P" if source.positive else "N"),
        f"Scan Rate (V/s) = {source.rate}",
        f"Segment = {source.segments}",
        f"Sample Interval (V) = {source.step}",
        f"Quiet Time (sec) = {source.quiet}",
        f"Sensitivity (A/V) = {source.sens}",
        "",
        "Potential/V, Current/A",
        "",
        *(f"{a:.17g}, {b:.17g}" for a, b in zip(x, y + (2e-5 if changed else 0.0), strict=True)),
    ]
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def test_exchange_replaces_numeric_table_and_date_but_not_template_provenance(tmp_path):
    from voltlab.formats.dataio import bundle
    from voltlab.formats.vendor_cv_template import encode

    item = make_curve()
    item[0].metadata.update({"Instrument Model": "CHI920D", "Data Source": "Experiment"})
    template = synthetic_template(item, changed=True)
    result, warning = encode(item, template)
    assert b"March 1, 2026   17:54:12\r\n" in result
    assert b"private" not in result
    assert result.endswith(b"\r\n") and not result.startswith(b"\xef\xbb\xbf")
    assert "单精度" in warning
    path = tmp_path / "roundtrip.txt"
    path.write_bytes(result)
    (read,) = bundle(path)
    assert read[0].technique == "CV" and read[0].scan == item[0].scan
    np.testing.assert_array_equal(read[1][1], item[1][1])
    np.testing.assert_array_equal(read[1][2], item[1][2])


@pytest.mark.parametrize(
    "modify",
    [
        lambda b: b.replace(b"Header:", b"Other:"),
        lambda b: b.replace(b"Note:", b"Other:"),
        lambda b: b.replace(b"Quiet Time (sec) = 2.0", b"Quiet Time (sec) = 3.0"),
        lambda b: b.replace(b"Sample Interval (V) = 0.001", b"Sample Interval (V) = 0.0005"),
        lambda b: b.replace(b"Quiet Time (sec) = 2.0", b"Other Setting = 2.0"),
        lambda b: b.replace(b"Init E (V)", b"Other Setting = 2.0\r\nInit E (V)"),
        lambda b: b.replace(b"Instrument Model:  CHI920D", b"Instrument Model: Other"),
    ],
)
def test_template_is_not_a_vehicle_for_foreign_settings_or_metadata(modify):
    from voltlab.formats.vendor_cv_template import encode

    item = make_curve()
    with pytest.raises(ValueError):
        encode(item, modify(synthetic_template(item)))


def test_unknown_source_does_not_inherit_vendor_model_from_template():
    from voltlab.formats.vendor_cv_template import encode

    item = make_curve()
    template = synthetic_template(item)
    item[0].metadata["格式"] = "VoltLab 原始 CSV/1"
    with pytest.raises(ValueError, match="原厂来源"):
        encode(item, template)


def test_small_sensitivities_still_require_relative_agreement():
    item = make_curve()
    item[0].metadata["灵敏度设定 / A V⁻¹"] = 1e-12
    item[0].metadata["Sensitivity (A/V)"] = 1e-10
    with pytest.raises(ValueError, match="冲突"):
        checked(item)


def test_same_date_1200_point_native_header_pattern():
    from voltlab.formats.vendor_cv_template import encode

    p = [0.5, 0, 0.5, -0.1, 0.2, 0.001, 0, 2, 0.001]
    name, data = binary_bundle("sample.bin", raw_record(n=1200, p=p))[0]
    name.metadata.update(
        {"实验时间": "2021-06-01 15:50:30", "静置时间 / s": 2, "灵敏度设定 / A V⁻¹": 1e-6}
    )
    item = name, data
    template = synthetic_template(item).replace(b"March 1, 2021", b"June 1, 2021")
    output, _ = encode(item, template)
    assert output.startswith(
        b"June 1, 2021   15:50:30\r\nCyclic Voltammetry\r\nFile: VoltLab-CHI-CV.txt\r\nData Source:  Experiment\r\nInstrument Model:  CHI920D\r\nHeader: \r\nNote: \r\n"
    )
    assert output.endswith(b"\r\n") and b"Segment = 2\r\n" in output
    with pytest.raises(ValueError, match="原始实验时间"):
        encode(item, template.replace(b"June 1, 2021", b"June 2, 2021"))
    with pytest.raises(ValueError, match="包括原始电流"):
        encode(item, synthetic_template(item, changed=True).replace(b"March 1, 2021", b"June 1, 2021"))
