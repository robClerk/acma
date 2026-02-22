import os
import unittest

import pandas as pd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qt_compat import QtWidgets
from acma_gui_data_tabs import SitesTab


class SitesTabGeoZoneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self) -> None:
        self.tab = SitesTab(lambda: {})
        self.tab._raw_df = pd.DataFrame(
            [
                {"SITE_ID": "T1", "NAME": "TAS-S", "STATE": "TAS", "POSTCODE": "7000", "LATITUDE": -43.0, "LONGITUDE": 145.0},
                {"SITE_ID": "T2", "NAME": "TAS-C", "STATE": "TAS", "POSTCODE": "7001", "LATITUDE": -42.0, "LONGITUDE": 146.0},
                {"SITE_ID": "T3", "NAME": "TAS-N", "STATE": "TAS", "POSTCODE": "7002", "LATITUDE": -41.0, "LONGITUDE": 147.0},
                {"SITE_ID": "N1", "NAME": "NSW-S", "STATE": "NSW", "POSTCODE": "2000", "LATITUDE": -35.0, "LONGITUDE": 149.0},
                {"SITE_ID": "N2", "NAME": "NSW-C", "STATE": "NSW", "POSTCODE": "2001", "LATITUDE": -34.0, "LONGITUDE": 150.0},
                {"SITE_ID": "N3", "NAME": "NSW-N", "STATE": "NSW", "POSTCODE": "2002", "LATITUDE": -33.0, "LONGITUDE": 151.0},
            ]
        )

    def tearDown(self) -> None:
        self.tab.close()

    def test_north_east_filters_per_state(self) -> None:
        self.tab.lat_zone_filter.setCurrentText("North")
        self.tab.lon_zone_filter.setCurrentText("East")
        self.tab.apply_filters()
        ids = set(self.tab._filtered_df["SITE_ID"].astype(str).tolist())
        self.assertEqual(ids, {"T3", "N3"})

    def test_central_central_filters_per_state(self) -> None:
        self.tab.lat_zone_filter.setCurrentText("Central")
        self.tab.lon_zone_filter.setCurrentText("Central")
        self.tab.apply_filters()
        ids = set(self.tab._filtered_df["SITE_ID"].astype(str).tolist())
        self.assertEqual(ids, {"T2", "N2"})

