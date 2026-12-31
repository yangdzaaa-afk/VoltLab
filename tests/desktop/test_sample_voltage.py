"""Native 21.02 external i-t voltage crossover, including the live ratio."""

import struct

import pytest

from tests.desktop.test_sample_route import Replay, call, design
from voltlab.acquisition import chi660, dummy
from voltlab.acquisition.checks.native_adc import timed_setpoint, timed_voltage
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments.native_program import adc
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.workflow import sessions


@pytest.mark.parametrize(
    ("value", "words"),
    [
        (0.12537, (34021, 32768, 0)),
        (-0.12537, (31514, 32768, 0)),
        (3.2767, (65535, 32768, 0)),
        (-3.2767, (1, 32768, 0)),
        (4.0, (32768, 45547, 9348)),
        (-9.0, (32768, 4014, 60886)),
        (10.0, (32768, 64715, 56138)),
    ],
)
def test_registers(value, words):
    program = timed_voltage(value, 100, 10, 4, ratio=1.0)
    assert struct.unpack_from("<3H", program.request, 4) == words
    assert tuple(struct.unpack_from("<H", program.setup[i][0], 4)[0] for i in (9, 10)) == words[:2]
    assert abs(timed_setpoint(program, 1.0) - value) < 0.0001


@pytest.mark.parametrize("value", [-10.00001, 10.00001, True, float("nan")])
def test_outside_output(value):
    with pytest.raises(ValueError):
        timed_voltage(value, 100, 10, 4, ratio=1.0)


@pytest.mark.parametrize("potential", ["0.42537", "4.30", "-3.70"])
def test_real_coordinates_with_synthetic_usb(monkeypatch, tmp_path, potential):
    row = design()
    row["fields"]["ei"] = potential
    if potential != "0.42537":
        row["fields"]["qt"] = "0.1"
    audit = compile_operating_plan(row)
    ratio_bytes = round(1.00016 * (1 << 31)).to_bytes(4, "little")
    ratio = chi660.ratio_value(ratio_bytes)
    nominal = adc(audit["operationalPlan"])
    calibrated = adc(audit["operationalPlan"], ratio=ratio)
    target = timed_setpoint(calibrated, ratio)
    if abs(target) > 3.2767:
        assert calibrated.request != nominal.request
    else:
        assert target == 0.1253
    binding = Replay(row, None)
    base_review = binding.review
    binding.review = lambda row, program: dict(
        base_review(row, program), minPotentialV=-10.0, maxPotentialV=10.0
    )
    wire = binding.wire
    mapping = {a: b for (a, _), (b, _) in zip(nominal.setup, calibrated.setup) if a != b}
    mapping[nominal.request] = calibrated.request
    wire.primary = calibrated.request
    for i, (tx, reply) in enumerate(wire.events):
        if tx == chi660.RATIO_QUERY:
            reply = ratio_bytes
        elif tx == dummy.CHECK:
            reply = round((32768 - target * 32768 / 10) * 50000).to_bytes(4, "little")
        wire.events[i] = (mapping.get(tx, tx), reply)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    api = Api(sample_binding=binding)
    try:
        offer = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        call(
            api,
            "instrumentPlanStart",
            dict(token=offer["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        run = api._session
        run.thread.join(8)
        assert not run.error and run.state == "complete"
        items, _, state = sessions.load(run.path)
        meta = items[0][0].metadata
        trace = meta["样品采集核查"]
        assert trace["series"]["request_hex"] == calibrated.request.hex()
        assert trace["digital_setpoint_V"] == target
        if abs(target) > 3.2767:
            from dataclasses import replace

            coarse = replace(
                calibrated, request=calibrated.request[:8] + bytes(2) + calibrated.request[10:]
            )
            assert trace["quiet_setpoint_V"] == timed_setpoint(coarse, ratio) != target
            assert trace["quiet"]["state"] == "complete"
        assert trace["connection_check"]["target_V"] == target
        assert meta["实验方案"] == row and state == "complete"
    finally:
        api._shutdown()
