"""The fault boundary travels with the recording, never with a valid curve point."""

from io import BytesIO

import numpy as np
import pytest

from tests.experiments.test_station import setup_row
from voltlab.acquisition.checks.current_ramp import ramp
from voltlab.acquisition.checks.galvanostatic import sequence
from voltlab.acquisition.current_stream import CurrentReceiver, drive_axis
from voltlab.acquisition.examples import current_trial
from voltlab.acquisition.framing import header, pack
from voltlab.acquisition.rx_capture import Capture, read
from voltlab.data import TraceName
from voltlab.experiments.station import resolve_drive
from voltlab.workflow.prefix import quality_notes, visible_name


def spec(plan):
    return plan.channel(dict(span=getattr(plan, "span", 10), channel=1, zero=0.0, gain=1.0))


def packet(channel, *codes):
    return b"".join(n.to_bytes(channel.size, "little") for n in codes)


def trial(key, **fields):
    row = setup_row(key)
    row["fields"].update(fields)
    return resolve_drive(row)


@pytest.mark.parametrize("key", ["istep", "cpcr"])
@pytest.mark.parametrize("trip", [False, True])
@pytest.mark.parametrize("dt", [0.0001, 0.00025, 0.0005, 0.1])
def test_preview_recording_has_intact_source_columns(key, trip, dt):
    plan = trial(key, dt=dt)
    data, title = current_trial(plan, trip=trip)
    ((name, (_, x, y, _)),) = read(BytesIO(data), title, TraceName)
    count = plan.count * 2 // 3 if trip else plan.count
    assert len(x) == len(y) == count and x[-1] == pytest.approx(count * plan.timing.interval)
    assert min(y) >= plan.low and max(y) <= plan.high
    assert name.metadata["来源"] == "合成自检" and name.metadata["设备结束"] == "没有设备确认"
    assert all(len(c) == count for c in name.source.values())
    assert name.source["设定电流 / mA"][-1] == pytest.approx(
        -1 if key == "istep" else 1 + count / plan.count
    )
    if trip:
        marker = name.metadata["越限读数"]
        assert marker["序号"] == count + 1 and marker["电位 / V vs. Ref."] > plan.high
        assert "越限" in next(quality_notes(name))
        early = visible_name(name, count - 1)
        assert "越限读数" not in early.metadata and not list(quality_notes(early))
    else:
        assert name.metadata["接收状态"] == "收齐预期字节" and not list(quality_notes(name))


@pytest.mark.parametrize("side", ["high", "low"])
@pytest.mark.parametrize("method", ["cpcr", "istep"])
def test_fast_mode_every_byte_split_does_not_publish_the_trip_or_its_tail(method, side):
    p = ramp(-1, 1, 2, 100) if method == "cpcr" else sequence([(1, 1), (-1, 2)], 100, 2)
    ch = spec(p)
    assert ch.mode == 1
    bad = 0 if side == "high" else 65535
    data = packet(ch, 32768, 32769, bad, 32768, 32769)
    for cut in range(len(data) + 1):
        calls = []
        rec = CurrentReceiver(ch, drive_axis(p), notify=calls.append)
        points = rec.feed(data[:cut])
        if not rec.trip:
            points += rec.feed(data[cut:])
        assert [q.index for q in points] == [1, 2]
        assert rec.count == 2 and rec.offset == 2 * ch.size
        assert calls == [rec.trip] and rec.trip.raw == bad and rec.trip.side == side
        assert rec.close() == "limit"
        with pytest.raises(RuntimeError):
            rec.feed(b"")
        assert len(calls) == 1


@pytest.mark.parametrize("method", ["cpcr", "istep"])
def test_a_few_counts_beyond_the_threshold_do_not_round_to_an_in_window_voltage(method):
    p = trial(method)
    ch = spec(p)
    assert ch.size == 4
    target = int((32768 - p.high * 32768 * ch.amplification / ch.full_scale) * ch.divider) - 4
    raw = packet(ch, target)
    # The native accumulator loses the low bits when converted to binary32.
    assert ch.sample(raw, 1, 0).values[0] <= p.high
    rec = CurrentReceiver(ch, drive_axis(p))
    assert not rec.feed(raw) and rec.trip.raw == target and rec.trip.potential > p.high


def test_sloped_terminal_reading_is_kept_once_only_if_in_window():
    p = ramp(0, 1, 1, 100000)
    ch = spec(p)
    center = 32768 * ch.divider
    rec = CurrentReceiver(ch, drive_axis(p))
    raw = packet(ch, center) * p.count
    assert len(rec.feed(raw)) == p.count and rec.close() == "payload"
    assert len(p.decode(raw, dict(span=p.span, channel=1, zero=0.0, gain=1.0)).points) == p.count - 1
    rec = CurrentReceiver(ch, drive_axis(p))
    assert len(rec.feed(raw[: -ch.size] + packet(ch, 0))) == p.count - 1
    assert rec.state == "limit" and rec.trip.index == p.count


def test_steps_remain_aligned_when_the_first_entry_is_skipped():
    p = sequence([(9, 0), (2, 2), (-3, 1)], 1000, 2)
    ch = spec(p)
    axis = drive_axis(p)
    raw = packet(ch, 32768 * ch.divider) * p.count
    data = header(ch, axis, "external") + pack(raw[:1]) + pack(raw[1:])
    ((name, _),) = read(BytesIO(data), "test", TraceName)
    np.testing.assert_array_equal(name.source["阶跃序号"], [2, 2, 3] * 2)
    np.testing.assert_array_equal(name.source["循环序号"], [1] * 3 + [2] * 3)
    np.testing.assert_array_equal(name.source["设定电流 / mA"], [2, 2, -3] * 2)
    for change in [
        dict(cycles=3),
        dict(steps=[[1, 3, True]]),
        dict(low=True),
        dict(high=float("nan")),
        dict(steps=[[2, 1, 1], [2, 2, 1]]),
        dict(bad=0),
    ]:
        with pytest.raises(ValueError):
            Capture(BytesIO(header(ch, {**axis, **change}, "external")), "test")


def test_partial_excess_and_malformed_accumulator_fail_separately():
    p = trial("cpcr", dt=0.001)
    ch = spec(p)
    nominal = packet(ch, 32768 * ch.divider)
    for raw, why in [
        (nominal * 2 + nominal[:1], "partial"),
        (nominal * p.count + nominal, "excess"),
        (nominal * 2 + packet(ch, 65535 * ch.divider + 1), "invalid"),
    ]:
        rec = CurrentReceiver(ch, drive_axis(p))
        points = rec.feed(raw)
        assert rec.close() == why and not rec.trip
        assert len(points) == (p.count if why == "excess" else 2)
