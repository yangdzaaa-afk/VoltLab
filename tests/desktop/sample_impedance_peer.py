"""Independent finite transcripts for IMP/IMPE/IMPT editor and transport checks."""

import struct
from dataclasses import replace

from tests.acquisition.test_frequency import waveform
from tests.acquisition.test_spectral import point
from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition.checks import fixed_phase, imp_range, impt_clock, lockin, spectral
from voltlab.acquisition.checks.common import CHECK
from voltlab.acquisition.ocpt_run import _packet
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS

ROWS = [dict(channel=c, span=s, zero=0.0, gain=1.0) for c in (1, 2) for s in (10.0, 2.5)]


def experiment(tech="eis", **changes):
    f = {k: FIELDS[k][1] for k in METHODS[tech][1]}
    f.update(ei="0.37", qt="0")
    if tech == "eis":
        f.update(high="1000", low="100", ppd="5")
    else:
        f.update(freq="2361")
        if tech == "impt":
            f.update(zdt="2", duration="4")
        else:
            f.update(ef="0.41", si="10")
    f.update(changes)
    return dict(design(), tech=tech, fields=f, name=tech)


def _high_gain(raw, divider):
    # Raise only the current ADC channel from 0.5 V to 8.4 V.
    # This is an in-scale reading at 10 µA/V, not a current trip.
    result = bytearray(raw)
    zero = divider * 32768
    for i in range(0, len(raw), 6):
        y = int.from_bytes(raw[i : i + 3], "little")
        result[i : i + 3] = round(zero + (y - zero) * 16.8).to_bytes(3, "little")
    return bytes(result)


def _phase_sample(tone, code, resistance):
    # Ideal dual integrator; known independent voltage/current ratio.
    amps = min(0.35, 0.005 / resistance * 10**code)

    def quarters(volts):
        total = tone.divider * tone.cycles * (tone.n // 4)
        return b"".join(
            round((32768 + x * 32768 / 10) * total).to_bytes(6, "little")
            for x in (volts, volts, -volts, -volts)
        )

    return quarters(-amps) + quarters(amps * 10 ** (-code) * resistance * 100) + bytes([130, 126])


def fixed_pilot(rx, level):
    delta = round(level * 32768 / rx.span)
    return struct.pack("<HHI", 32768 + delta, 32768 - delta, 32768 * rx.n)


def fixed_point(plan, i):
    import numpy as np

    from voltlab.acquisition.decoders.fft_adc import target

    rx = plan.receiver
    center = target(plan.method, rx.n, rx.frequency, rx.period)[0]
    phase = 2 * np.pi * center * np.arange(rx.n) / rx.n
    current = -0.12 * np.sin(phase - 0.005 * i)
    voltage = 0.005 * plan.ac.gain * np.sin(phase)
    signal = (
        np.column_stack([current, voltage]).ravel()
        if rx.interleaved
        else np.concatenate((current, voltage))
    )
    counts = np.rint((32768 + signal * 32768 / rx.span) * rx.divider).astype("<u4")
    return fixed_pilot(rx, 0.22) + counts.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()


def transcript(row, fault=None, *, clock=None, window_ms=1250):
    peer = Replay(design(), None)
    wire = peer.wire
    del wire.events[33:]
    wire.primary = None
    p, program, _ = sample_route.resolve(row)
    sweep = p.method == "IMP"
    auto = sweep and p.automatic
    timed = p.method == "IMPT"
    phase = not sweep and p.phase is not None
    at = (24 if p.low < 100 else 21) if sweep else 21 if phase else 19

    def tx(pkt, reply=b""):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

    n = 0
    final_code = p.range_code
    setup = p.setup(1.0)
    wire.quiet_fault = fault
    for j, (pkt, _) in enumerate(setup):
        if j == at:
            tx(bytes.fromhex("02000000"))
        if pkt == CHECK:
            v = 0.65 if fault == "startup" else p.mv / 1000
            tx(pkt, round((32768 - v * 32768 / 10) * 50000).to_bytes(4, "little"))
            if fault == "startup":
                break
        elif pkt == lockin.WAVE_QUERY:
            from tests.desktop.sample_sine_peer import calibration

            record = calibration(wire, fault != "calibration")
            if fault == "calibration":
                break
            band = lockin.excitation(p.amplitude_mv).band
            target = lockin.waveform(
                p.amplitude_mv, record["dac"][band - 2]["factor"] if band != 1 else None, fixed=phase
            )
            key = target.drive.identifier
            tx(pkt, key.to_bytes(2, "little"))
            for header, body in target.tables:
                tx(header)
                wire.events.append((body, b"\x00"))
            after = key + 1 if fault == "wave_id" else key
            tx(pkt, after.to_bytes(2, "little"))
            if fault == "wave_id":
                break
        else:
            tx(pkt)
        if j == at and float(row["fields"]["qt"]):
            tx(setup[9][0])
            tx(setup[10][0])
            tx(_packet(5, 32768, 0))
            tx(pkt[:-2] + bytes((5, 0)))
    if fault not in ("startup", "calibration", "wave_id"):
        spec = p.from_adc(ROWS, external=True) if sweep else None
        resistance = 1e6 if fault == "phase_sync" else 1000
        last_code = 3
        if auto and p.tones[0].integrated:
            first = p.tones[0]
            # The long receiver uses a wider threshold than the short one.
            # Two weak probes precede a third with a useful span.
            probes = (3, 4, 5) if first.n == lockin.LONG and fault != "phase_trip" else (3,)
            for gain in probes:
                scout = _phase_sample(first, gain, resistance)
                if fault == "phase_trip":
                    scout = scout[:-2] + bytes((150, 100))
                elif gain == 5:
                    scout = scout[:-2] + bytes((133, 123))
                for pkt, _ in imp_range.probe_steps(p, gain, 1.0):
                    tx(pkt, scout if pkt[0] == 53 else b"")
        elif auto:
            probes = [(3, 65), (4, 3277), (3, 65)] if fault == "pilot_fall" else [(3, 655)]
            if p.tones[0].high:
                probes = [(3, 1500)]  # 2.5 V ADC span, well above the initial gain-up threshold
            for code, delta in probes:
                for pkt, _ in imp_range.probe_steps(p, code, 1.0):
                    pilot = struct.pack("<HHI", 32768 + delta, 32768 - delta, 32768 * p.tones[0].n)
                    tx(pkt, pilot if pkt[0] in (99, 100) else b"")
            initial = replace(spec, code=code)
            scout = waveform(initial, 1)
            tx(p.tones[0].request(p.amplitude_mv), scout)
            prior = initial.sample(scout, 1)[0]
        if timed:
            timer = impt_clock.Clock(p.spacing_ms, p.duration_ms, **p.clock_options)
            if clock is not None:
                previous_read = wire.read

                def timed_read(size):
                    data = previous_read(size)
                    if len(data) == p.receiver.size - (0 if phase else spectral.PILOT_SIZE):
                        clock[0] += window_ms / 1000
                    return data

                wire.read = timed_read
        level = p.range_code
        extra = 0
        for i, x in enumerate(p.positions()):
            if fault == "phase_trip":
                break
            if phase:
                tone = p.phase.clock(level)
                for pkt, _ in fixed_phase.prefix(p, i, x, 1.0):
                    tx(pkt)
                if not i and fault == "phase_rise":
                    while level < 8:
                        code = level if p.automatic else p.range_code
                        retry = _phase_sample(tone, code, 1000)
                        for pkt, _ in fixed_phase.integrate(p, x, 1.0, tone, code):
                            tx(pkt, retry if pkt[0] == 53 else b"")
                        level += 1
                        extra += 1
                code = level if p.automatic else p.range_code
                block = _phase_sample(tone, code, 1000)[:-2] + bytes((136, 120))
                cmds = fixed_phase.integrate(p, x, 1.0, tone, code)
            elif auto and p.tones[i].integrated:
                tone = p.clock(i, last_code)
                code = 8 if resistance > 1000 else 5
                block = _phase_sample(tone, code, resistance)
                cmds = p.steps(i, x, 1.0, code=code, prior=last_code)
                last_code = code
            elif sweep:
                code = imp_range.next_code(prior) if auto else None
                if auto and not p.tones[i].interleaved:
                    # The synthetic resistor gives about 1 kΩ on both split FFT receivers.
                    code = 4
                if auto and fault == "pilot_fall":
                    code = 3
                repeat_at = 5 if fault == "band_retry" else 2
                if auto and fault in ("range_retry", "range_stop", "band_retry") and i >= repeat_at:
                    if i == repeat_at:
                        assert code == 5
                        retry = _high_gain(waveform(replace(spec, code=5), i + 1), p.tones[i].divider)
                        for pkt, _ in p.steps(i, x, 1.0, code=5):
                            tx(pkt, retry if pkt[0] == 100 else b"")
                        if fault == "range_stop":
                            n += 1
                            break
                    code = 4
                actual = replace(spec, code=code) if auto else spec.selected(i + 1)
                # Preserve the requested cycle count on integrated windows.
                # For high-gain FFT use the same in-scale ADC signal at every
                # sensitivity instead of overflowing a fictitious 1 kΩ load.
                seed = actual
                if not auto and actual.code != 4 and not actual.tone(i + 1).integrated:
                    seed = replace(actual, code=4, manual_codes=())
                block = waveform(seed, i + 1)
                if auto:
                    prior = actual.sample(block, i + 1)[0]
                    last_code = code
                cmds = p.steps(i, x, 1.0, code=code, retry=fault == "band_retry" and i == repeat_at)
            elif not spectral.fft_clock.supported(p.frequency):
                prior_code = final_code
                if i and p.method == "IMPE":
                    tx(next(p.steps(i, x, 1.0))[0])
                # Synthetic gain tracks deliberately include two changes
                # before the first point, then a fall without an immediate rebound.
                shifts = {0: [0.01, 0.01], 1: [0.6], 2: [0.01]} if fault == "fixed_track" else {}
                for level in shifts.get(i, ()):
                    for pkt, _ in p.pilot_steps(x, 1.0, prior_code):
                        tx(pkt, fixed_pilot(p.receiver, level) if pkt[0] in (99, 100) else b"")
                    prior_code += 1 if level < 0.2 else -1
                final_code = prior_code
                selected = replace(p, range_code=final_code)
                block = fixed_point(selected, i)
                if i == 1 and fault == "fixed_track":
                    block = fixed_pilot(p.receiver, 0.01) + block[8:]
                cmds = selected.steps(0, x, 1.0)
            else:
                adjusted = replace(p, range_code=3) if fault == "shift" and i >= 2 else p
                # A constant ADC pattern on the most sensitive inputs avoids
                # synthesizing an out-of-scale current from a fixed resistor.
                source = replace(adjusted, range_code=4) if adjusted.range_code >= 7 else adjusted
                block = (
                    fixed_point(source, i)
                    if timed and p.paged
                    else point(source, angle=0.005 * i, external=True)
                )
                if fault == "shift" and i == 2:
                    # CHI 21.02 repeats the pilot only. This window is not counted twice.
                    for pkt, _ in p.steps(i, x, 1.0):
                        if pkt[0] == 99:
                            tx(pkt, struct.pack("<HHI", 32768 + 7373, 32768 - 7373, 32768 * spectral.N))
                            break
                        tx(pkt)
                    cmds = adjusted.steps(0, x, 1.0)
                else:
                    cmds = adjusted.steps(i, x, 1.0)
            n += 1
            for pkt, _ in cmds:
                data = b""
                if pkt[0] in (53, 99, 100):
                    flag = 28 if pkt[0] == 99 else 20
                    data = (
                        block
                        if sweep or phase
                        else block[:8]
                        if pkt[flag : flag + 2] == bytes(2)
                        else block[8:]
                    )
                    if n == 3 and fault == "phase_spike" and pkt[0] == 53:
                        data = data[:-2] + bytes([153, 127])
                    if n == 3 and fault == "raw" and len(data) > 8:
                        data = b"\xff" * len(data)
                    if n == 3 and fault == "short" and len(data) > 8:
                        data = data[:-1]
                tx(pkt, data)
            if n == {
                "phase_first": 1,
                "phase_second": 2,
                "phase_wait": 4,
                "phase_delayed": 4,
                "phase_echo_mismatch": 4,
                "phase_missing": 4,
                "phase_extra": 4,
            }.get(fault):
                from voltlab.acquisition.trailer import MARKER

                assert pkt[:2] == bytes([53, 0]) and len(data) == 50
                wire.events[-1] = (pkt, b"")
                waiting = len(wire.events)
                tail = {"phase_missing": MARKER[:-1], "phase_extra": b"x" + MARKER}.get(fault, MARKER)
                wire.events.extend([(b"\x1b", b""), (b"\x1b", tail)])
                transmit = wire.write

                def mark_waiting(body):
                    result = transmit(body)
                    if wire.at == waiting:
                        wire.ready.set()
                    return result

                wire.write = mark_waiting
                break
            if auto and p.tones[i].integrated and tone.frequency < p.low:
                break
            if n == 3 and fault in ("raw", "short", "stop", "phase_spike"):
                break
            if timed:
                timer.feed((n + extra) * window_ms)
                if timer.ended:
                    break
    wire.finish_at = len(wire.events)
    if program.get("currentBias"):
        # Independent exchange. Alternate a known 10 V residual and its
        # inverse on the manual 100 µA/V input. Neutral auto-range trials.
        events = wire.events
        wire.events = []
        mux = False
        index = 0
        count = 0
        line = 8333 if row["fields"]["lineHz"] == "60" else 9999
        first = program["firstBiasPoint"]
        if auto and first > 1:
            # Scout pilots select the gain before the first frequency.
            first += len(probes)
        for pkt, reply in events:
            if len(pkt) >= 4 and pkt[0] not in (0x55, 0xAA):
                if mux and pkt[0] in ((53, 99, 100) if sweep or phase else (38, 6, 116)):
                    index += 1
                    if index >= first:
                        count += 1
                        nonzero = not p.automatic and not sweep and p.range_code == 4 and phase
                        delta = (256 if count % 2 else -256) if nonzero else 0
                        if count == 3 and fault == "dc_trip":
                            delta = 32700
                        # Insert before the two echo bytes belonging to this command.
                        echoes = wire.events[-2:]
                        del wire.events[-2:]
                        tx(_packet(7, 0, line), ((32768 + delta) * line).to_bytes(4, "little"))
                        if count == 3 and fault in ("dc_stop", "dc_trip"):
                            n = 2
                            break
                        tx(_packet(11, 32518 if delta > 0 else 32768))
                        wire.events.extend(echoes)
                mux = pkt[0] == 123
            wire.events.append((pkt, reply))
        wire.finish_at = len(wire.events)
    for pkt, _ in p.finish(n):
        tx(pkt)
    if fault in ("phase_delayed", "phase_echo_mismatch"):
        # The extra E0s accompany the new echo, not the earlier stop marker.
        count = 5 if fault == "phase_delayed" else 4
        assert wire.events[wire.finish_at] == (b"\x55", b"\x55")
        wire.events[wire.finish_at] = (b"\x55", b"\xe0" * count + b"\x55")
    if float(row["fields"]["qt"]):
        write = wire.write
        tail = p.finish(0)

        def quiet_write(pkt):
            if wire.in_quiet and pkt == tail[0][0]:
                # Impedance exits with slot 11 before opening the cell.
                # Bypass the unstarted windows and insist on finish(0).
                del wire.events[wire.at :]
                wire.in_quiet = False
                wire.events.append((tail[0][0], b""))
                for packet, _ in tail[1:]:
                    tx(packet)
            return write(pkt)

        wire.write = quiet_write
    if fault in ("stop", "range_stop", "dc_stop"):
        read = wire.read

        def pause(size):
            if wire.at == wire.finish_at and (size == 4 if fault == "dc_stop" else size >= 50):
                wire.ready.set()
                assert wire.release.wait(6)
            return read(size)

        wire.read = pause
    if fault == "exit":
        wire.events[-1] = (b"invalid exit", b"")
    return peer
