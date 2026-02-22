#!/usr/bin/env python3
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

CLASS_MICROWAVE_LINK = "microwave_link"
CLASS_P2P_LOW_CAPACITY = "p2p_low_capacity_data"
CLASS_MOBILE_BROADBAND = "mobile_3g_4g_5g"
CLASS_POINT_TO_MULTIPOINT = "point_to_multipoint_data"
CLASS_SATELLITE = "satellite_space"
CLASS_BROADCAST = "broadcast_service"
CLASS_OTHER_UNKNOWN = "other_or_unknown"

CLASSIFIER_SOURCE = "heuristic_rali_fx_context"
CLASSIFIER_VERSION = "rali-fx-heuristic-v2"


@dataclass(frozen=True)
class RadioUsageClassification:
    usage_class: str
    usage_family: str
    usage_subclass: str
    confidence: float
    rationale: str
    rule_hits: str


@dataclass(frozen=True)
class MobileTechnologyProfile:
    operator_group: str
    band_label: str
    generation_guess: str
    layer_profile: str
    duplex_mode: str
    tech_confidence: float
    rationale: str


@dataclass(frozen=True)
class BandwidthNormalizationResult:
    bandwidth_mhz: Optional[float]
    source: str
    emission_bandwidth_mhz: Optional[float]
    relative_error: Optional[float]


MICROWAVE_FIXED_BANDS_MHZ: Tuple[Tuple[float, float], ...] = (
    (1350.0, 1530.0),
    (1700.0, 2300.0),
    (2700.0, 3100.0),
    (3400.0, 4200.0),
    (4400.0, 5900.0),
    (5925.0, 8500.0),
    (10_000.0, 13_500.0),
    (14_400.0, 15_350.0),
    (17_700.0, 19_700.0),
    (21_200.0, 23_700.0),
    (24_250.0, 29_500.0),
    (31_000.0, 38_000.0),
    (38_000.0, 52_000.0),
    (71_000.0, 86_000.0),
)

MOBILE_BANDS_MHZ: Tuple[Tuple[float, float], ...] = (
    (690.0, 960.0),
    (1427.0, 1527.0),
    (1710.0, 2200.0),
    (2300.0, 2700.0),
    (3300.0, 4200.0),
    (24_250.0, 29_500.0),
)

MOBILE_CLIENT_KEYWORDS = (
    "telstra",
    "optus",
    "vodafone",
    "tpg",
    "vha",
    "one nz",
    "mobile",
)

UTILITY_CLIENT_KEYWORDS = (
    "tasnetworks",
    "aurora",
    "hydro",
    "energex",
    "powercor",
    "jemena",
    "electranet",
    "transgrid",
    "water",
    "utilities",
    "utility",
)

MOBILE_OPERATOR_PATTERNS: Tuple[Tuple[str, str], ...] = (
    ("telstra", "Telstra"),
    ("optus", "Optus"),
    ("vodafone", "TPG Telecom (Vodafone)"),
    ("tpg", "TPG Telecom (Vodafone)"),
    ("mobile jv", "TPG Telecom (Vodafone)"),
    ("vha", "TPG Telecom (Vodafone)"),
)

# Australian mobile spectrum ranges used in spectrum-licensing context
# (ACMA 850/900, 3.4/3.7, 26 GHz allocation references + known IMT ranges).
MOBILE_BAND_PROFILES: Tuple[Tuple[float, float, str, str, str], ...] = (
    (703.0, 803.0, "700 MHz (B28/n28)", "low_band_coverage", "FDD"),
    (814.0, 960.0, "850/900 MHz (B5/B8/n5/n8/n26)", "low_band_coverage", "FDD"),
    (1710.0, 1880.0, "1800 MHz (B3/n3)", "mid_band_coverage_capacity", "FDD"),
    (1920.0, 2170.0, "2.1 GHz (B1/n1)", "mid_band_coverage_capacity", "FDD"),
    (2300.0, 2400.0, "2.3 GHz (B40/n40)", "mid_band_capacity", "TDD"),
    (2490.0, 2690.0, "2.6 GHz (B7)", "mid_band_capacity", "FDD"),
    (3300.0, 3800.0, "3.4/3.7 GHz (n78)", "upper_mid_5g_capacity", "TDD"),
    (24_250.0, 29_500.0, "26 GHz (n258)", "mmwave_hotspot_capacity", "TDD"),
)

GEN_3G = "3G_UMTS_or_legacy"
GEN_4G = "4G_LTE"
GEN_4G_5G = "4G_LTE_or_5G_DSS"
GEN_5G = "5G_NR"
GEN_UNKNOWN = "unknown"
EMISSION_BW_RE = re.compile(r"^\s*(\d+)([HhKkMmGg])(\d*)")

PTP_SUBSERVICE_IDS = {"203", "204", "205", "206", "211"}
PTMP_SUBSERVICE_IDS = {"200", "201", "202"}
MOBILE_SUBSERVICE_IDS = {"300", "301", "302", "303", "304", "305", "306", "307", "308"}
BROADCAST_SERVICE_IDS = {"1", "90", "93", "95"}
BROADCAST_SUBSERVICE_IDS = {
    "101",
    "102",
    "103",
    "104",
    "105",
    "106",
    "107",
    "108",
    "109",
    "110",
    "116",
    "117",
    "118",
    "119",
    "120",
    "121",
    "401",
    "402",
    "403",
    "404",
    "405",
    "406",
    "407",
    "408",
    "409",
    "410",
    "412",
    "413",
    "414",
    "415",
    "416",
    "417",
    "451",
    "452",
    "453",
    "454",
    "455",
    "599",
}
SATELLITE_SERVICE_IDS = {"9", "75", "109", "175"}


def _safe_float(value: object) -> Optional[float]:
    try:
        f = float(str(value).strip())
    except Exception:
        return None
    if f != f:
        return None
    return float(f)


def _norm_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def normalize_frequency_mhz(value: object) -> Optional[float]:
    raw = _safe_float(value)
    if raw is None or raw <= 0:
        return None
    if raw >= 1_000_000:
        return raw / 1_000_000.0
    if raw >= 1_000:
        hz_to_mhz = raw / 1_000_000.0
        if hz_to_mhz >= 0.1:
            return hz_to_mhz
    return raw


def parse_emission_bandwidth_mhz(value: object) -> Optional[float]:
    text = str(value or "").strip().upper()
    if not text:
        return None
    m = EMISSION_BW_RE.match(text)
    if not m:
        return None
    whole = int(m.group(1))
    unit = m.group(2).upper()
    frac_raw = m.group(3) or ""
    frac = (int(frac_raw) / (10 ** len(frac_raw))) if frac_raw else 0.0
    value_unit = whole + frac
    unit_to_mhz = {
        "H": 1.0 / 1_000_000.0,
        "K": 1.0 / 1_000.0,
        "M": 1.0,
        "G": 1_000.0,
    }
    mult = unit_to_mhz.get(unit)
    if mult is None:
        return None
    return value_unit * mult


def _relative_error(lhs: float, rhs: float) -> float:
    denom = max(abs(rhs), 1e-9)
    return abs(lhs - rhs) / denom


def normalize_bandwidth_mhz_details(
    value: object,
    *,
    emission: object = "",
) -> BandwidthNormalizationResult:
    raw = _safe_float(value)
    if raw is None or raw <= 0:
        return BandwidthNormalizationResult(
            bandwidth_mhz=None,
            source="missing_or_invalid",
            emission_bandwidth_mhz=parse_emission_bandwidth_mhz(emission),
            relative_error=None,
        )

    emission_bw = parse_emission_bandwidth_mhz(emission)
    candidates: List[Tuple[str, float]] = []
    if raw < 1_000:
        candidates.append(("raw_mhz", raw))
    else:
        candidates.append(("from_hz", raw / 1_000_000.0))
        candidates.append(("from_khz", raw / 1_000.0))

    if emission_bw is not None:
        best_src, best_val = min(
            candidates,
            key=lambda c: _relative_error(c[1], emission_bw),
        )
        best_err = _relative_error(best_val, emission_bw)
        source = f"{best_src}_emission_aligned"
        if best_err > 0.25:
            source = f"{source}_mismatch"
        return BandwidthNormalizationResult(
            bandwidth_mhz=best_val,
            source=source,
            emission_bandwidth_mhz=emission_bw,
            relative_error=round(best_err, 6),
        )

    if raw < 1_000:
        chosen = raw
        source = "raw_mhz_no_emission"
    elif raw >= 1_000_000:
        chosen = raw / 1_000_000.0
        source = "from_hz_default"
    else:
        # In this ambiguous range ACMA rows can be either Hz or kHz.
        # Without emission context, prefer Hz to avoid over-inflating narrowband rows.
        chosen = raw / 1_000_000.0
        source = "from_hz_ambiguous_default"
    return BandwidthNormalizationResult(
        bandwidth_mhz=chosen,
        source=source,
        emission_bandwidth_mhz=None,
        relative_error=None,
    )


def normalize_bandwidth_mhz(
    value: object,
    *,
    emission: object = "",
) -> Optional[float]:
    return normalize_bandwidth_mhz_details(value, emission=emission).bandwidth_mhz


def _in_any_band(freq_mhz: Optional[float], ranges_mhz: Sequence[Tuple[float, float]]) -> bool:
    if freq_mhz is None:
        return False
    return any(lo <= freq_mhz <= hi for lo, hi in ranges_mhz)


def _contains_any(text: str, keywords: Sequence[str]) -> bool:
    return any(k in text for k in keywords)


def _norm_id(value: object) -> str:
    return str(value or "").strip()


def _usage_family_from_class(usage_class: str) -> str:
    if usage_class in {CLASS_MICROWAVE_LINK, CLASS_P2P_LOW_CAPACITY, CLASS_POINT_TO_MULTIPOINT}:
        return "fixed"
    if usage_class == CLASS_MOBILE_BROADBAND:
        return "mobile"
    if usage_class == CLASS_BROADCAST:
        return "broadcast"
    if usage_class == CLASS_SATELLITE:
        return "satellite"
    return "other"


def infer_mobile_operator_group(client_name: str) -> str:
    text = _norm_text(client_name)
    if not text:
        return "Unknown/Other"
    for token, label in MOBILE_OPERATOR_PATTERNS:
        if token in text:
            return label
    if "mobile" in text:
        return "Unknown/Other Mobile"
    return "Unknown/Other"


def _mobile_band_profile(frequency_mhz: Optional[float]) -> Tuple[str, str, str]:
    if frequency_mhz is None or frequency_mhz <= 0:
        return "", "", ""
    for lo, hi, label, layer, duplex in MOBILE_BAND_PROFILES:
        if lo <= frequency_mhz <= hi:
            return label, layer, duplex
    return "", "", ""


def infer_mobile_technology_profile(
    *,
    frequency_mhz: Optional[float],
    bandwidth_mhz: Optional[float],
    usage_class: str,
    class_of_station_code: str,
    inferred_client_name: str,
    equipment_band: str,
    licence_type_name: str,
    licence_category_name: str,
) -> MobileTechnologyProfile:
    operator_group = infer_mobile_operator_group(inferred_client_name)
    band_label, layer_profile, duplex_mode = _mobile_band_profile(frequency_mhz)
    equip = _norm_text(equipment_band)
    lic_type = _norm_text(licence_type_name)
    lic_cat = _norm_text(licence_category_name)
    station = str(class_of_station_code or "").strip().upper()

    is_mobile_usage = str(usage_class).strip() == CLASS_MOBILE_BROADBAND
    gen = GEN_UNKNOWN
    confidence = 0.35
    reasons: List[str] = []

    if not is_mobile_usage and not band_label and operator_group.startswith("Unknown"):
        return MobileTechnologyProfile(
            operator_group=operator_group,
            band_label=band_label,
            generation_guess=gen,
            layer_profile=layer_profile,
            duplex_mode=duplex_mode,
            tech_confidence=confidence,
            rationale="not enough mobile indicators",
        )

    if "5g" in equip or "nr" in equip:
        gen = GEN_5G
        confidence += 0.35
        reasons.append("equipment text indicates NR/5G")

    if band_label.endswith("(n78)") or band_label.endswith("(n258)"):
        gen = GEN_5G
        confidence += 0.3
        reasons.append("band strongly associated with 5G in AU")

    if gen == GEN_UNKNOWN and band_label:
        if bandwidth_mhz is not None and bandwidth_mhz >= 40.0 and frequency_mhz is not None and frequency_mhz >= 3000.0:
            gen = GEN_5G
            confidence += 0.25
            reasons.append("wide carrier in mid/high band suggests 5G")
        elif band_label in {"700 MHz (B28/n28)", "850/900 MHz (B5/B8/n5/n8/n26)", "1800 MHz (B3/n3)", "2.1 GHz (B1/n1)"}:
            gen = GEN_4G_5G
            confidence += 0.2
            reasons.append("DSS-capable low/mid band")
        elif "2.6 GHz" in band_label or "2.3 GHz" in band_label:
            gen = GEN_4G
            confidence += 0.2
            reasons.append("legacy LTE capacity band")

    if gen == GEN_UNKNOWN and (station in {"FB", "FC", "ML"} or "land mobile" in lic_type or "mobile" in lic_cat):
        if frequency_mhz is not None and 824.0 <= frequency_mhz <= 2170.0 and (bandwidth_mhz is None or bandwidth_mhz <= 5.0):
            gen = GEN_3G
            confidence += 0.2
            reasons.append("narrow carrier in legacy mobile range")
        else:
            gen = GEN_4G_5G
            confidence += 0.15
            reasons.append("mobile class/licence context")

    if operator_group in {"Telstra", "Optus", "TPG Telecom (Vodafone)"}:
        confidence += 0.1
        reasons.append("major mobile operator context")
    elif "mobile" in operator_group.lower():
        confidence += 0.05

    confidence = max(0.3, min(0.98, confidence))
    rationale = "; ".join(reasons[:3]) if reasons else "mixed mobile-context heuristics"
    return MobileTechnologyProfile(
        operator_group=operator_group,
        band_label=band_label,
        generation_guess=gen,
        layer_profile=layer_profile,
        duplex_mode=duplex_mode,
        tech_confidence=round(confidence, 3),
        rationale=rationale,
    )


def classify_radio_usage(
    *,
    frequency_mhz: Optional[float],
    bandwidth_mhz: Optional[float],
    emission: str,
    service_id: str,
    subservice_id: str,
    nature_of_service_id: str,
    has_satellite_id: bool,
    licence_type_name: str,
    licence_category_name: str,
    class_of_station_code: str,
    inferred_client_name: str,
    device_type: str,
    equipment_band: str,
) -> RadioUsageClassification:
    score: Dict[str, float] = {
        CLASS_MICROWAVE_LINK: 0.0,
        CLASS_P2P_LOW_CAPACITY: 0.0,
        CLASS_MOBILE_BROADBAND: 0.0,
        CLASS_POINT_TO_MULTIPOINT: 0.0,
        CLASS_SATELLITE: 0.0,
        CLASS_BROADCAST: 0.0,
    }
    reasons: Dict[str, List[str]] = {
        CLASS_MICROWAVE_LINK: [],
        CLASS_P2P_LOW_CAPACITY: [],
        CLASS_MOBILE_BROADBAND: [],
        CLASS_POINT_TO_MULTIPOINT: [],
        CLASS_SATELLITE: [],
        CLASS_BROADCAST: [],
    }

    lic_type = _norm_text(licence_type_name)
    lic_cat = _norm_text(licence_category_name)
    station = str(class_of_station_code or "").strip().upper()
    client = _norm_text(inferred_client_name)
    dev_type = str(device_type or "").strip().upper()
    equip = _norm_text(equipment_band)
    emission_bw_mhz = parse_emission_bandwidth_mhz(emission)
    sv_id = _norm_id(service_id)
    ss_id = _norm_id(subservice_id)
    nos_id = _norm_id(nature_of_service_id)

    is_fixed_ptp = "fixed" in lic_type and "point to point" in lic_cat
    is_fixed_ptmp = "fixed" in lic_type and "point to multipoint" in lic_cat
    is_mobile_licence = "land mobile" in lic_type or "mobile" in lic_cat
    is_broadcast = ("broadcast" in lic_type or "broadcast" in lic_cat or sv_id in BROADCAST_SERVICE_IDS)
    is_satellite = (
        has_satellite_id
        or "earth" in lic_type
        or "space" in lic_type
        or sv_id in SATELLITE_SERVICE_IDS
        or nos_id in {"ST"}
    )

    if is_fixed_ptp:
        score[CLASS_MICROWAVE_LINK] += 40.0
        reasons[CLASS_MICROWAVE_LINK].append("fixed point-to-point licence context")
        score[CLASS_P2P_LOW_CAPACITY] += 14.0
    if is_fixed_ptmp:
        score[CLASS_POINT_TO_MULTIPOINT] += 44.0
        reasons[CLASS_POINT_TO_MULTIPOINT].append("fixed point-to-multipoint licence context")
    if is_mobile_licence:
        score[CLASS_MOBILE_BROADBAND] += 38.0
        reasons[CLASS_MOBILE_BROADBAND].append("land-mobile licence context")
        score[CLASS_MICROWAVE_LINK] -= 12.0
        score[CLASS_P2P_LOW_CAPACITY] -= 6.0
    if is_broadcast:
        score[CLASS_BROADCAST] += 44.0
        reasons[CLASS_BROADCAST].append("broadcast licence context")
    if is_satellite:
        score[CLASS_SATELLITE] += 56.0
        reasons[CLASS_SATELLITE].append("satellite/earth-space context")
        score[CLASS_MICROWAVE_LINK] -= 10.0
        score[CLASS_MOBILE_BROADBAND] -= 10.0

    if ss_id in PTP_SUBSERVICE_IDS:
        score[CLASS_MICROWAVE_LINK] += 30.0
        score[CLASS_P2P_LOW_CAPACITY] += 10.0
        reasons[CLASS_MICROWAVE_LINK].append(f"subservice {ss_id} point-to-point")
    if ss_id in PTMP_SUBSERVICE_IDS:
        score[CLASS_POINT_TO_MULTIPOINT] += 36.0
        reasons[CLASS_POINT_TO_MULTIPOINT].append(f"subservice {ss_id} point-to-multipoint")
    if ss_id in MOBILE_SUBSERVICE_IDS:
        score[CLASS_MOBILE_BROADBAND] += 28.0
        reasons[CLASS_MOBILE_BROADBAND].append(f"subservice {ss_id} land-mobile")
    if ss_id in BROADCAST_SUBSERVICE_IDS:
        score[CLASS_BROADCAST] += 28.0
        reasons[CLASS_BROADCAST].append(f"subservice {ss_id} broadcast")
    if sv_id == "85" and ss_id == "875":
        score[CLASS_MOBILE_BROADBAND] += 24.0
        reasons[CLASS_MOBILE_BROADBAND].append("spectrum device registration context")

    if station in {"FX", "FA", "FL"}:
        score[CLASS_MICROWAVE_LINK] += 34.0
        score[CLASS_P2P_LOW_CAPACITY] += 10.0
        score[CLASS_POINT_TO_MULTIPOINT] += 8.0
        reasons[CLASS_MICROWAVE_LINK].append(f"class-of-station {station}")
    if station in {"FB", "FC", "ML"}:
        score[CLASS_MOBILE_BROADBAND] += 30.0
        reasons[CLASS_MOBILE_BROADBAND].append(f"class-of-station {station}")
    if station in {"AT", "BT"}:
        score[CLASS_BROADCAST] += 24.0
        reasons[CLASS_BROADCAST].append(f"class-of-station {station}")
    if station in {"MS", "MO"}:
        score[CLASS_SATELLITE] += 10.0

    if _in_any_band(frequency_mhz, MICROWAVE_FIXED_BANDS_MHZ):
        score[CLASS_MICROWAVE_LINK] += 30.0
        score[CLASS_POINT_TO_MULTIPOINT] += 8.0
        reasons[CLASS_MICROWAVE_LINK].append("frequency in fixed-service microwave ranges (RALI FX-aligned)")
    if _in_any_band(frequency_mhz, MOBILE_BANDS_MHZ):
        score[CLASS_MOBILE_BROADBAND] += 26.0
        reasons[CLASS_MOBILE_BROADBAND].append("frequency in Australian mobile allocation ranges")

    if frequency_mhz is not None:
        if frequency_mhz >= 6_000.0:
            score[CLASS_MICROWAVE_LINK] += 9.0
            score[CLASS_MOBILE_BROADBAND] -= 9.0
            score[CLASS_P2P_LOW_CAPACITY] -= 8.0
            score[CLASS_POINT_TO_MULTIPOINT] += 3.0
        elif frequency_mhz < 1_000.0:
            score[CLASS_P2P_LOW_CAPACITY] += 15.0
            score[CLASS_MICROWAVE_LINK] -= 8.0
            score[CLASS_POINT_TO_MULTIPOINT] -= 6.0

    if bandwidth_mhz is not None:
        if bandwidth_mhz >= 10.0:
            score[CLASS_MICROWAVE_LINK] += 12.0
            score[CLASS_MOBILE_BROADBAND] += 8.0
            score[CLASS_POINT_TO_MULTIPOINT] += 6.0
            score[CLASS_P2P_LOW_CAPACITY] -= 12.0
        elif bandwidth_mhz >= 3.0:
            score[CLASS_MICROWAVE_LINK] += 9.0
            score[CLASS_MOBILE_BROADBAND] += 4.0
            score[CLASS_POINT_TO_MULTIPOINT] += 5.0
        elif bandwidth_mhz <= 1.0:
            score[CLASS_P2P_LOW_CAPACITY] += 34.0
            score[CLASS_MOBILE_BROADBAND] -= 10.0
            score[CLASS_POINT_TO_MULTIPOINT] -= 8.0
            if bandwidth_mhz <= 0.2:
                score[CLASS_P2P_LOW_CAPACITY] += 12.0
                score[CLASS_MICROWAVE_LINK] -= 5.0

    if emission_bw_mhz is not None:
        if emission_bw_mhz >= 40.0:
            score[CLASS_MICROWAVE_LINK] += 12.0
            score[CLASS_MOBILE_BROADBAND] += 10.0
            score[CLASS_POINT_TO_MULTIPOINT] += 8.0
            score[CLASS_P2P_LOW_CAPACITY] -= 14.0
        elif emission_bw_mhz >= 5.0:
            score[CLASS_MICROWAVE_LINK] += 7.0
            score[CLASS_MOBILE_BROADBAND] += 7.0
            score[CLASS_POINT_TO_MULTIPOINT] += 5.0
            score[CLASS_P2P_LOW_CAPACITY] -= 10.0
        elif emission_bw_mhz <= 0.2:
            score[CLASS_P2P_LOW_CAPACITY] += 20.0
            score[CLASS_MOBILE_BROADBAND] -= 8.0
            score[CLASS_MICROWAVE_LINK] -= 4.0

    emission_text = _norm_text(emission)
    if "d7w" in emission_text or "w7d" in emission_text or "w7dew" in emission_text:
        score[CLASS_MICROWAVE_LINK] += 5.0
        score[CLASS_MOBILE_BROADBAND] += 4.0
    if "f3e" in emission_text or "f2d" in emission_text or "f9w" in emission_text:
        score[CLASS_P2P_LOW_CAPACITY] += 5.0

    if _contains_any(client, MOBILE_CLIENT_KEYWORDS):
        score[CLASS_MOBILE_BROADBAND] += 24.0
        reasons[CLASS_MOBILE_BROADBAND].append("carrier-like client identity")
    if _contains_any(client, UTILITY_CLIENT_KEYWORDS):
        score[CLASS_P2P_LOW_CAPACITY] += 14.0
        reasons[CLASS_P2P_LOW_CAPACITY].append("utility-network client context")

    if "microwave" in equip:
        score[CLASS_MICROWAVE_LINK] += 12.0
        score[CLASS_POINT_TO_MULTIPOINT] += 4.0
    if "lte" in equip or "nr" in equip or "5g" in equip:
        score[CLASS_MOBILE_BROADBAND] += 10.0
    if "satellite" in equip or "vsat" in equip:
        score[CLASS_SATELLITE] += 14.0
    if "broadcast" in equip:
        score[CLASS_BROADCAST] += 8.0

    if dev_type in {"T", "R"}:
        score[CLASS_MICROWAVE_LINK] += 2.0

    if _contains_any(client, ("abc", "sbs", "seven", "nine", "network ten")):
        score[CLASS_BROADCAST] += 14.0

    if is_satellite:
        score[CLASS_SATELLITE] += 10.0
    if is_broadcast:
        score[CLASS_BROADCAST] += 8.0

    ranked = sorted(score.items(), key=lambda kv: kv[1], reverse=True)
    top_label, top_score = ranked[0]
    runner_score = ranked[1][1] if len(ranked) > 1 else 0.0
    spread = max(top_score - runner_score, 0.0)

    if top_score < 24.0:
        rationale = "insufficient evidence for a specific radio usage class"
        return RadioUsageClassification(
            usage_class=CLASS_OTHER_UNKNOWN,
            usage_family=_usage_family_from_class(CLASS_OTHER_UNKNOWN),
            usage_subclass="unknown",
            confidence=0.35,
            rationale=rationale,
            rule_hits="low_signal",
        )

    confidence = 0.45 + min(top_score, 110.0) / 220.0 + spread / 140.0
    confidence = max(0.35, min(0.99, confidence))
    label_reasons = reasons.get(top_label, [])
    rationale = "; ".join(label_reasons[:3]) if label_reasons else "scored by mixed context/frequency heuristics"
    rule_hits = "|".join(label_reasons[:4]) if label_reasons else "mixed_heuristics"

    usage_subclass = "general"
    if top_label == CLASS_MICROWAVE_LINK:
        usage_subclass = "fixed_point_to_point"
    elif top_label == CLASS_P2P_LOW_CAPACITY:
        usage_subclass = "low_capacity_data_radio"
    elif top_label == CLASS_POINT_TO_MULTIPOINT:
        usage_subclass = "fixed_point_to_multipoint"
    elif top_label == CLASS_MOBILE_BROADBAND:
        if operator_hint := infer_mobile_operator_group(inferred_client_name):
            usage_subclass = "public_mobile_ran" if operator_hint in {"Telstra", "Optus", "TPG Telecom (Vodafone)"} else "private_mobile_or_fwa"
    elif top_label == CLASS_BROADCAST:
        usage_subclass = "broadcast_tx_or_stl"
    elif top_label == CLASS_SATELLITE:
        usage_subclass = "satellite_earth_or_space"

    return RadioUsageClassification(
        usage_class=top_label,
        usage_family=_usage_family_from_class(top_label),
        usage_subclass=usage_subclass,
        confidence=round(confidence, 3),
        rationale=rationale,
        rule_hits=rule_hits,
    )
