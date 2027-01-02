"""Compare external variable-width SSF to the native host. Memory only."""

import sys
from pathlib import Path
from types import SimpleNamespace

from voltlab.acquisition.checks import quiet
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_route
from voltlab.experiments.step_values import steps

from .daily_native import forbid_serial
from .dummy import ECHO, OBJ, X, Y
from .sample_quiet import WithQuiet
from .sweep_step import Host


class External(WithQuiet, Host):
    abort = False
    skip_probe = False

    def __init__(self, exe):
        super().__init__(exe)
        # Pure display operation while plotting the buffered 16-bit series.
        self.stub(0xAD216D, 1)
        self.load(0x749FD0, 0x74C9F0)
        # Native dual SSF uses the second half of the 131072-point Y buffer.
        self.map_pages(Y + 2 * 131072, Y + 2 * 131072 + 4 * 4000)

    def settings_boundary(self):
        super().settings_boundary()
        # 0x6cf80f copies control 1062 to form +0x40. The UI moves it
        # through +0x800678 to run object +0x19b4 (0x4e49db, 0x4e64e9).
        self.put(OBJ + 0x19B4, int(self.plan.auxiliary))
        if self.plan.auxiliary:
            self.floats({0x1824: self.second["zero"], 0x182C: self.second["gain"]})


def compare(host, row, *, measurements=None, calibration=None, second=None):
    from voltlab.experiments.native_program import adc
    from voltlab.experiments.operating_plan import compile_operating_plan

    audit = compile_operating_plan(row)
    scan = adc(audit["operationalPlan"])
    if scan.deferred:
        assert measurements is None
        program = dict(
            points=scan.timing.count,
            interval=scan.timing.interval,
            quietSeconds=float(row["fields"]["qt"]),
        )
    else:
        scan, program, audit = sample_route.resolve(row)
    fields = audit["operationalPlan"]["fields"]
    count = program["points"]
    assert count <= 4000
    host.seconds = program.get("quietSeconds", 0)
    plan = SimpleNamespace(
        method="SSF",
        auxiliary=fields.get("aux") == "on",
        sensitivity=single(float(fields["sens"])),
        range_code=scan.code,
        interval=program["interval"],
        count=count,
        mv=float(fields["ei"]) * 1000,
        increment=int(float(fields["si"])),
        sample_ms=float(fields["dt"]) * 1000,
        pairs=[
            (a * 1000, b * 1000, c, d * 1000, e * 1000)
            for a, b, c, d, e in steps(fields["sequence"], 5, 6)
        ],
        request=scan.request,
    )
    coeff = calibration or dict(channel=1, span=10.0, zero=single(0.001), gain=single(0.995))
    if plan.auxiliary and second is None:
        if measurements is not None:
            raise ValueError("回放 SSF 双路原码需要第二通道原始标定")
        second = dict(channel=2, span=10.0, zero=single(0.008), gain=single(0.994))
    host.second = second
    spec = (
        scan.decoder(coeff)
        if scan.deferred
        else sample_route.channel(scan, audit, coeff, auxiliary=second)
    )
    if measurements is None:
        measurements = []
        for i in range(count):
            frame, _ = spec.at(i)
            measurements.append(
                b"".join(
                    ((32730 + (i + 7 * j) % 84) * frame.divider + (i + j) % frame.divider).to_bytes(
                        width, "little"
                    )
                    for j, width in enumerate(frame.widths)
                )
            )
    assert len(measurements) == count
    check = round((32768 + (coeff["zero"] - coeff["gain"] * single(plan.mv / 1000)) * 32768 / 10) * 50000)
    host.replay(
        plan,
        internal=False,
        raw=b"".join(
            measurements[i] for i in sorted(range(count), key=lambda j: spec.at(j)[0].mode == 1)
        ),
        check=check.to_bytes(4, "little"),
        zero=coeff["zero"],
        gain=coeff["gain"],
        partial=False,
    )
    assert not host.halted and host.cursor == len(host.rx) and host.get(OBJ + 0x1340) == count
    assert bool(host.codes) == bool(host.seconds)
    assert [quiet.current(code, spec) for code in host.codes] == host.current
    setup = sample_route.external_setup(scan, "SSF")
    expected = []
    for i, item in enumerate(setup):
        expected.append(item)
        if i and setup[i - 1][0] == quiet.AUX_ZERO:
            expected.extend((quiet.CURRENT, 0) for _ in host.codes)
    # In 21.02 only, a deferred hold uses the slot index directly as
    # the time-table index. Do not use this host delay to drive hardware.
    sleeps = []
    for slot in scan.deferred:
        a, b, rate, _, _ = plan.pairs[(slot - 1) // 2]
        if slot % 2:
            span = abs(single(single(a / 1000) - single(b / 1000)))
            sleeps.append(int(span / single(rate / 1000) * 1000))
        else:
            assert slot <= 6
            ms = plan.pairs[slot - 1][4] if slot <= len(plan.pairs) else 0
            sleeps.append(int(single(ms / 1000) * 1000))
    assert [ms for j, ms in host.waits if j == len(expected) + 1] == sleeps
    expected.extend(((scan.request, sum(sleeps)), *scan.finish))
    assert [(ECHO + p, ECHO) for p, _ in expected] == host.records
    assert host.tx == b"".join(ECHO + p for p, _ in expected)
    assert [sum(ms for j, ms in host.waits if j == i + 1) for i in range(len(expected))] == [
        ms + int(i + 1 < len(expected) and expected[i + 1][0] == quiet.CURRENT)
        for i, (_, ms) in enumerate(expected)
    ]
    if plan.auxiliary:
        assert host.f(0x1824) == second["zero"] and host.f(0x182C) == second["gain"]
        assert host.get(OBJ + 0x1348) == 131072
        extra = host.series(Y + 2 * host.get(OBJ + 0x1348), count)
    pos = -1
    charge = 0.0
    for i, (x, y) in enumerate(zip(host.series(X, count), host.series(Y, count), strict=True)):
        frame, j = spec.at(i)
        if j == 0:
            pos += 1
            part = scan.parts[pos]
            axis = part.start
            charge = 0.0
        point = frame.sample(measurements[i], j + 1, charge)
        charge = point.charge or 0.0
        if plan.auxiliary:
            assert point.auxiliary == (extra[i],), (i, point.auxiliary, extra[i])
        if part.mode == 1:
            # 21.02 starts deferred reads at index zero and multiplies dx.
            axis = (
                single(part.start + j * single(part.delta))
                if part.sweep
                else single(j * single(part.interval))
            )
        else:
            axis = (
                single(axis + single(part.delta))
                if part.sweep
                else single((j + 1) * single(part.interval))
            )
        assert (x, y) == (axis, point.values[0]), (i, x, axis, y, point.values[0])
    if frame.charge and not scan.deferred:
        assert host.f(0x1814) == charge
    return count


def verify(path):
    from tests.desktop.sample_steps_peer import experiment

    forbid_serial()
    host = External(path)
    points = rows = 0
    for code in range(1, 13):
        for j, (increment, rate, ms) in enumerate(
            ((1, 160, 0.5), (2, 210, 1), (3, 3000, 2), (5, 50, 8), (30, 1000, 25), (50, 8, 970))
        ):
            z = j + code
            start, end = (".1321", ".2821") if z % 2 else (".5143", ".3643")
            if increment == 2:
                # Endpoints may be on a fractional-mV grid, span must divide.
                start, end = ".31456", ".23456"
            dt = ms / 1000
            seq = f"{start}:{end}:{rate}:.233:{7 * dt},.25:.4:100:.23:{6 * dt}"
            row = experiment(
                "ssf",
                ei=".21456" if z % 2 else ".41234",
                sequence=seq,
                si=str(increment),
                sens=f"1e-{code}",
                dt=str(dt),
                qt=".075" if z % 3 else "0",
            )
            points += compare(host, row)
            rows += 1
            if rate <= 200 and ms >= 5:
                paired = dict(row, fields=dict(row["fields"], aux="on"))
                points += compare(host, paired)
                rows += 1
    for seq in (
        ".24:.24:10:.32:.09",
        ".2:.3:20:0:0",
        ".14:.18:250:.25:0,.23:.23:5:.37:.09,.27:.21:120:.26:.18",
        ",".join([".33:.24:100:.4:.09"] * 6),
    ):
        points += compare(host, experiment("ssf", sequence=seq, qt=".08"))
        rows += 1
    for seq, increment in (
        (".20:.25:200:.27:.05", "2"),
        (".31:.31:10:.20:.1", "50"),
        (".35:.20:.1:0:0", "50"),
    ):
        paired = experiment("ssf", sequence=seq, si=increment, dt=".005", qt=".08", aux="on")
        points += compare(host, paired)
        rows += 1
    delayed = 0
    for rate, dt in (("4000", ".001"), ("50000", ".00025"), ("110", ".0002"), ("12000", ".0001")):
        row = experiment("ssf", sequence=f".24:.32:{rate}:.25:.01,.32:.24:120:.34:.02", dt=dt, qt=".08")
        delayed += compare(host, row)
    print("SSF buffered readback, offline only:", delayed)
    print(f"SSF external: {rows} programs, {points} points")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
