"""Read-only i-t host evidence. No packet generator or acquisition approval."""

from decimal import Decimal, InvalidOperation

VENDOR_SHA256 = "c128f682777ce316b3fa6038d0e9f0d9e0781107d0a988235e11a2c6084b81d4"
EVIDENCE_SHA256 = "c83a0903f16c9af89906a48a0a5de6ae78b46b081d4160d69e0f46db29b5d25c"
REPLAY_SHA256 = "23cf925f9fa455a0b6981965412f2676e147865b183e7b9baa64108ee6e52f27"
# Independently observed in CHI 21.02 Unicorn memory-only host request capture.
# No ADC payload supplied and no physical I/O. Deliberately retain no request bytes.
# Each row: count, reload, prescale, factor, ADC divider, body SHA-256.
OBSERVED = {
    Decimal("0.5"): (
        172800,
        6,
        2,
        763,
        240000,
        "d6260a46abd6ddc6d35ffadd649359b77fefef9f37f907e78502bfa05130b185",
    ),
    Decimal("1"): (
        86400,
        6,
        2,
        1526,
        489999,
        "2ef58eab9fc78cb91228e8fa8f7643971d1c02b8c5c82417acf4f96fa0b97a8b",
    ),
    Decimal("2"): (
        43200,
        6,
        2,
        3052,
        989999,
        "f6c2971628582253c163fdb5729374d2f8233d5abc0eee7290836d653fed722f",
    ),
    Decimal("10"): (
        8640,
        1,
        2,
        15259,
        4990000,
        "919f51c25210b38bb0b079f838086126dc7fba246ca513ccbae801a69374705d",
    ),
}


def audit(row, raw, samples):
    """Exact captured settings only; a requested charge stop is still unverified.

    The native capture was of a +5 mV, fixed sensitivity, quiet-free, single
    scale, no-auxiliary profile with no abortq configured. Matching the other
    fields does not show that the primary request with abortq is identical.
    """
    if row.get("tech") != "it" or row.get("macro") or row.get("legacyFields") is not None:
        return None
    if (
        row.get("waitBefore")
        or str(row.get("area", "")).strip()
        or row.get("currentBasis", "absolute") != "absolute"
    ):
        return None
    try:
        if (
            Decimal(str(raw["duration"])) != 86400
            or Decimal(str(raw["ei"])) != Decimal("0.005")
            or Decimal(str(raw["sens"])) != Decimal("0.0001")
            or Decimal(str(raw["qt"])) != 0
            or str(raw["scales"]) != "1"
            or raw["aux"] != "off"
        ):
            return None
        interval = Decimal(str(raw["dt"]))
        count, reload, prescale, factor, divider, digest = OBSERVED[interval]
    except (InvalidOperation, KeyError, TypeError):
        return None
    if samples != count:
        return None
    charge = str(raw.get("charge", "")).strip() not in ("", "None")
    return dict(
        scope="native-offline-synthetic-receive",
        vendorSha256=VENDOR_SHA256,
        evidenceSha256=EVIDENCE_SHA256,
        primaryBodySha256=digest,
        slot=26,
        wordCount=37,
        durationS=86400,
        intervalS=float(interval),
        plannedCount=count,
        # Constructor fields before the legacy fixture set 4000/60000.
        # Neither constant is a verified hardware or terminal count limit.
        initializedDisplayRows=256000,
        initializedTimingField=262120,
        syntheticReplaySha256=REPLAY_SHA256,
        syntheticDurationRows=count if not charge else None,
        syntheticVltRawRoundTrip=not charge,
        mode=5,
        adcWordBytes=5,
        adcDivider=divider,
        timerReload=reload,
        timerPrescale=prescale,
        timerFactor=factor,
        externalRouteObserved=True,
        chargeRequested=charge,
        exactPrimarySettingsCaptured=not charge,
        nativeChargeStopVerified=False,
        adcPayloadVerified=False,
        fullLengthStorageVerified=False,
        hardwareReady=False,
        dispatchable=False,
    )
