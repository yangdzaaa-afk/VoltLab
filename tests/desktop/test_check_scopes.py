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
    ],
)
def test_invalid_invocation_does_not_fall_back_to_another_suite(args, monkeypatch):
    monkeypatch.setattr(check, "check", lambda *a: pytest.fail("unexpected suite"))
    with pytest.raises(SystemExit) as fail:
        check.main(args)
    assert fail.value.code == 2
