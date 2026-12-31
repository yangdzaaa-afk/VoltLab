"""Apply a locally generated, calibrated AC table before connecting the cell."""

from time import sleep

from .checks import sine


def install(link, scan, wave, cancel):
    # The native ID is a truncated function of n and signed amplitude.
    # Several waveforms share it, including tables from older calibrations.
    # Always transmit both blocks, even when the old ID matches.
    info = link.trace["wave"] = dict(
        selected=scan.identifier,
        band=scan.band,
        sha256=wave.digest,
        factor=wave.factor,
        peak_V=wave.peak,
        replies=[],
    )
    info["previous"] = int.from_bytes(link.request(sine.QUERY, size=2), "little")
    for packet, raw in wave.tables:
        if cancel():
            return False
        reply = link.request(packet, table=raw, size=1, timeout=1.0 + len(raw) / 11520)
        info["replies"].append(reply[0])
    info["verified"] = int.from_bytes(link.request(sine.QUERY, size=2), "little")
    if info["verified"] != scan.identifier:
        raise IOError("交流波形编号回读不符，未接通样品")
    sleep(0.001)
    return not cancel()
