"""Candidate process/evidence contract only; no Windows COM on cloud tests."""

import os
from contextlib import contextmanager

import pytest

from tools.verify.origin import multicolumn as candidate


def _write_pid(path):
    path.write_text(str(os.getpid()), encoding="ascii")


def _fail_job():
    raise ValueError("candidate readback failed")


def test_spawn_waits_for_distinct_worker_and_records_failure(tmp_path):
    # Exercise real spawn/join, but with a harmless local synthetic task.
    output = tmp_path / "pid"
    okay = tmp_path / "okay.log"
    candidate._run_job(_write_pid, (output,), okay, timeout=30)
    assert int(output.read_text(encoding="ascii")) != os.getpid()
    assert "Private candidate job completed" in okay.read_text(encoding="utf-8")
    failed = tmp_path / "failed.log"
    with pytest.raises(RuntimeError, match=r"failed.log, exit 1"):
        candidate._run_job(_fail_job, (), failed, timeout=30)
    diagnostic = failed.read_text(encoding="utf-8")
    assert "ValueError: candidate readback failed" in diagnostic
    assert "Private candidate job completed" not in diagnostic


def test_generated_cases_and_logs_survive_first_native_open_failure(monkeypatch, tmp_path):
    root, review = tmp_path / "run", tmp_path / "review"
    root.mkdir()
    review.mkdir()
    actions = []
    cases = ["legend-8-fixed", "legend-15-fixed", "legend-8-best"]

    monkeypatch.setattr(
        candidate, "fixture", lambda count, **kw: ({"count": count}, b"synthetic source PNG")
    )

    def run(action, args, log, *, timeout):
        actions.append((action, log.name, timeout))
        log.write_text(f"private {log.name}", encoding="utf-8")
        if action is candidate._build_template:
            (args[0] / "empty.opju").write_bytes(b"synthetic template")
        elif action is candidate.worker.produce:
            args[1].write_bytes(b"synthetic candidate")
        else:
            # All three writer children have already exited and their evidence
            # is available before any attempt at a native open.
            for case in cases:
                assert (review / (case + ".opju")).read_bytes() == b"synthetic candidate"
                assert (review / (case + "-worker.log")).is_file()
                assert (review / (case + "-source.png")).is_file()
            raise RuntimeError("Origin Load returned false")

    monkeypatch.setattr(candidate, "_run_job", run)
    with pytest.raises(RuntimeError, match="Origin Load returned false"):
        candidate.run_cases(root, review)
    assert [a[0] for a in actions] == [
        candidate._build_template,
        candidate.worker.produce,
        candidate.worker.produce,
        candidate.worker.produce,
        candidate._verify_case,
    ]
    assert [a[2] for a in actions] == [None, 180, 180, 180, None]
    assert (review / "LegendEvent.ogs").is_file()
    assert (review / "template.log").is_file()
    assert (review / "legend-8-fixed-native.log").is_file()


def test_failed_writer_candidate_is_retained_without_attempting_native_open(monkeypatch, tmp_path):
    root, review = tmp_path / "run", tmp_path / "review"
    root.mkdir()
    review.mkdir()
    monkeypatch.setattr(candidate, "fixture", lambda *a, **kw: ({}, b"source"))
    actions = []

    def run(action, args, log, *, timeout):
        actions.append(action)
        log.write_text("worker result", encoding="utf-8")
        if action is candidate._build_template:
            (args[0] / "empty.opju").write_bytes(b"synthetic template")
        else:
            args[1].write_bytes(b"unverified partial candidate")
            raise RuntimeError("readback rejected")

    monkeypatch.setattr(candidate, "_run_job", run)
    with pytest.raises(RuntimeError, match="readback rejected"):
        candidate.run_cases(root, review)
    assert actions == [candidate._build_template, candidate.worker.produce]
    assert (review / "legend-8-fixed.opju").read_bytes() == b"unverified partial candidate"
    assert (review / "legend-8-fixed-source.png").read_bytes() == b"source"
    assert (review / "legend-8-fixed-worker.log").read_text(encoding="utf-8") == "worker result"
    assert not list(review.glob("*-native.*"))


def test_guarded_native_project_closes_even_when_open_or_check_fails(monkeypatch, tmp_path):
    events = []

    class PrivateOrigin:
        def new(self):
            events.append("new")
            # First succeeds; a close error must not replace check failure.
            return events.count("new") == 1

    @contextmanager
    def session():
        events.append("start")
        try:
            yield PrivateOrigin()
        finally:
            events.append("guard exit")

    def fail(*args, **kwargs):
        events.append("check")
        raise ValueError("native open failed")

    monkeypatch.setattr(candidate.template, "private_session", session)
    monkeypatch.setattr(candidate, "check", fail)
    with pytest.raises(ValueError, match="native open failed") as exc:
        candidate._verify_case(tmp_path / "a.opju", {}, None)
    assert events == ["start", "new", "check", "new", "guard exit"]
    assert "Private project close also failed" in exc.value.__notes__[0]


def test_evidence_never_overwrites_and_cleanup_does_not_mask_native_failure(monkeypatch, tmp_path):
    source, target = tmp_path / "source", tmp_path / "existing"
    source.write_bytes(b"new")
    target.write_bytes(b"old")
    with pytest.raises(FileExistsError):
        candidate._copy_new(source, target)
    assert target.read_bytes() == b"old"

    class Temp:
        name = str(tmp_path / "private-work")

        def cleanup(self):
            raise PermissionError("WinError 32")

    def fail(*_):
        raise ValueError("actual native failure")

    review = tmp_path / "review"
    monkeypatch.setattr(candidate, "TemporaryDirectory", lambda **_: Temp())
    monkeypatch.setattr(candidate, "run_cases", fail)
    monkeypatch.setattr(candidate.sys, "platform", "win32")
    monkeypatch.setattr(candidate.sys, "argv", ["multicolumn", "--allow-host", "--review", str(review)])
    with pytest.raises(ValueError, match="actual native failure") as exc:
        candidate.main()
    assert "Temporary candidate cleanup failed" in exc.value.__notes__[0]
    log = (review / "failure.log").read_text(encoding="utf-8")
    assert "actual native failure" in log and "WinError 32" in log


def test_successful_checks_still_require_temporary_cleanup(monkeypatch, tmp_path):
    class Temp:
        name = str(tmp_path / "private-work")

        def cleanup(self):
            raise PermissionError("still locked")

    review = tmp_path / "review"
    monkeypatch.setattr(candidate, "TemporaryDirectory", lambda **_: Temp())
    monkeypatch.setattr(candidate, "run_cases", lambda *_: None)
    monkeypatch.setattr(candidate.sys, "platform", "win32")
    monkeypatch.setattr(candidate.sys, "argv", ["multicolumn", "--allow-host", "--review", str(review)])
    with pytest.raises(PermissionError, match="still locked"):
        candidate.main()
    assert "Temporary candidate cleanup failed" in (review / "failure.log").read_text(encoding="utf-8")
