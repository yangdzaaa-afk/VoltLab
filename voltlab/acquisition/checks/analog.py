"""Shared read-only input requests in the CHI hardware-test sequence."""

from ..ocpt_run import _packet

INPUT = _packet(9, 1, 1)
CURRENT = _packet(7, 0, 50000)
POTENTIAL = _packet(7, 9, 50000)
