from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import unquote

import numpy as np
import pytest

from tools.verify.acquisition import recorded_impedance as eis
from tools.verify.acquisition import recorded_suite as suite
from tools.verify.acquisition.recorded_inputs import raw_bytes


def test_unpack_five_byte_values_and_mixed_word_pairs_in_physical_order():
    source = {
        "原码字节 6–7 / LE": np.array([0x7F89, 0xFF01], float),
        "原码字节 1–5 / LE": np.array([0xFE759311FF, 0xC798000045], float),
        "值": [1.0, 2.0],
    }
    assert raw_bytes(source, 2, 7) == bytes.fromhex("ff119375fe897f 45000098c701ff")


@pytest.mark.parametrize(
    "key,data",
    [
        ("3–4", [0]),
        ("1–5", [0]),
        ("2–4", [0]),
        ("1–4", []),
        ("1–4", [1, 2]),
        ("1–4", [0.25]),
        ("1–4", [-1]),
        ("1–4", [2**32]),
        ("1–4", [float("nan")]),
    ],
)
def test_raw_parts_cannot_shift_or_truncate(key, data):
    with pytest.raises(AssertionError):
        raw_bytes({f"原码字节 {key} / LE": data}, 1, 4)


def entry(folder, **changes):
    base = suite.Entry(
        folder / "a b(1).vlt", datetime(2026, 1, 2, 12, 0), "ECN", "已收齐", 40, 40, 1, 2, True, True
    )
    return replace(base, **changes)


def test_report_keeps_interrupted_state_and_unconfirmed_exit_separate(tmp_path):
    good = entry(tmp_path)
    manual = entry(tmp_path, path=tmp_path / "stop.vlt", status="手动停止", n=14)
    failed = entry(
        tmp_path, path=tmp_path / "err.vlt", method="IMP", n=9, status="异常中断", exit_sent=False
    )
    short = entry(tmp_path, path=tmp_path / "cut.vlt", method="FTACV", status="异常中断")
    rows = [good, manual, failed, short]
    s = suite.report(tmp_path, rows)
    assert "1 种有收齐" in s and "103 个采样点" in s and "8 处标记" in s
    assert "手动停止 1 份" in s and "异常中断 2 份" in s and "1 份退出未确认" in s
    assert str(tmp_path) not in s and unquote(s).count(good.path.name) == 2
    assert s.count("err.vlt") == s.count("cut.vlt") == 1
    assert "退出未确认，已关串口" in s and not short.finished
    assert not replace(good, closed=False).finished


def test_original_impedance_verifier_still_requires_confirmed_exit(monkeypatch):
    f = Mock()
    monkeypatch.setattr(eis, "compare_windows", f)
    with pytest.raises(AssertionError):
        eis.check(None, None, [], {"端口关闭": True, "退出序列": "未确认"}, "stopped")
    f.assert_not_called()


def test_calendar_order_and_percent_encoded_relative_links(tmp_path):
    p = tmp_path / "接收 文档" / "读取#1(早).vlt"
    old = entry(tmp_path, path=p)
    new = entry(tmp_path, path=tmp_path / "Z.vlt", when=datetime(2026, 1, 3), marks=0)
    s = suite.report(tmp_path, [old, new])
    assert s.count("(Z.vlt)") == 2
    assert "#1(" not in s and "接收 文档/读取#1(早).vlt" in unquote(s)
    with pytest.raises(ValueError):
        old.link(tmp_path / "unrelated", "open")


def test_index_does_not_replace_files_or_reference_unselected_directories(tmp_path, monkeypatch):
    records = tmp_path / "data"
    records.mkdir()
    other = tmp_path / "sub"
    other.mkdir()
    p = records / "A.vlt"
    p.write_bytes(b"unchanged")
    before = tmp_path / "index.md"
    before.write_text("saved", encoding="utf8")
    mock = Mock(return_value=[entry(tmp_path, path=p)])
    monkeypatch.setattr(suite, "review", mock)
    for target in [before, other / "index.md", tmp_path / "outside.vlt"]:
        monkeypatch.setattr("sys.argv", ["suite", "original.exe", str(records), "--index", str(target)])
        with pytest.raises(SystemExit) as exc:
            suite.main()
        assert exc.value.code != 0
        mock.assert_not_called()
    assert before.read_text(encoding="utf8") == "saved"
    target = tmp_path / "new.md"
    monkeypatch.setattr(
        "sys.argv", ["suite", "original.exe", str(records), str(p), "--index", str(target)]
    )
    suite.main()
    mock.assert_called_once_with(Path("original.exe"), [p.resolve()])
    assert "data/A.vlt" in target.read_text(encoding="utf8")
    assert p.read_bytes() == b"unchanged"
