"""Mode-5 display compaction must never discard the raw replay column."""

import pytest

from tools.verify.acquisition.it_history import replay_record, retained
from voltlab.acquisition.decoders.adc import Channel, single


def fixture(n):
    spec = Channel(
        "i-t",
        5,
        n,
        10.0,
        0.0,
        1.0,
        single(9.8),
        1.0,
        sensitivity=single(0.0001),
        positive="anodic",
        divider=489999,
    )
    raw = b"".join(((32760 + i % 30) * 489999 + i).to_bytes(5, "little") for i in range(n))
    return spec, raw


def test_buffer_limit_affects_history_only():
    spec, raw = fixture(12)
    y, _, charge = retained(spec, raw, 256000)
    small, group, final = retained(spec, raw, 4)
    assert group == 4 and charge == final
    # 4 raw points -> 2 rows. At 8 points keep the later member from
    # each pair again. Only the last mean uses four conversions.
    tail = 0.0
    for value in y[8:]:
        tail = single(tail + value)
    assert small == (y[3], single(single(y[6] + y[7]) / 2), single(tail / 4))
    assert replay_record(spec, raw) == 12


def test_replay_raw_codes_cross_sixty_thousand_and_reopen_prefix():
    spec, raw = fixture(60002)
    assert int.from_bytes(raw[:5], "little") > 2**32
    assert replay_record(spec, raw[:-5], interrupted=True) == 60001
    with pytest.raises(ValueError):
        replay_record(spec, raw[:-1], interrupted=True)
    with pytest.raises(ValueError):
        retained(spec, raw, 15)


def test_dead_writer_retains_only_committed_mode5_words(tmp_path):
    import subprocess
    import sys
    from hashlib import sha256

    from voltlab.workflow import sessions

    child = """
import os
import sys
from pathlib import Path

import numpy as np

from tests.acquisition.test_it_history import fixture
from voltlab.data import TraceName
from voltlab.workflow.sessions import Recorder
from voltlab.workflow.storage.channels import describe_items, encode, iter_blocks, write_chunks

spec,raw=fixture(86400)
name=TraceName('synthetic mode 5 recovery')
name.technique='i-t'
code=np.asarray([int.from_bytes(raw[i:i+5],'little') for i in range(0,len(raw),5)],dtype=float)
current,charge=np.empty((2,len(code)))
q=0.
for i in range(len(code)):
    p=spec.sample(raw[5*i:5*i+5],i+1,q)
    q=p.charge
    current[i],charge[i]=p.value,q
name.source={'raw':code,'charge':charge}
items=[(name,('t',np.arange(1,86401,dtype=float),current,None))]
meta=describe_items(items)
rec=Recorder(Path(sys.argv[1]),meta,encode({'mode':'raw'}),'replay')
rec.write(iter_blocks(items,[0],[60001]))
rec.db.execute('pragma cache_size=10')
rec.db.execute('begin immediate')
write_chunks(rec.db,meta,rec.counts,iter_blocks(items,[60001],[86400]))
os._exit(77)
"""
    path = tmp_path / "mode5.vlt"
    process = subprocess.run([sys.executable, "-X", "utf8", "-c", child, str(path)], timeout=35)
    assert process.returncode == 77
    journal = tmp_path / "mode5.vlt-journal"

    def digests():
        return [sha256(p.read_bytes()).digest() for p in (path, journal)]

    before = digests()
    items, _, state = sessions.load(path)
    assert state == "incomplete" and before == digests()
    ((name, (_, x, current, _)),) = items
    assert len(x) == 60001 and x[-1] == 60001 and name.metadata["计划点数"] == 86400
    spec, raw = fixture(60001)
    assert b"".join(int(i).to_bytes(5, "little") for i in name.source["raw"]) == raw
    expected, _, q = retained(spec, raw, 256000)
    assert tuple(current) == expected and name.source["charge"][-1] == q


def test_original_binary32_timer_can_stop_before_the_wire_count():
    from tools.verify.acquisition.we1_range_native import timer_boundary

    n, axis = timer_boundary(66_000, 12)
    assert n == 65_971
    assert axis[n - 1] == 792.00537109375
    assert axis[n - 1] <= 792.006 < axis[n]
    assert axis[65_999] == 792.35406494140625
    assert timer_boundary(86_400, 1000)[0] == 86_400
    # Downward drift: no early exit in the captured raw data. Never
    # extrapolate a missing reading after the real device stopped.
    assert timer_boundary(216_000, 400)[0] == 216_001
