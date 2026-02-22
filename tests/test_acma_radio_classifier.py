from __future__ import annotations

import unittest

from acma_radio_classifier import (
    CLASS_BROADCAST,
    CLASS_MICROWAVE_LINK,
    CLASS_MOBILE_BROADBAND,
    CLASS_OTHER_UNKNOWN,
    CLASS_P2P_LOW_CAPACITY,
    CLASS_POINT_TO_MULTIPOINT,
    CLASS_SATELLITE,
    classify_radio_usage,
    infer_mobile_operator_group,
    infer_mobile_technology_profile,
    normalize_bandwidth_mhz,
    normalize_bandwidth_mhz_details,
    normalize_frequency_mhz,
)


class TestRadioClassifierNormalization(unittest.TestCase):
    def test_normalize_frequency_handles_hz_and_mhz(self) -> None:
        self.assertAlmostEqual(normalize_frequency_mhz(1_850_000_000), 1850.0, places=3)
        self.assertAlmostEqual(normalize_frequency_mhz(6000), 6000.0, places=3)

    def test_normalize_bandwidth_handles_hz_and_mhz(self) -> None:
        self.assertAlmostEqual(normalize_bandwidth_mhz(10_000_000), 10.0, places=3)
        self.assertAlmostEqual(normalize_bandwidth_mhz(20), 20.0, places=3)

    def test_normalize_bandwidth_uses_emission_for_khz_encoded_mhz(self) -> None:
        detail = normalize_bandwidth_mhz_details(19200, emission="19M2W7DEW")
        self.assertAlmostEqual(float(detail.bandwidth_mhz or 0.0), 19.2, places=3)
        self.assertTrue(str(detail.source).startswith("from_khz_emission_aligned"))

    def test_normalize_bandwidth_ambiguous_defaults_to_hz_without_emission(self) -> None:
        detail = normalize_bandwidth_mhz_details(12500, emission="")
        self.assertAlmostEqual(float(detail.bandwidth_mhz or 0.0), 0.0125, places=6)
        self.assertEqual(detail.source, "from_hz_ambiguous_default")


class TestRadioClassifierHeuristics(unittest.TestCase):
    def test_classifies_microwave_link(self) -> None:
        result = classify_radio_usage(
            frequency_mhz=6000.0,
            bandwidth_mhz=20.0,
            emission="20M0W7D",
            service_id="2",
            subservice_id="203",
            nature_of_service_id="",
            has_satellite_id=False,
            licence_type_name="Fixed",
            licence_category_name="Point to Point",
            class_of_station_code="FX",
            inferred_client_name="TasNetworks Pty Ltd",
            device_type="T",
            equipment_band="",
        )
        self.assertEqual(result.usage_class, CLASS_MICROWAVE_LINK)
        self.assertGreater(result.confidence, 0.6)

    def test_classifies_mobile_network(self) -> None:
        result = classify_radio_usage(
            frequency_mhz=1850.0,
            bandwidth_mhz=10.0,
            emission="10M0W7D",
            service_id="3",
            subservice_id="304",
            nature_of_service_id="",
            has_satellite_id=False,
            licence_type_name="Land Mobile",
            licence_category_name="Land Mobile System - > 30MHz",
            class_of_station_code="FB",
            inferred_client_name="Telstra Corporation Ltd",
            device_type="T",
            equipment_band="LTE",
        )
        self.assertEqual(result.usage_class, CLASS_MOBILE_BROADBAND)
        self.assertGreater(result.confidence, 0.6)

    def test_classifies_low_capacity_p2p(self) -> None:
        result = classify_radio_usage(
            frequency_mhz=450.0,
            bandwidth_mhz=0.025,
            emission="16K0F3E",
            service_id="2",
            subservice_id="203",
            nature_of_service_id="",
            has_satellite_id=False,
            licence_type_name="Fixed",
            licence_category_name="Point to Point",
            class_of_station_code="FX",
            inferred_client_name="TasNetworks",
            device_type="T",
            equipment_band="",
        )
        self.assertEqual(result.usage_class, CLASS_P2P_LOW_CAPACITY)
        self.assertGreater(result.confidence, 0.55)

    def test_classifies_point_to_multipoint(self) -> None:
        result = classify_radio_usage(
            frequency_mhz=5800.0,
            bandwidth_mhz=20.0,
            emission="20M0W7D",
            service_id="2",
            subservice_id="200",
            nature_of_service_id="",
            has_satellite_id=False,
            licence_type_name="Fixed",
            licence_category_name="Point to Multipoint",
            class_of_station_code="FX",
            inferred_client_name="Utility Network Pty Ltd",
            device_type="T",
            equipment_band="",
        )
        self.assertEqual(result.usage_class, CLASS_POINT_TO_MULTIPOINT)
        self.assertEqual(result.usage_family, "fixed")

    def test_classifies_satellite(self) -> None:
        result = classify_radio_usage(
            frequency_mhz=14250.0,
            bandwidth_mhz=36.0,
            emission="36M0W7D",
            service_id="9",
            subservice_id="",
            nature_of_service_id="ST",
            has_satellite_id=True,
            licence_type_name="Earth",
            licence_category_name="",
            class_of_station_code="",
            inferred_client_name="Viasat Australia",
            device_type="T",
            equipment_band="VSAT",
        )
        self.assertEqual(result.usage_class, CLASS_SATELLITE)
        self.assertEqual(result.usage_family, "satellite")

    def test_classifies_broadcast(self) -> None:
        result = classify_radio_usage(
            frequency_mhz=650.0,
            bandwidth_mhz=7.0,
            emission="7M00W7D",
            service_id="1",
            subservice_id="109",
            nature_of_service_id="",
            has_satellite_id=False,
            licence_type_name="Broadcasting",
            licence_category_name="Commercial Television",
            class_of_station_code="BT",
            inferred_client_name="Network Ten",
            device_type="T",
            equipment_band="Broadcast",
        )
        self.assertEqual(result.usage_class, CLASS_BROADCAST)
        self.assertEqual(result.usage_family, "broadcast")

    def test_low_signal_returns_other_unknown(self) -> None:
        result = classify_radio_usage(
            frequency_mhz=None,
            bandwidth_mhz=None,
            emission="",
            service_id="",
            subservice_id="",
            nature_of_service_id="",
            has_satellite_id=False,
            licence_type_name="",
            licence_category_name="",
            class_of_station_code="",
            inferred_client_name="",
            device_type="",
            equipment_band="",
        )
        self.assertEqual(result.usage_class, CLASS_OTHER_UNKNOWN)
        self.assertEqual(result.usage_family, "other")
        self.assertEqual(result.usage_subclass, "unknown")

    def test_mobile_profile_n78_is_5g(self) -> None:
        profile = infer_mobile_technology_profile(
            frequency_mhz=3500.0,
            bandwidth_mhz=80.0,
            usage_class=CLASS_MOBILE_BROADBAND,
            class_of_station_code="FB",
            inferred_client_name="Optus Mobile Pty Ltd",
            equipment_band="NR",
            licence_type_name="Land Mobile",
            licence_category_name="Land Mobile System - > 30MHz",
        )
        self.assertEqual(profile.operator_group, "Optus")
        self.assertIn("n78", profile.band_label)
        self.assertIn("5G", profile.generation_guess)
        self.assertGreater(profile.tech_confidence, 0.7)

    def test_mobile_profile_1800_is_lte_or_dss(self) -> None:
        profile = infer_mobile_technology_profile(
            frequency_mhz=1845.0,
            bandwidth_mhz=10.0,
            usage_class=CLASS_MOBILE_BROADBAND,
            class_of_station_code="FB",
            inferred_client_name="Telstra Corporation Ltd",
            equipment_band="LTE",
            licence_type_name="Land Mobile",
            licence_category_name="Land Mobile System - > 30MHz",
        )
        self.assertEqual(profile.operator_group, "Telstra")
        self.assertIn("1800", profile.band_label)
        self.assertTrue("4G" in profile.generation_guess or "5G" in profile.generation_guess)

    def test_operator_group_mapping(self) -> None:
        self.assertEqual(infer_mobile_operator_group("Vodafone Hutchison Australia"), "TPG Telecom (Vodafone)")
        self.assertEqual(infer_mobile_operator_group("TPG Telecom Limited"), "TPG Telecom (Vodafone)")


if __name__ == "__main__":
    unittest.main()
