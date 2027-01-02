"""CHI660E 21.02 feedback DAC and relay evidence. No transport or connection API."""

from dataclasses import dataclass
from math import isfinite
from struct import unpack

from ..decoders.adc import single
from ..requests import packet
from .common import CHECK

# Ordinary 660E profile. The settings dialog (0x586730) has a reciprocal
# table through relay 8 only. At relay 9 its result is +inf, not an
# instrument specification. Do not extrapolate into the extra-gain stages.
RELAYS = range(1, 9)


@dataclass(frozen=True)
class Feedback:
    resistance: float
    sense: float
    band: int
    word: int

    @property
    def resolution(self):
        return self.sense / ((1 if self.band else 10) * 65535)


def manual(relay, resistance):
    """Reproduce the float stores before both branch and x87 conversion."""
    if type(relay) is not int or relay not in RELAYS:
        raise ValueError("原厂手动 iR 反馈电阻表仅核对了 1–8 档，不能按附加增益推算")
    sense = single(1 / single(10.0**-relay))
    if (
        type(resistance) not in (float, int)
        or not 0 <= resistance
        or (type(resistance) is float and not isfinite(resistance))
    ):
        raise ValueError("手动补偿电阻应为非负有限值")
    if resistance > sense:
        raise ValueError(f"手动补偿电阻超过反馈电阻 {sense:.10g} Ω，不自动截断")
    ru = single(resistance)
    # 0x4fa73f: the threshold itself stays on the x87 stack. At 1 mA/V
    # the stored resistance is just below 1000 ohm, so 100 ohm uses band 1.
    band = int(ru > sense / 10)
    # 0x706d74..0x706e1b and 0x70d690: 0.1 is not a rounding-to-nearest bias.
    voltage = single(ru / sense * (10 if band else 100))
    word = int(voltage * 65535 / 10 + single(0.1))
    if resistance and not word:
        raise ValueError("该电阻在当前反馈档编码为零，请核对量程与补偿电阻")
    return Feedback(ru, sense, band, word)


def _cv_filter(setup):
    # Only CV takes 0x70c22a. The true filter index survives in the
    # separate 126 setting, whereas slot 6 folds 4 -> 3 and 8 -> 7.
    slot, count, pole, width, original = unpack("<5H", setup[-1][0])
    extra, n, _, index = unpack("<4H", setup[1][0])

    def mapped(value):
        return value - 1 if value in (4, 8) else value

    if (slot, count, extra, n) != (6, 3, 126, 2) or mapped(index) != original:
        raise ValueError("CV 反馈滤波器与原始量程设置不匹配")
    return packet(6, pole, max(0, width - 1), mapped(max(1, index - 1)))


def settings(method, setup, finish, feedback, *, capacitor):
    """Describe existing setup positions. No extra commands are appended."""
    if type(capacitor) is not bool:
        raise ValueError("请明确当前条件下的稳定电容状态")
    # 0x705adc uses the ordinary capacitor setting when Ru=0 and the
    # compensation-specific setting otherwise. The two need not agree.
    expected = (
        ("setup", setup, 8, packet(39), packet(38 if capacitor else 39)),
        ("setup", setup, 14, packet(57, 0), packet(57, feedback.word)),
        ("setup", setup, 15, packet(46, 0), packet(46, feedback.band)),
        ("finish", finish, 6, packet(39), packet(39)),
        ("finish", finish, 8, packet(46, 0), packet(46, 0)),
    )
    if len(setup) < 15 or setup[12][0] != CHECK:
        raise ValueError("反馈设置前缺少启动电位核验")
    for phase, seq in (("setup", setup), ("finish", finish)):
        found = [(i, p) for i, (p, _) in enumerate(seq, 1) if p[0] in (38, 39, 46, 57)]
        if found != [(i, before) for label, _, i, before, _ in expected if label == phase]:
            raise ValueError("未核对的反馈设置或退出时序，不能套用普通复位")
    if method == "CV" and feedback.word:
        expected = (
            *expected[:3],
            ("setup", setup, len(setup), setup[-1][0], _cv_filter(setup)),
            *expected[3:],
        )
    return [
        dict(stage=stage, order=i, slot=after[0], packetHex=after.hex(), delayMS=seq[i - 1][1])
        for stage, seq, i, _, after in expected
    ]
