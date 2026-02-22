from __future__ import annotations

import sqlite3
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import acma_backend


class TestIdentifierValidation(unittest.TestCase):
    def test_validate_identifier_accepts_valid(self) -> None:
        self.assertEqual(acma_backend._validate_identifier("Acma_Table_1", "x"), "acma_table_1")

    def test_validate_identifier_rejects_invalid(self) -> None:
        with self.assertRaises(ValueError):
            acma_backend._validate_identifier("1bad-name", "x")


class TestCanonicalReferenceFrames(unittest.TestCase):
    def test_canonical_site_ref_df_assigns_fallback_ids(self) -> None:
        src = pd.DataFrame(
            [
                {"ACMA_SITE_ID": "100", "SITE_NAME": "Alpha"},
                {"ACMA_SITE_ID": "200", "SITE_NAME": "Beta"},
            ]
        )
        out = acma_backend._canonical_site_ref_df(src)
        self.assertEqual(list(out.columns), [
            "internal_site_id",
            "acma_site_id",
            "site_name",
            "site_alias",
            "state",
            "region",
            "owner",
            "notes",
        ])
        self.assertEqual(out["internal_site_id"].tolist(), ["SITE_1", "SITE_2"])
        self.assertEqual(out["acma_site_id"].tolist(), ["100", "200"])

    def test_canonical_link_ref_df_assigns_fallback_ids(self) -> None:
        src = pd.DataFrame(
            [
                {"LICENCE_NO": "L1", "SITE_A_ACMA_ID": "A", "SITE_B_ACMA_ID": "B"},
                {"LICENCE_NO": "L2", "SITE_A_ACMA_ID": "C", "SITE_B_ACMA_ID": "D"},
            ]
        )
        out = acma_backend._canonical_link_ref_df(src)
        self.assertEqual(out["internal_link_id"].tolist(), ["LINK_1", "LINK_2"])
        self.assertEqual(out["licence_no"].tolist(), ["L1", "L2"])


class TestDateParsing(unittest.TestCase):
    def test_parse_expiry_timestamp_iso_no_dayfirst_warning(self) -> None:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            ts = acma_backend._parse_expiry_timestamp("2026-11-17")
        self.assertTrue(pd.notna(ts))
        self.assertEqual(str(ts.date()), "2026-11-17")
        self.assertFalse(
            any("dayfirst=True was specified" in str(w.message) for w in caught),
            "ISO parsing should not emit dayfirst warnings",
        )

    def test_parse_expiry_timestamp_dayfirst_fallback(self) -> None:
        ts = acma_backend._parse_expiry_timestamp("17/11/2026")
        self.assertTrue(pd.notna(ts))
        self.assertEqual(str(ts.date()), "2026-11-17")


class TestOpsEnrichment(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self._seed_acma_tables(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    def _seed_acma_tables(self, conn: sqlite3.Connection) -> None:
        pd.DataFrame(
            [
                {"SITE_ID": "S1", "NAME": "Alpha", "STATE": "TAS", "LATITUDE": "-42.88", "LONGITUDE": "147.33"},
                {"SITE_ID": "S2", "NAME": "Beta", "STATE": "TAS", "LATITUDE": "-42.89", "LONGITUDE": "147.34"},
                {"SITE_ID": "S3", "NAME": "Gamma", "STATE": "TAS", "LATITUDE": "-42.90", "LONGITUDE": "147.35"},
            ]
        ).to_sql("acma_site", conn, if_exists="replace", index=False)

        pd.DataFrame(
            [
                {"SITE_ID": "S1", "LICENCE_NO": "L1", "CLIENT_NO": "C1"},
                {"SITE_ID": "S2", "LICENCE_NO": "L1", "CLIENT_NO": "C1"},
                {"SITE_ID": "S2", "LICENCE_NO": "L2", "CLIENT_NO": "C2"},
                {"SITE_ID": "S3", "LICENCE_NO": "L2", "CLIENT_NO": "C2"},
                {"SITE_ID": "S1", "LICENCE_NO": "L3", "CLIENT_NO": "C3"},
            ]
        ).to_sql("acma_site_clients", conn, if_exists="replace", index=False)

        pd.DataFrame(
            [
                {"CLIENT_NO": "C1", "LICENCEE": "TasNetworks Pty Ltd", "TRADING_NAME": "TasNetworks"},
                {"CLIENT_NO": "C2", "LICENCEE": "Aurora Energy Pty Ltd", "TRADING_NAME": "Aurora"},
                {"CLIENT_NO": "C3", "LICENCEE": "Telstra Corporation Ltd", "TRADING_NAME": "Telstra"},
            ]
        ).to_sql("acma_clients", conn, if_exists="replace", index=False)

        pd.DataFrame(
            [
                {
                    "LICENCE_NO": "L1",
                    "DATE_OF_EXPIRY": "2030-01-01",
                    "LICENCE_TYPE_NAME": "Fixed",
                    "LICENCE_CATEGORY_NAME": "Point to Point",
                },
                {
                    "LICENCE_NO": "L2",
                    "DATE_OF_EXPIRY": "2020-01-01",
                    "LICENCE_TYPE_NAME": "Fixed",
                    "LICENCE_CATEGORY_NAME": "Point to Point",
                },
                {
                    "LICENCE_NO": "L3",
                    "DATE_OF_EXPIRY": "",
                    "LICENCE_TYPE_NAME": "Land Mobile",
                    "LICENCE_CATEGORY_NAME": "Land Mobile System - > 30MHz",
                },
            ]
        ).to_sql("acma_licence", conn, if_exists="replace", index=False)

        pd.DataFrame(
            [
                {
                    "SITE_ID": "S1",
                    "LICENCE_NO": "L1",
                    "DEVICE_ID": "D1",
                    "DEVICE_TYPE": "T",
                    "FREQUENCY": "6000",
                    "BANDWIDTH": "20",
                    "POLARISATION": "V",
                    "EIRP": "40",
                    "EIRP_UNIT": "dBm",
                    "TRANSMITTER_POWER": "30",
                    "TRANSMITTER_POWER_UNIT": "dBm",
                    "RECEIVER_THRESHOLD": "-90",
                    "ANTENNA_ID": "A1",
                    "AZIMUTH": "45",
                    "HEIGHT": "30",
                    "CLASS_OF_STATION_CODE": "FX",
                },
                {
                    "SITE_ID": "S2",
                    "LICENCE_NO": "L1",
                    "DEVICE_ID": "D2",
                    "DEVICE_TYPE": "R",
                    "FREQUENCY": "6000",
                    "BANDWIDTH": "20",
                    "POLARISATION": "V",
                    "EIRP": "",
                    "EIRP_UNIT": "",
                    "TRANSMITTER_POWER": "",
                    "TRANSMITTER_POWER_UNIT": "",
                    "RECEIVER_THRESHOLD": "-92",
                    "ANTENNA_ID": "A2",
                    "AZIMUTH": "225",
                    "HEIGHT": "32",
                    "CLASS_OF_STATION_CODE": "FX",
                },
                {
                    "SITE_ID": "S2",
                    "LICENCE_NO": "L2",
                    "DEVICE_ID": "D3",
                    "DEVICE_TYPE": "T",
                    "FREQUENCY": "11000",
                    "BANDWIDTH": "14",
                    "POLARISATION": "H",
                    "EIRP": "38",
                    "EIRP_UNIT": "dBm",
                    "TRANSMITTER_POWER": "28",
                    "TRANSMITTER_POWER_UNIT": "dBm",
                    "RECEIVER_THRESHOLD": "-95",
                    "ANTENNA_ID": "A3",
                    "AZIMUTH": "180",
                    "HEIGHT": "25",
                    "CLASS_OF_STATION_CODE": "FX",
                },
                {
                    "SITE_ID": "S3",
                    "LICENCE_NO": "L2",
                    "DEVICE_ID": "D4",
                    "DEVICE_TYPE": "R",
                    "FREQUENCY": "11000",
                    "BANDWIDTH": "14",
                    "POLARISATION": "H",
                    "EIRP": "",
                    "EIRP_UNIT": "",
                    "TRANSMITTER_POWER": "",
                    "TRANSMITTER_POWER_UNIT": "",
                    "RECEIVER_THRESHOLD": "-96",
                    "ANTENNA_ID": "A4",
                    "AZIMUTH": "0",
                    "HEIGHT": "28",
                    "CLASS_OF_STATION_CODE": "FX",
                },
                {
                    "SITE_ID": "S1",
                    "LICENCE_NO": "L3",
                    "DEVICE_ID": "D5",
                    "DEVICE_TYPE": "T",
                    "FREQUENCY": "1850000000",
                    "BANDWIDTH": "10000000",
                    "POLARISATION": "",
                    "EIRP": "55",
                    "EIRP_UNIT": "dBm",
                    "TRANSMITTER_POWER": "35",
                    "TRANSMITTER_POWER_UNIT": "dBm",
                    "RECEIVER_THRESHOLD": "-100",
                    "ANTENNA_ID": "A5",
                    "AZIMUTH": "90",
                    "HEIGHT": "26",
                    "CLASS_OF_STATION_CODE": "FB",
                    "EMISSION": "10M0W7D",
                },
                {
                    "SITE_ID": "S1",
                    "LICENCE_NO": "L3",
                    "DEVICE_ID": "D6",
                    "DEVICE_TYPE": "T",
                    "FREQUENCY": "2351000000",
                    "BANDWIDTH": "19200",
                    "POLARISATION": "",
                    "EIRP": "50",
                    "EIRP_UNIT": "dBm",
                    "TRANSMITTER_POWER": "30",
                    "TRANSMITTER_POWER_UNIT": "dBm",
                    "RECEIVER_THRESHOLD": "-98",
                    "ANTENNA_ID": "A6",
                    "AZIMUTH": "120",
                    "HEIGHT": "27",
                    "CLASS_OF_STATION_CODE": "FB",
                    "EMISSION": "19M2W7DEW",
                },
            ]
        ).to_sql("acma_device_details", conn, if_exists="replace", index=False)

    def test_run_ops_enrichment_creates_ops_tables(self) -> None:
        site_ref_df = pd.DataFrame(
            [
                {"INTERNAL_SITE_ID": "INT_A", "ACMA_SITE_ID": "S1", "SITE_NAME": "Alpha"},
                {"INTERNAL_SITE_ID": "INT_B", "SITE_NAME": "Beta"},  # should map by name
            ]
        )
        link_ref_df = pd.DataFrame(
            [
                {"INTERNAL_LINK_ID": "LINK_INT_1", "LICENCE_NO": "L1"},
            ]
        )

        base = Path("tests") / "_tmp"
        base.mkdir(parents=True, exist_ok=True)
        site_path = base / "site_ref.csv"
        link_path = base / "link_ref.csv"
        try:
            site_ref_df.to_csv(site_path, index=False)
            link_ref_df.to_csv(link_path, index=False)

            stats = acma_backend.run_ops_enrichment(
                self.conn,
                prefix="acma",
                site_ref_csv=site_path,
                link_ref_csv=link_path,
            )
            self.conn.commit()
        finally:
            pass

        self.assertGreaterEqual(stats["ops_site_refs"], 2)
        self.assertGreaterEqual(stats["ops_link_refs"], 1)
        self.assertGreaterEqual(stats["ops_links_inferred"], 2)
        self.assertGreaterEqual(stats["ops_licence_status"], 2)
        self.assertIn("ops_device_status", stats)
        self.assertIn("ops_radio_classification", stats)
        self.assertIn("ops_link_fact", stats)
        self.assertIn("ops_link_licence", stats)
        self.assertIn("ops_site_intel", stats)

        inferred = pd.read_sql_query("SELECT * FROM ops_link_inferred", self.conn)
        self.assertIn("confidence", inferred.columns)
        self.assertIn("mapping_status", inferred.columns)
        self.assertIn("inferred_client_no", inferred.columns)
        self.assertIn("inferred_client_name", inferred.columns)
        self.assertTrue((inferred["site_count"] >= 2).any())
        l1_inferred = inferred[inferred["licence_no"].astype(str) == "L1"]
        self.assertFalse(l1_inferred.empty)
        self.assertTrue(l1_inferred["inferred_client_name"].astype(str).str.contains("TasNetworks").any())

        licences = pd.read_sql_query("SELECT * FROM ops_licence_status", self.conn)
        self.assertIn("expiry_bucket", licences.columns)
        self.assertIn("mapping_status", licences.columns)
        self.assertIn("inferred_client_no", licences.columns)
        self.assertIn("inferred_client_name", licences.columns)
        self.assertTrue((licences["expiry_bucket"] == "expired").any())
        l2_lic = licences[licences["licence_no"].astype(str) == "L2"]
        self.assertFalse(l2_lic.empty)
        self.assertTrue(l2_lic["inferred_client_name"].astype(str).str.contains("Aurora").any())

        devices = pd.read_sql_query("SELECT * FROM ops_device_status", self.conn)
        self.assertIn("inferred_client_no", devices.columns)
        self.assertIn("inferred_client_name", devices.columns)
        self.assertIn("radio_usage_class", devices.columns)
        self.assertIn("radio_usage_family", devices.columns)
        self.assertIn("radio_usage_subclass", devices.columns)
        self.assertIn("radio_usage_confidence", devices.columns)
        self.assertIn("mobile_operator_guess", devices.columns)
        self.assertIn("mobile_band_label", devices.columns)
        self.assertIn("mobile_generation_guess", devices.columns)
        self.assertIn("bandwidth_norm_source", devices.columns)
        self.assertIn("emission_bandwidth_mhz", devices.columns)
        self.assertIn("bandwidth_emission_relative_error", devices.columns)
        self.assertIn("service_id_context", devices.columns)
        self.assertIn("subservice_id_context", devices.columns)
        self.assertIn("nature_of_service_id", devices.columns)
        self.assertEqual(len(devices), 6)
        d1 = devices[devices["DEVICE_ID"].astype(str) == "D1"]
        self.assertFalse(d1.empty)
        self.assertTrue(d1["inferred_client_name"].astype(str).str.contains("TasNetworks").any())
        self.assertTrue(d1["radio_usage_class"].astype(str).str.contains("microwave_link").any())
        d5 = devices[devices["DEVICE_ID"].astype(str) == "D5"]
        self.assertFalse(d5.empty)
        self.assertTrue(d5["radio_usage_class"].astype(str).str.contains("mobile_3g_4g_5g").any())
        self.assertTrue(d5["radio_usage_family"].astype(str).str.contains("mobile").any())
        self.assertTrue(d5["mobile_operator_guess"].astype(str).str.contains("Telstra").any())
        self.assertTrue(d5["mobile_generation_guess"].astype(str).str.contains("4G|5G", regex=True).any())
        d6 = devices[devices["DEVICE_ID"].astype(str) == "D6"]
        self.assertFalse(d6.empty)
        self.assertTrue(d6["radio_usage_class"].astype(str).str.contains("mobile_3g_4g_5g").any())
        self.assertTrue(
            pd.to_numeric(d6["bandwidth_mhz_norm"], errors="coerce").between(19.19, 19.21).any()
        )
        self.assertTrue(
            d6["bandwidth_norm_source"].astype(str).str.contains("from_khz_emission_aligned").any()
        )

        radio_cls = pd.read_sql_query("SELECT * FROM ops_radio_classification", self.conn)
        self.assertIn("radio_usage_class", radio_cls.columns)
        self.assertIn("radio_usage_family", radio_cls.columns)
        self.assertIn("radio_usage_subclass", radio_cls.columns)
        self.assertIn("classifier_version", radio_cls.columns)
        self.assertIn("mobile_operator_guess", radio_cls.columns)
        self.assertIn("mobile_generation_guess", radio_cls.columns)
        self.assertIn("bandwidth_norm_source", radio_cls.columns)
        self.assertIn("emission_bandwidth_mhz", radio_cls.columns)
        self.assertEqual(len(radio_cls), 6)

        link_fact = pd.read_sql_query("SELECT * FROM ops_link_fact", self.conn)
        self.assertIn("path_km", link_fact.columns)
        self.assertIn("bearing_ab_deg", link_fact.columns)
        self.assertIn("channel_count", link_fact.columns)
        self.assertIn("mapping_confidence_score", link_fact.columns)
        self.assertIn("renewal_risk", link_fact.columns)
        self.assertIn("mw_above_5ghz", link_fact.columns)
        self.assertIn("mw_band_nominal_ghz", link_fact.columns)
        self.assertIn("mw_band_class", link_fact.columns)
        self.assertIn("mw_band_profile", link_fact.columns)
        self.assertGreaterEqual(len(link_fact), 2)
        s1_s2 = link_fact[
            (
                link_fact["site_a_id"].astype(str).eq("S1")
                & link_fact["site_b_id"].astype(str).eq("S2")
            )
            | (
                link_fact["site_a_id"].astype(str).eq("S2")
                & link_fact["site_b_id"].astype(str).eq("S1")
            )
        ]
        self.assertFalse(s1_s2.empty)
        self.assertTrue(pd.to_numeric(s1_s2["path_km"], errors="coerce").gt(0).any())
        self.assertTrue(pd.to_numeric(s1_s2["channel_count"], errors="coerce").ge(1).any())
        self.assertTrue(pd.to_numeric(s1_s2["mw_above_5ghz"], errors="coerce").ge(1).any())
        self.assertTrue(s1_s2["mw_band_class"].astype(str).str.contains("6_8ghz|10_15ghz").any())

        link_lic = pd.read_sql_query("SELECT * FROM ops_link_licence", self.conn)
        self.assertIn("link_fact_id", link_lic.columns)
        self.assertIn("licence_no", link_lic.columns)
        self.assertIn("days_to_expiry", link_lic.columns)
        self.assertIn("renewal_risk", link_lic.columns)
        self.assertIn("mw_above_5ghz", link_lic.columns)
        self.assertIn("mw_band_class", link_lic.columns)
        self.assertGreaterEqual(len(link_lic), 2)

        site_intel = pd.read_sql_query("SELECT * FROM ops_site_intel", self.conn)
        self.assertIn("site_id", site_intel.columns)
        self.assertIn("antenna_count", site_intel.columns)
        self.assertIn("active_link_degree", site_intel.columns)
        self.assertIn("co_channel_density", site_intel.columns)
        self.assertIn("congestion_risk", site_intel.columns)
        s2 = site_intel[site_intel["site_id"].astype(str) == "S2"]
        self.assertFalse(s2.empty)
        self.assertGreaterEqual(int(s2.iloc[0]["active_link_degree"]), 2)

        unresolved = pd.read_sql_query("SELECT * FROM ops_unresolved_queue", self.conn)
        self.assertIn("issue_code", unresolved.columns)
        self.assertIn("created_at_utc", unresolved.columns)


class TestClassificationContext(unittest.TestCase):
    def test_build_licence_context_lookup_includes_service_and_subservice(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            pd.DataFrame(
                [
                    {
                        "LICENCE_NO": "L100",
                        "LICENCE_TYPE_NAME": "Fixed",
                        "LICENCE_CATEGORY_NAME": "Point to Multipoint",
                        "SV_ID": "2",
                        "SS_ID": "200",
                    }
                ]
            ).to_sql("acma_licence", conn, if_exists="replace", index=False)
            out = acma_backend._build_licence_context_lookup(conn, prefix="acma")
            self.assertIn("L100", out)
            self.assertEqual(out["L100"].get("licence_type_name"), "Fixed")
            self.assertEqual(out["L100"].get("licence_category_name"), "Point to Multipoint")
            self.assertEqual(out["L100"].get("service_id"), "2")
            self.assertEqual(out["L100"].get("subservice_id"), "200")
        finally:
            conn.close()


class TestSqliteCompatibility(unittest.TestCase):
    def _build_seeded_conn(self, *, with_meta: bool, classifier_version: str = "") -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:")
        prefix = "acma"
        pd.DataFrame(columns=["SITE_ID"]).to_sql(f"{prefix}_site", conn, if_exists="replace", index=False)
        pd.DataFrame(columns=["SITE_ID"]).to_sql(f"{prefix}_device_details", conn, if_exists="replace", index=False)
        pd.DataFrame(columns=["SITE_ID"]).to_sql(f"{prefix}_site_clients", conn, if_exists="replace", index=False)

        for table_name in [
            acma_backend.OPS_SITE_REF_TABLE,
            acma_backend.OPS_LINK_REF_TABLE,
            acma_backend.OPS_SITE_RECON_TABLE,
            acma_backend.OPS_LINK_INFERRED_TABLE,
            acma_backend.OPS_LICENCE_STATUS_TABLE,
            acma_backend.OPS_DEVICE_STATUS_TABLE,
            acma_backend.OPS_RADIO_CLASS_TABLE,
            acma_backend.OPS_LINK_FACT_TABLE,
            acma_backend.OPS_LINK_LICENCE_TABLE,
            acma_backend.OPS_SITE_INTEL_TABLE,
            acma_backend.OPS_UNRESOLVED_TABLE,
        ]:
            pd.DataFrame(columns=["id"]).to_sql(table_name, conn, if_exists="replace", index=False)

        if with_meta:
            meta_rows = [
                {"meta_key": "app_version", "meta_value": str(acma_backend.APP_VERSION)},
                {
                    "meta_key": "data_compat_version",
                    "meta_value": str(acma_backend.APP_DATA_COMPAT_VERSION),
                },
                {
                    "meta_key": "classifier_version",
                    "meta_value": classifier_version or str(acma_backend.CLASSIFIER_VERSION),
                },
                {"meta_key": "table_prefix", "meta_value": "acma"},
            ]
            pd.DataFrame(meta_rows).to_sql(
                acma_backend.OPS_APP_META_TABLE,
                conn,
                if_exists="replace",
                index=False,
            )
        return conn

    def test_check_sqlite_compatibility_requires_meta_table(self) -> None:
        conn = self._build_seeded_conn(with_meta=False)
        try:
            with patch("acma_backend.sqlite3.connect", return_value=conn):
                out = acma_backend.check_sqlite_compatibility(Path("README.md"), "acma")
            self.assertFalse(bool(out.get("compatible")))
            errors = [str(x) for x in out.get("errors", [])]
            self.assertTrue(any("Missing compatibility metadata" in e for e in errors))
        finally:
            conn.close()

    def test_check_sqlite_compatibility_detects_classifier_mismatch(self) -> None:
        conn = self._build_seeded_conn(with_meta=True, classifier_version="old_classifier_v0")
        try:
            with patch("acma_backend.sqlite3.connect", return_value=conn):
                out = acma_backend.check_sqlite_compatibility(Path("README.md"), "acma")
            self.assertFalse(bool(out.get("compatible")))
            errors = [str(x) for x in out.get("errors", [])]
            self.assertTrue(any("Classifier version mismatch" in e for e in errors))
        finally:
            conn.close()

    def test_check_sqlite_compatibility_ok_when_meta_matches(self) -> None:
        conn = self._build_seeded_conn(with_meta=True, classifier_version=str(acma_backend.CLASSIFIER_VERSION))
        try:
            with patch("acma_backend.sqlite3.connect", return_value=conn):
                out = acma_backend.check_sqlite_compatibility(Path("README.md"), "acma")
            self.assertTrue(bool(out.get("compatible")))
        finally:
            conn.close()

    def test_classify_device_rows_uses_licence_context_when_sv_ss_missing(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            pd.DataFrame(
                [
                    {
                        "LICENCE_NO": "L200",
                        "LICENCE_TYPE_NAME": "Fixed",
                        "LICENCE_CATEGORY_NAME": "Point to Multipoint",
                        "SV_ID": "2",
                        "SS_ID": "200",
                    },
                    {
                        "LICENCE_NO": "L201",
                        "LICENCE_TYPE_NAME": "Earth",
                        "LICENCE_CATEGORY_NAME": "",
                        "SV_ID": "9",
                        "SS_ID": "",
                    },
                ]
            ).to_sql("acma_licence", conn, if_exists="replace", index=False)
            device_df = pd.DataFrame(
                [
                    {
                        "SITE_ID": "S1",
                        "LICENCE_NO": "L200",
                        "DEVICE_ID": "DX1",
                        "CLASS_OF_STATION_CODE": "FX",
                        "FREQUENCY": "5800000000",
                        "BANDWIDTH": "20000000",
                        "EMISSION": "20M0W7D",
                        "inferred_client_name": "Utility Co",
                    },
                    {
                        "SITE_ID": "S2",
                        "LICENCE_NO": "L201",
                        "DEVICE_ID": "DX2",
                        "CLASS_OF_STATION_CODE": "",
                        "FREQUENCY": "14250000000",
                        "BANDWIDTH": "36000000",
                        "EMISSION": "36M0W7D",
                        "SA_ID": "SAT-1",
                        "inferred_client_name": "Space Operator",
                    },
                ]
            )
            out = acma_backend._classify_device_status_rows(conn, prefix="acma", device_df=device_df)
            self.assertIn("service_id_context", out.columns)
            self.assertIn("subservice_id_context", out.columns)
            self.assertIn("radio_usage_family", out.columns)
            self.assertIn("radio_usage_subclass", out.columns)

            ptmp = out[out["DEVICE_ID"].astype(str) == "DX1"]
            self.assertFalse(ptmp.empty)
            self.assertTrue(ptmp["service_id_context"].astype(str).str.contains("^2$", regex=True).any())
            self.assertTrue(ptmp["subservice_id_context"].astype(str).str.contains("^200$", regex=True).any())
            self.assertTrue(ptmp["radio_usage_class"].astype(str).str.contains("point_to_multipoint_data").any())
            self.assertTrue(ptmp["radio_usage_family"].astype(str).str.contains("^fixed$").any())

            sat = out[out["DEVICE_ID"].astype(str) == "DX2"]
            self.assertFalse(sat.empty)
            self.assertTrue(sat["service_id_context"].astype(str).str.contains("^9$", regex=True).any())
            self.assertTrue(sat["radio_usage_class"].astype(str).str.contains("satellite_space").any())
            self.assertTrue(sat["radio_usage_family"].astype(str).str.contains("^satellite$").any())
        finally:
            conn.close()

    def test_classify_device_rows_handles_case_variant_nature_of_service_id(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            pd.DataFrame(
                [
                    {
                        "LICENCE_NO": "L300",
                        "LICENCE_TYPE_NAME": "Land Mobile",
                        "LICENCE_CATEGORY_NAME": "Land Mobile System - > 30MHz",
                    }
                ]
            ).to_sql("acma_licence", conn, if_exists="replace", index=False)
            device_df = pd.DataFrame(
                [
                    {
                        "SITE_ID": "S1",
                        "LICENCE_NO": "L300",
                        "DEVICE_ID": "D300",
                        "CLASS_OF_STATION_CODE": "FB",
                        "FREQUENCY": "850000000",
                        "BANDWIDTH": "5000000",
                        "EMISSION": "5M00W7D",
                        "NATURE_OF_SERVICE_ID": "10",
                        "inferred_client_name": "Carrier Example",
                    }
                ]
            )
            out = acma_backend._classify_device_status_rows(conn, prefix="acma", device_df=device_df)
            self.assertIn("nature_of_service_id", out.columns)
            self.assertNotIn("NATURE_OF_SERVICE_ID", out.columns)
            # SQLite identifiers are case-insensitive; ensure no case-variant duplicates remain.
            upper_cols = [str(c).upper() for c in out.columns]
            self.assertEqual(len(upper_cols), len(set(upper_cols)))
            out.to_sql("ops_device_status_test", conn, if_exists="replace", index=False)
        finally:
            conn.close()


class TestPrefixIsolation(unittest.TestCase):
    def test_drop_existing_prefixed_tables_does_not_match_prefix_variants(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute('CREATE TABLE "acma_site" (id TEXT)')
            conn.execute('CREATE TABLE "acma_device_details" (id TEXT)')
            conn.execute('CREATE TABLE "acma1_misc" (id TEXT)')
            conn.execute('CREATE TABLE "acmaX_misc" (id TEXT)')
            conn.execute('CREATE TABLE "other_table" (id TEXT)')

            acma_backend._drop_existing_prefixed_tables(conn, "acma")

            remaining = {
                str(row[0])
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            self.assertNotIn("acma_site", remaining)
            self.assertNotIn("acma_device_details", remaining)
            self.assertIn("acma1_misc", remaining)
            self.assertIn("acmaX_misc", remaining)
            self.assertIn("other_table", remaining)
        finally:
            conn.close()

    def test_choose_device_table_name_does_not_pick_prefix_variant_table(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute('CREATE TABLE "acma1_device_details" (id TEXT)')
            conn.execute('CREATE TABLE "acma_device" (id TEXT)')

            table_name = acma_backend._choose_device_table_name(conn, prefix="acma")
            self.assertEqual(table_name, "acma_device")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
