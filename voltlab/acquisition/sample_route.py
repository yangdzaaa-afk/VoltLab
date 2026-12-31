"""Host-owned sample connection and shared physical transport.

A profile must come from independently reviewed sample wiring; no default
or browser flag provides permission to connect an instrument.
"""

from dataclasses import asdict, dataclass
from math import isfinite

from .chi660 import _local_link


class Binding:
    """Host-only interface; never instantiated from JS flags or editor rows.

    review() returns independently reviewed electrical bounds. open() owns
    the actual port lease and checks sample connection, firmware and idle
    state; it must close the Link and preserve fault interlock on exit.
    """

    origin = None

    def review(self, row, program):
        raise NotImplementedError

    def open(self, port, *, row, envelope, trace):
        raise NotImplementedError


@dataclass(frozen=True)
class LocalProfile:
    """Explicit host-supplied result of a separately validated sample hookup.

    Not a user editor setting, not a fixture whitelist. Windows must supply
    actual reviewed conditions and evidence before constructing this profile.
    """

    port: str
    connection: str
    evidence: str
    max_current: float
    min_potential: float
    max_potential: float
    startup_tolerance: float
    usb_serial: str
    rde_disconnected: bool = False
    noise_wiring: str = "none"

    def __post_init__(self):
        if (
            type(self.rde_disconnected) is not bool
            or self.noise_wiring not in ("none", "current", "reference")
            or type(self.port) is not str
            or not self.port.startswith("COM")
            or not self.port[3:].isascii()
            or not self.port[3:].isdigit()
            or type(self.usb_serial) is not str
            or not self.usb_serial.strip()
            or self.usb_serial != self.usb_serial.strip()
            or type(self.connection) is not str
            or not self.connection.strip()
            or type(self.evidence) is not str
            or not self.evidence.strip()
            or any(
                type(v) not in (int, float) or not isfinite(v)
                for v in (
                    self.max_current,
                    self.min_potential,
                    self.max_potential,
                    self.startup_tolerance,
                )
            )
            or self.max_current <= 0
            or self.startup_tolerance <= 0
            or not self.min_potential < self.max_potential
        ):
            raise ValueError("独立样品设备条件未核对")


class LocalBinding(Binding):
    """Production transport adapter. Deliberately has no default profile."""

    origin = "sample-usb"

    def __init__(self, profile):
        if type(profile) is not LocalProfile:
            raise ValueError("需要独立样品端子和保护条件的核准资料")
        self.profile = profile

    def review(self, row, program):
        p = self.profile
        if row and row.get("tech") == "ecn":
            if p.noise_wiring == "none":
                raise ValueError("请在本机工作站设置中单独核对 ECN 零电阻电流计接线")
            if row["fields"].get("signal") != "i" and p.noise_wiring != "reference":
                raise ValueError("电位噪声须在 ECN 专用接线上另接参比电极")
        elif row and p.noise_wiring != "none":
            raise ValueError("当前为 ECN 专用接线，其他测量须先改接并更新本机设置")
        if row and row.get("tech") == "hmv" and not p.rde_disconnected:
            raise ValueError("请在本机工作站设置中核对 HMV 背面两个 RDE 口均空置")
        return dict(
            maxCurrentA=p.max_current,
            minPotentialV=p.min_potential,
            maxPotentialV=p.max_potential,
            connection=p.connection,
            evidence=p.evidence,
            startupToleranceV=p.startup_tolerance,
            devicePort=p.port,
            usbSerial=p.usb_serial,
        )

    def open(self, port, *, row, envelope, trace):
        if port != self.profile.port or self.review(row, None) != envelope:
            raise ValueError("样品接线或已核准本机端口已变化")
        trace["sample_profile"] = asdict(self.profile)
        # Same Windows CP210x selection, idle check, device lease, firmware
        # gate and close tracking as the existing bench transport.
        return _local_link(port, trace=trace, expected_usb_serial=self.profile.usb_serial)


def available(binding):
    return (
        isinstance(binding, Binding)
        and type(binding) is not Binding
        and (type(binding) is LocalBinding or binding.origin == "sample-transport-replay")
        and type(binding).review is not Binding.review
        and type(binding).open is not Binding.open
    )
