"""Representative synthetic designs shared by the method ledger and the offline controller test."""

from tests.desktop import (
    sample_be_peer,
    sample_current_peer,
    sample_ecn_peer,
    sample_hmv_peer,
    sample_impedance_peer,
    sample_linear_peer,
    sample_ocp_peer,
    sample_psa_peer,
    sample_sine_peer,
    sample_steps_peer,
    test_sample_route,
    test_sample_scan,
)

_SINGLE = {
    "it": test_sample_route.design,
    "be": sample_be_peer.experiment,
    "ecn": sample_ecn_peer.experiment,
    "hmv": sample_hmv_peer.experiment,
    "ocp": sample_ocp_peer.experiment,
    "psa": sample_psa_peer.experiment,
}
_FAMILY = {
    "cv lsv": test_sample_scan.scan,
    "cp cpcr istep": sample_current_peer.experiment,
    "eis impe impt": sample_impedance_peer.experiment,
    "scv tafel": sample_linear_peer.experiment,
    "acv shacv ftacv": sample_sine_peer.experiment,
    "ca cc step dpv npv swv dnpv dpa ddpa tpa ipad ssf": sample_steps_peer.experiment,
}


def example(method):
    if method in _SINGLE:
        return _SINGLE[method]()
    for names, make in _FAMILY.items():
        if method in names.split():
            return make(method)
    raise ValueError("未登记该方法的独立模拟用例")
