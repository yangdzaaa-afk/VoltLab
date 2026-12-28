"""Ideal limiting relations. Scalar SI calculations, independent of curve fitting and device control."""

import math

from voltlab.data.reference import F, R


def randles(n, area, conc, diff, rate, temp):
    return 0.4463 * n * F * area * conc * math.sqrt(n * F * diff * rate / (R * temp))


def surface(n, area, surface, rate, temp):
    return (n * F) ** 2 * area * surface * rate / (4 * R * temp)


def cottrell(n, area, conc, diff, time):
    return n * F * area * conc * math.sqrt(diff / (math.pi * time))


def anson(n, area, conc, diff, time):
    return 2 * n * F * area * conc * math.sqrt(diff * time / math.pi)


def sand(n, area, conc, diff, current):
    return math.pi * diff * (n * F * area * conc / (2 * current)) ** 2


def levich(n, area, conc, diff, viscosity, rpm):
    # The rpm field is converted to angular speed in rad/s at the unit boundary.
    return 0.620 * n * F * area * conc * diff ** (2 / 3) * math.sqrt(rpm) / viscosity ** (1 / 6)


def faraday(n, amount):
    return n * F * amount


def decay(area, transfer, bulk, time):
    # log10(I/I0) = -ktA/(V ln 10). Use the exponential directly.
    return math.exp(-transfer * area * time / bulk)


def tafel(n, alpha, temp):
    return math.log(10) * R * temp / (alpha * n * F)


def rct(n, exchange, temp):
    return R * temp / (n * F * exchange)


def corner(resistance, capacitance):
    return 1 / (math.tau * resistance * capacitance)


def pulse(n, area, conc, diff, width, pulse, temp):
    return cottrell(n, area, conc, diff, width) * math.tanh(n * F * pulse / (4 * R * temp))


def normal(n, area, conc, diff, width):
    return cottrell(n, area, conc, diff, width)


def ac(n, area, conc, diff, freq, amplitude, temp):
    # The frequency field is converted to angular frequency at the unit boundary.
    return (n * F) ** 2 * area * conc * math.sqrt(freq * diff) * amplitude / (4 * R * temp)
