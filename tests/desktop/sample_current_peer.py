"""Finite current-control transcript generator for desktop tests. Never opens USB."""

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.sample_current import parameters
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS


def experiment(tech="cp", **changes):
    fields = {k: FIELDS[k][1] for k in METHODS[tech][1]}
    fields.update(el="0.2", eh="0.4", dt=".05")
    if tech == "cp":
        fields.update(
            current="-.20", anodic=".16", cathTime="1", anTime=".5", lowT=".1", highT=".2", segments="2"
        )
    elif tech == "istep":
        fields.update(currents="0.12:1,-0.08:0.5", cycles="2")
    else:
        fields.update(current="-.4", final=".4", rate=".4")
    fields.update(changes)
    return dict(design(), name=tech, tech=tech, fields=fields, currentBasis="density")


def stop_before(wire, index):
    """Hold the next conversion for a manual stop without emitting an ADC prefix."""
    read = wire.read

    def gate(size):
        if getattr(wire, "streaming", False) and not wire.data and wire.index == index:
            wire.ready.set()
            wire.release.wait(0.01)
            return b""
        return read(size)

    wire.read = gate


def transcript(row, fault=None):
    replay = Replay(design(), None)
    plan, program, _ = sample_route.resolve(row)
    wire = replay.wire
    # Link firmware, ADC calibration, profile and six common baseline slots.
    del wire.events[15 + 6 * 3 :]
    wire.fault = fault
    coeff = [dict(channel=1, zero=0.0, gain=1.0, span=s) for s in (10.0, 2.5)]
    if program.get("auxiliaryVoltage") or program.get("controlCurrent"):
        coeff.append(dict(channel=2, span=10.0, zero=0.0, gain=1.0))
    v, _, _, wire.primary = parameters(plan, coeff, 1.0, replay.review(row, program))

    def request(pkt):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, b"")])

    def sample(volts, tag=None):
        adc = round((32768 + volts * 32768 / v.full_scale) * v.divider)
        head = bytes([tag]) + bytes(int(v.mode == 1)) if tag is not None else b""
        word = head + adc.to_bytes(max(2, v.mode), "little")
        if program.get("auxiliaryVoltage"):
            word += int((32768 + 256 + len(wire.words) % 5) * v.divider).to_bytes(
                max(2, v.mode), "little"
            )
        if program.get("controlCurrent"):
            delta = 4 if fault == "monitor-trip" and len(wire.words) == 4 else 1 - 2 * tag
            word += int((32768 + delta) * v.divider).to_bytes(max(2, v.mode), "little")
        return word

    for pkt, _ in plan.setup:
        request(pkt)
    request(wire.primary)
    wire.words = []
    if plan.method == "CP":
        for j in range(plan.segments):
            side = int(plan.first == "a") ^ (j % 2)
            sign = 1 if side else -1
            n = plan.counts[side] if plan.timed else 5
            for i in range(n):
                target = 0.11 if not plan.timed and i == n - 1 and fault != "hold-tag" else 0.04
                wire.words.append(sample(-target * sign * v.amplification, side))
            wire.words.extend([sample(sign * 0.25, 3 - side)] * plan.counts[side + 2])
        wire.words.append(b"\x63")
    else:
        wire.words = [sample(-0.025 * v.amplification)] * plan.timing.count

    if fault == "wrong-tag":
        wire.words[4] = bytes([1]) + wire.words[4][1:]
    if fault == "overvoltage":
        wire.words[4] = sample(-0.15 * v.amplification, 0 if plan.method == "CP" else None)
    if fault == "primary-trip":
        wire.words[4:] = [sample(-0.15, 0)[: v.primary.size]]
        read_word = wire.read

        def limited_read(size):
            if wire.index == 5 and not wire.data and getattr(wire, "streaming", False):
                raise AssertionError("越限电位后不能等待辅助输入")
            return read_word(size)

        wire.read = limited_read
    if fault == "terminal":
        wire.words[4] = b"\x63"
    if fault == "partial":
        wire.words[4:] = [wire.words[4][:2]]
    if fault == "hold-limit":
        wire.words[plan.counts[0]] = sample(1.5, 3)
    if fault == "split-stop":
        prefix, remaining = wire.words[4][:1], wire.words[4][1:]
        wire.words[4:] = [prefix]
        read = wire.read

        def split_read(size):
            if wire.index == 5 and not wire.data and getattr(wire, "streaming", False):
                wire.ready.set()
                wire.release.wait(0.04)
                return b""
            return read(size)

        wire.read = split_read
        wire.events.extend([(b"\x1b", remaining), (b"\x1b", ocpt_run.MARKER)])
    elif plan.method == "CPCR" or fault in (
        "stop",
        "wrong-tag",
        "overvoltage",
        "primary-trip",
        "monitor-trip",
        "terminal",
        "partial",
        "hold-limit",
    ):
        wire.events.extend([(b"\x1b", b""), (b"\x1b", ocpt_run.MARKER)])
    wire.finish_at = len(wire.events)
    for pkt, _ in plan.finish:
        request(pkt)
    if fault == "exit":
        wire.events[-1] = (b"invalid exit", b"")
    return replay
