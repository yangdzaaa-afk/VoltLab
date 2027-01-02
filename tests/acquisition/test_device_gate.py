"""Windows serial ownership and explicit recovery, using only temporary files."""

import os
import subprocess
import sys

import pytest

from voltlab.acquisition import device_gate as gate

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows port lease")
PORT = "COM3"


@pytest.fixture(autouse=True)
def state_path(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    return gate.folder() / ("port-" + PORT + ".state")


@pytest.mark.parametrize("port", ["COM1", "COM3", "COM9", "COM10", "COM255"])
def test_state_path_is_a_file_name_not_a_dos_device_alias(port):
    name = gate._path(port).name
    assert name == f"port-{port}.state"


def test_previous_unconfirmed_exit_is_not_lost_by_name_change(monkeypatch, tmp_path, state_path):
    # Windows configurations differ in whether a legacy DOS basename can be
    # created on disk. Model an actual existing file using a normal name.
    legacy = tmp_path / "old-state"
    legacy.write_bytes(b"1")
    assert str(gate._legacy(state_path, PORT)).startswith("\\\\?\\")
    monkeypatch.setattr(gate, "_legacy", lambda *args: legacy)
    assert not state_path.exists() and gate.blocked(PORT)
    with pytest.raises(OSError, match="退出未确认"), gate.hold(PORT, {}):
        pytest.fail("legacy device state ignored")
    assert gate.blocked(PORT)
    with gate.hold(PORT, {"closed": True, "exit_sequence": "sent"}, recover=True):
        pass
    assert not gate.blocked(PORT)
    assert state_path.read_bytes() == b"0" and legacy.read_bytes() == b"1"
    with pytest.raises(OSError, match="未打开串口"), gate.hold(PORT, {}, recover=True):
        pytest.fail("old marker overrode the successful recovery")
    assert state_path.read_bytes() == b"0" and legacy.read_bytes() == b"1"


def test_recovery_rechecks_under_lock_after_another_window_finishes(state_path):
    with gate.hold(PORT, dict(closed=True, exit_sequence="pending")):
        pass
    assert gate.blocked(PORT)  # Both windows saw the pending shutdown.
    with gate.hold(PORT, dict(closed=True, exit_sequence="sent"), recover=True):
        pass
    with pytest.raises(OSError, match="未打开串口"), gate.hold(PORT, {}, recover=True):
        pytest.fail("a stale request obtained a second recovery lease")
    assert state_path.read_bytes() == b"0"


@pytest.mark.parametrize("marker", [b"", b"0", b"?", b"11"])
def test_recovery_requires_a_pending_marker(state_path, marker):
    state_path.parent.mkdir(parents=True)
    state_path.write_bytes(marker)
    with pytest.raises(OSError, match="未打开串口"), gate.hold(PORT, {}, recover=True):
        pytest.fail("no confirmed pending state")
    assert state_path.read_bytes() == marker
    if marker not in (b"", b"0"):
        assert gate.blocked(PORT)


def test_success_releases_and_concurrent_open_is_rejected(state_path):
    trace = {}
    assert not gate.blocked(PORT) and not state_path.exists()
    with gate.hold(PORT, trace):
        assert gate.blocked(PORT)
        for recover in (False, True):
            with pytest.raises(OSError, match="正在使用"), gate.hold(PORT, {}, recover=recover):
                pytest.fail("second lease opened")
        trace.update(exit_sequence="sent", closed=True)
    assert not gate.blocked(PORT) and state_path.read_bytes() == b"0"


def test_failed_exit_blocks_other_runs_until_successful_recovery(state_path):
    trace = dict(exit_sequence="pending", closed=True)
    with gate.hold(PORT, trace):
        pass
    assert gate.blocked(PORT) and state_path.read_bytes() == b"1"
    with pytest.raises(OSError, match="退出未确认"), gate.hold(PORT, {}):
        pytest.fail("stale lease opened")
    with gate.hold(PORT, {"closed": True}, recover=True):
        pass
    assert gate.blocked(PORT)
    with gate.hold(PORT, {"closed": True, "exit_sequence": "sent"}, recover=True):
        pass
    assert not gate.blocked(PORT)


def test_host_process_exit_leaves_hardware_lease_on_disk(state_path):
    cmd = (
        "import os; from voltlab.acquisition import device_gate as gate; "
        f"lease=gate.hold({PORT!r},{{}}); lease.__enter__(); os._exit(91)"
    )
    env = os.environ.copy()
    result = subprocess.run([sys.executable, "-c", cmd], env=env, timeout=15)
    assert result.returncode == 91 and state_path.read_bytes() == b"1" and gate.blocked(PORT)
    with gate.hold(PORT, {"closed": True, "exit_sequence": "sent"}, recover=True):
        pass
    assert not gate.blocked(PORT)


def test_unsuccessful_idle_attempt_keeps_the_earlier_incident(state_path):
    with gate.hold(PORT, dict(closed=True, exit_sequence="pending")):
        pass
    os.utime(state_path, (1000000000, 1000000000))
    prior = state_path.stat().st_mtime_ns
    with pytest.raises(OSError, match="simulated"), gate.hold(PORT, dict(closed=True), recover=True):
        raise OSError("simulated failure before firmware query")
    assert gate.blocked(PORT) and state_path.read_bytes() == b"1"
    assert state_path.stat().st_mtime_ns == prior
    with gate.hold(PORT, dict(closed=True, exit_sequence="sent"), recover=True):
        pass
    assert not gate.blocked(PORT)


def test_reconnect_is_bound_to_one_incident_and_requires_verified_release(state_path):
    trace = dict(closed=True, exit_sequence="pending")
    with gate.hold(PORT, trace):
        assert gate.pending_reconnect(PORT) is None
    lease = gate.pending_reconnect(PORT)
    assert lease and lease.port == PORT
    when = state_path.stat().st_mtime_ns
    incomplete = dict(closed=True, exit_sequence="sent")
    with gate.hold(PORT, incomplete, recover=lease):
        assert gate.pending_reconnect(PORT) is None
    assert gate.blocked(PORT) and gate.pending_reconnect(PORT) is None
    assert state_path.stat().st_mtime_ns == when
    with pytest.raises(OSError, match="未打开串口"), gate.hold(PORT, {}, recover=lease):
        pytest.fail("a second blind reconnect is not permitted")
    with gate.hold(PORT, incomplete, recover=True):
        pass
    assert not gate.blocked(PORT)
    with gate.hold(PORT, trace):
        pass
    now = state_path.stat().st_mtime_ns
    if now == when:  # Filesystems can have coarse mtime resolution.
        os.utime(state_path, ns=(now, now + 2_000_000_000))
    current = gate.pending_reconnect(PORT)
    assert current and current != lease
    with pytest.raises(OSError, match="未打开串口"), gate.hold(PORT, {}, recover=lease):
        pytest.fail("previous incident")
    with gate.hold(PORT, dict(incomplete, idle_verified=True), recover=current):
        pass
    assert not gate.blocked(PORT)


def test_reconnect_exception_after_verification_keeps_lock():
    with gate.hold(PORT, dict(closed=True, exit_sequence="pending")):
        pass
    token = gate.pending_reconnect(PORT)
    assert token
    with (
        pytest.raises(OSError, match="close failed"),
        gate.hold(PORT, dict(exit_sequence="sent", closed=True, idle_verified=True), recover=token),
    ):
        raise OSError("close failed")
    assert gate.blocked(PORT) and not gate.pending_reconnect(PORT)
