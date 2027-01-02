"""Scalar responses from 21.02 hid_eq_* diagrams. SI except explicit lab coefficients."""

import math

from voltlab.analysis.equations.models import anson, levich, pulse
from voltlab.data.reference import F, R


class DomainError(ValueError):
    """A condition that depends on the selected model or several fields."""


# hid_eq_scv, hid_eq_npv, hid_eq_acv and hid_eq_et share this potential.
def half_wave(formal, n, oxid, red, temp):
    return formal + R * temp * (math.log(red) - math.log(oxid)) / (2 * n * F)


quarter = half_wave


def wave(half, n, current, limit, temp):
    if current >= limit:
        raise DomainError("电流幅值须小于极限电流幅值")
    return half + R * temp * (math.log(limit - current) - math.log(current)) / (n * F)


def drop_end(n, diff, conc, flow, time, drop):
    if time > drop:
        raise DomainError("经过时间不能超过滴落时间")
    # Ilkovič constants use cm²/s, mmol/L, mg/s, s and µA.
    return 708 * n * math.sqrt(diff * 1e4) * conc * flow ** (2 / 3) * time ** (1 / 6)


def drop_mean(n, diff, conc, flow, drop):
    return 607 * n * math.sqrt(diff * 1e4) * conc * flow ** (2 / 3) * drop ** (1 / 6)


def dp_peak(formal, n, oxid, red, temp, jump):
    if not jump:
        raise DomainError("脉冲电位变化不能为零")
    return half_wave(formal, n, oxid, red, temp) - jump / 2


def dp_width(n, temp, small):
    if small >= 0.010:
        raise DomainError("此近似要求脉冲幅值低于 10 mV")
    return 3.52 * R * temp / (n * F)


# hid_eq_swv uses the same exponential ratio as hid_eq_dpv.
square = pulse


def _reverse_factor(forward, time):
    if time <= forward:
        raise DomainError("反向采样时刻须晚于正向阶跃结束")
    # Rationalize the difference of inverse roots for late samples.
    a, b = math.sqrt(time - forward), math.sqrt(time)
    return (forward / (a + b)) / a / b


def reverse(n, area, conc, diff, forward, time):
    return -n * F * area * conc * math.sqrt(diff / math.pi) * _reverse_factor(forward, time)


def reverse_ratio(forward, sample, time):
    if sample > forward:
        raise DomainError("正向采样时刻不能晚于正向阶跃结束")
    return math.sqrt(sample) * _reverse_factor(forward, time)


def charging(jump, resistance, capacitance, elapsed):
    return jump / resistance * math.exp(-elapsed / (resistance * capacitance))


def total_charge(n, area, conc, diff, time, charge, coverage):
    return anson(n, area, conc, diff, time) + charge + n * F * area * coverage


def _remaining(transition, time):
    if time >= transition:
        raise DomainError("经过时间须小于过渡时间")
    return (transition - time) / (math.sqrt(transition) + math.sqrt(time))


def chrono(formal, n, oxid, red, temp, transition, time):
    shift = math.log(_remaining(transition, time)) - math.log(time) / 2
    return quarter(formal, n, oxid, red, temp) + R * temp * shift / (n * F)


def chrono_irrev(formal, alpha, na, temp, speed, oxid, transition, time):
    shift = math.log(2 * speed * _remaining(transition, time) / math.sqrt(math.pi * oxid))
    return formal + R * temp * shift / (alpha * na * F)


def overpotential(n, alpha, temp, exchange, current):
    return R * temp * (math.log(exchange) - math.log(current)) / (alpha * n * F)


def koutecky(kinetic, limit):
    return min(kinetic, limit) / (1 + min(kinetic, limit) / max(kinetic, limit))


def mod_amp(n, area, conc, diff, viscosity, modulation):
    return levich(n, area, conc, diff, viscosity, modulation)


def mod_current(n, area, conc, diff, viscosity, rpm, modulation, freq, phase_time):
    base = levich(n, area, conc, diff, viscosity, rpm)
    return base + mod_amp(n, area, conc, diff, viscosity, modulation) * math.sin(freq * phase_time)


# hid_eq_cv1 and hid_eq_cv2 distinguish diffusion, thin-layer and adsorbed species.
def scan_charge(rate, capacitance):
    return rate * capacitance


def cv_width(n, temp):
    return 2.2 * R * temp / (n * F)


def surface_width(n, temp):
    return 3.53 * R * temp / (n * F)


def irrev_width(na, alpha, temp):
    return 2.44 * R * temp / (alpha * na * F)


def thin(n, rate, bulk, conc, temp):
    return (n * F) ** 2 * rate * bulk * conc / (4 * R * temp)


def thin_irrev(n, na, alpha, rate, bulk, conc, temp):
    return n * alpha * na * F**2 * rate * bulk * conc / (math.e * R * temp)


def surface_irrev(n, na, alpha, rate, area, surface, temp):
    return n * alpha * na * F**2 * rate * area * surface / (math.e * R * temp)


def cv_irrev(n, na, alpha, area, conc, diff, rate):
    # cm² × mol/cm³ × √(cm²/s) has the same numerical product in SI.
    return 2.99e5 * n * area * conc * math.sqrt(alpha * na * diff * rate)


def cv_irrev_peak(formal, oxid, alpha, na, temp, rate, speed):
    scale = R * temp / (alpha * na * F)
    return formal - scale * (0.780 + math.log(math.sqrt(oxid * rate / scale) / speed))


def thin_peak(formal, area, alpha, na, temp, speed, rate, bulk):
    scale = R * temp / (alpha * na * F)
    return formal + scale * math.log(area * scale * speed / (rate * bulk))


def linear(n, exchange, eta, temp):
    return -exchange * n * F * eta / (R * temp)


def log_decay(area, transfer, bulk, time):
    return -transfer * area * time / bulk / math.log(10)


# hid_eq_acv and hid_eq_imp. freq already contains angular frequency.
def phase(oxid, red, alpha, freq, speed):
    return 1 + math.sqrt(oxid ** (1 - alpha) * red**alpha * freq / 2) / speed


def warburg(n, temp, area, oxid, red, ox_conc, red_conc):
    terms = 1 / (math.sqrt(oxid) * ox_conc) + 1 / (math.sqrt(red) * red_conc)
    return R * temp * terms / (math.sqrt(2) * (n * F) ** 2 * area)


def zw(sigma, freq):
    return sigma / math.sqrt(freq)


def _branch(sigma, freq, ct):
    return ct + (1 - 1j) * zw(sigma, freq)


def faradaic(sigma, freq, ct):
    return abs(_branch(sigma, freq, ct))


def _parallel(sigma, freq, ct, cd):
    return 1 / (1 / _branch(sigma, freq, ct) + 1j * freq * cd)


def cell_real(sigma, freq, ct, ru, cd):
    return ru + _parallel(sigma, freq, ct, cd).real


def cell_imag(sigma, freq, ct, cd):
    return -_parallel(sigma, freq, ct, cd).imag


def drop_cap(integral, pzc, bias, flow, time, drop):
    if time > drop:
        raise DomainError("经过时间不能超过滴落时间")
    return 0.00567 * integral * (pzc - bias) * flow ** (2 / 3) / time ** (1 / 3)


def drop_cap_mean(integral, pzc, bias, flow, drop):
    return 0.0085 * integral * (pzc - bias) * flow ** (2 / 3) / drop ** (1 / 3)


def cv_half(formal, n, temp, oxid, red):
    return formal + R * temp * ((math.log(oxid) - math.log(red)) / 2 + 1.09) / (n * F)


def ads_peak(formal, n, temp, adsorption):
    return formal - R * temp * math.log(adsorption) / (n * F)


def ads_irrev_peak(formal, alpha, na, temp, rate, surface_k):
    scale = R * temp / (alpha * na * F)
    return formal + scale * math.log(scale * surface_k / rate)


def preceding(n, temp):
    return R * temp / (2 * n * F)


def following(formal, n, temp, oxid, red, rate, reaction):
    scale = R * temp / (n * F)
    return formal + scale * (
        (math.log(oxid) - math.log(red) + math.log(reaction * scale / rate)) / 2 - 0.78
    )


def catalytic(n, area, conc, diff, second, reagent):
    return n * F * area * conc * math.sqrt(diff * second * reagent)


def strip(n, rate, area, thickness, metal, temp):
    return (n * F) ** 2 * rate * area * thickness * metal / (2.7 * R * temp)


def mod_speed(rpm, modulation, freq, phase_time):
    speed = math.sqrt(rpm) + math.sqrt(modulation) * math.sin(freq * phase_time)
    return speed**2 * (60 / math.tau)


def tafel_net(n, exchange, alpha, eta, temp):
    x = n * F * eta / (R * temp)
    # Factor out the larger exponential, keeping expm1 accurate near equilibrium.
    if x > 0:
        return exchange * math.exp((1 - alpha) * x) * math.expm1(-x)
    return -exchange * math.exp(-alpha * x) * math.expm1(x)


def reverse_charge(n, area, conc, diff, forward, time):
    if time < forward:
        raise DomainError("回收电量的时刻不能早于反向阶跃开始")
    # Integrate -i_r from τ to t, rationalizing the root difference.
    a, b = math.sqrt(forward), math.sqrt(time - forward)
    recovered = 2 * a * b / (a + b + math.sqrt(time))
    return 2 * n * F * area * conc * math.sqrt(diff / math.pi) * recovered


def preceding_half(formal, n, rate, backward):
    return formal + (-0.007 + 0.029 * (math.log10(rate) - math.log10(backward))) / n


def mercury_strip(area, mercury, metal, n, rate, radius):
    root = math.sqrt(mercury)
    peak = 2.69e5 * math.sqrt(n * rate) - 0.725e5 * root / radius
    if peak <= 0:
        raise DomainError("此半径和扫速下峰电流非正，超出悬汞滴近似适用范围")
    return area * root * metal * n * peak
