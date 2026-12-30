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
    return gate.folder() / (PORT + ".state")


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
