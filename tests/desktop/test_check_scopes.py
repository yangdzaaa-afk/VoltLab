"""Offline selection must not silently drop protection or historical regressions."""

import pytest

from tools import check


def covers(target, suite):
    return target in suite or target.split("::", 1)[0] in suite


def test_each_supported_sample_method_has_a_focused_check():
    from voltlab.experiments.sample_route import METHODS_SUPPORTED

    assert METHODS_SUPPORTED == {k for group in check.FAMILIES for k in group.split()}


def test_method_scope_preserves_protections_and_groups_without_duplicate_runs():
    for group in check.FAMILIES:
        for method in group.split():
            subset = check.sample_selection([method])
            assert all(covers(t, subset) for t in check.PROTECTIONS)
            assert all((check.ROOT / t.split("::", 1)[0]).is_file() for t in subset)
            assert any(t.endswith(".py") and t not in check.PROTECTIONS for t in subset)
            assert "tests/desktop/test_package.py" not in subset
    pair = check.sample_selection(["CV", "LSV", "cv"])
    assert pair == check.sample_selection(["lsv"])
    assert pair.count("tests/desktop/test_sample_scan.py") == 1
    assert "tests/desktop/test_sample_fourier.py" not in pair
    assert check.sample_selection(["i-t", "IMP", "OCPT"]) == check.sample_selection(["it", "eis", "ocp"])


def test_reopen_and_export_follow_the_receiver_family_exactly_once():
    module = "tests/desktop/test_sample_workflow_matrix.py"
    case = module + "::test_sample_to_reopened_figure"
    for group in check.FAMILIES:
        members = group.split()
        for shared in (True, False):
            targets = check.sample_selection([*members, members[0]], shared=shared)
            assert [t for t in targets if t.startswith(module)] == [f"{case}[{k}]" for k in members]
    assert [t for t in check.sample_selection() if t.startswith(module)] == [module]


def test_shared_selection_unifies_full_modules_and_individual_protection_cases():
    core = check.sample_selection(shared=True)
    union = check.sample_selection(["hmv"], shared=True)
    assert set(core) <= set(union)
    assert all(covers(target, core) for target in (*check.PROTECTIONS, *check.SHARED))
    assert "tests/desktop/test_sample_hmv.py" in set(union) - set(core)
    assert not any("::" in p and p.split("::")[0] in union for p in union)


def test_stage_keeps_legacy_full_scope_and_discovers_future_methods(tmp_path, monkeypatch):
    all_tests = check.sample_selection()
    assert set(check.sample_tests()) <= set(all_tests)
    assert all(covers(t, all_tests) for t in (*check.SHARED, *check.PROTECTIONS))
    assert {"tests/desktop/test_device_sequence.py", "tests/desktop/test_package.py"} <= set(all_tests)
    monkeypatch.setattr(check, "ROOT", tmp_path)
    extra = "tests/desktop/test_sample_future.py"
    (tmp_path / extra).parent.mkdir(parents=True)
    (tmp_path / extra).touch()
    assert extra in check.sample_selection()
    assert extra not in check.sample_selection(["cv"])


@pytest.mark.parametrize(
    "args",
    [
        ["--focus", "sample", "--methods", "cv", "typo"],
        ["--focus", "sample", "--methods"],
        ["--focus", "we1", "--methods", "cv"],
        ["--methods", "it"],
        ["--jobs", "2"],
        ["--focus", "we1", "--jobs", "4"],
        ["--focus", "sample", "--jobs", "0"],
        ["--focus", "sample-core", "--jobs", "9"],
    ],
)
def test_invalid_invocation_does_not_fall_back_to_another_suite(args, monkeypatch):
    monkeypatch.setattr(check, "check", lambda *a: pytest.fail("unexpected suite"))
    with pytest.raises(SystemExit) as fail:
        check.main(args)
    assert fail.value.code == 2


def test_parallel_checks_keep_identical_targets_and_report_failures(monkeypatch):
    monkeypatch.setattr(check, "find_spec", lambda name: object())
    monkeypatch.setattr(check.shutil, "which", lambda _: "node")
    monkeypatch.setattr(check, "validate_resources", lambda: ())
    results = []

    def capture(module, *args):
        assert module == "pytest"
        tests = tuple(t for t in args if t.startswith("tests/"))
        assert tests == check.sample_selection(["PSA", "HMV"], shared=True)
        results.append(args[: -len(tests)])

    monkeypatch.setattr(check, "check", capture)
    base = ["--focus", "sample-core", "--methods", "PSA", "HMV"]
    for n in ("1", "4"):
        check.main([*base, "--jobs", n])
    single, parallel = results
    assert "-n" not in single
    assert parallel[parallel.index("-n") + 1] == "4"
    assert "--max-worker-restart=0" in parallel
    assert not set(single) - set(parallel)

    def fail(*args):
        raise check.subprocess.CalledProcessError(1, "pytest")

    monkeypatch.setattr(check, "check", fail)
    with pytest.raises(check.subprocess.CalledProcessError):
        check.main([*base, "--jobs", "4"])


def test_worker_selection_respects_machine_and_optional_installation(monkeypatch):
    monkeypatch.setattr(check.os, "process_cpu_count", lambda: 32, raising=False)
    monkeypatch.setattr(check, "find_spec", lambda name: object())
    for small, limit in [(False, "6"), (True, "3")]:
        opts = check.sample_options(None, small=small)
        assert opts[opts.index("-n") + 1] == limit
    monkeypatch.setattr(check, "find_spec", lambda _: None)
    assert check.sample_options(None) == check.sample_options(1)
    with pytest.raises(ValueError, match="pytest-xdist"):
        check.sample_options(2)
    monkeypatch.setattr(check.os, "process_cpu_count", lambda: 1)
    monkeypatch.setattr(check, "find_spec", lambda name: object())
    assert "-n" not in check.sample_options(None)


def test_utf8_goes_to_workers_without_changing_the_parent(monkeypatch):
    monkeypatch.setenv("PYTHONUTF8", "0")
    launched = []
    monkeypatch.setattr(check.subprocess, "run", lambda cmd, **kwargs: launched.append((cmd, kwargs)))
    check.check("pytest", "-n", "2", "tests/desktop/test_check_scopes.py")
    assert launched[0][1]["env"]["PYTHONUTF8"] == "1"
    assert launched[0][1]["check"]
    assert check.os.environ["PYTHONUTF8"] == "0"


def test_method_checklist_tracks_forms_encoders_and_scripts():
    from tools.verify.acquisition import method_coverage

    assert method_coverage.report() == method_coverage.TARGET.read_text(encoding="utf-8"), (
        "请检查普通样品范围和验收差异，再运行 python -m tools.verify.acquisition.method_coverage --write"
    )
