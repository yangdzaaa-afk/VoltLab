"""Tafel return path after the first requested stop, without fixture assumptions."""

from .checks import linear_adc, quiet
from .decoders.adc import range_value
from .trailer import tafel_segment


def reverse(link, native, spec, limit, cancel, progress):
    trace = link.trace
    series = trace["series"]
    stop = trace["stop"]
    series["state"] = "turning"
    first = bytes.fromhex(series["last_conversion_hex"]) if spec.mode == 14 else b""
    code = first[0] if first else None
    requests = linear_adc.at_vertex(native, code)
    vertex = series["tafel_turn"] = dict(at=series["received"], stop=stop, commands=[], first_range=code)
    if first:
        vertex["last_conversion_hex"] = first.hex()
    if not tafel_segment(trace, native, live=True, check_echo=False):
        raise IOError("Tafel 首段退出未确认，不启动返程")
    for i, (packet, ms) in enumerate(requests[:2]):
        if cancel():
            return False
        link.request(packet, wait_ms=ms, tafel_turn=native.parameters if i == 0 else None)
        vertex["commands"].append(packet.hex())
    hold = native.parameters.hold
    if hold:
        sense = range_value(code) if code is not None else spec.sensitivity
        if not quiet.monitor(link, spec, hold, limit, cancel, progress, vertex_sensitivity=sense):
            return False
    if cancel():
        return False
    request, _ = requests[-1]
    link.request(request, stream=True)
    vertex["commands"].append(request.hex())
    series["state"] = "receiving"
    return True
