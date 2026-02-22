import os
import unittest

import pandas as pd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qt_compat import QtWidgets
from acma_gui_data_tabs import MobileTab


class MobileTabSectorTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self) -> None:
        self.tab = MobileTab(lambda: {})

    def tearDown(self) -> None:
        self.tab.close()

    def test_sector_rows_render_in_table(self) -> None:
        self.tab._filtered_df = pd.DataFrame(
            [
                {
                    "site_id": "1001",
                    "operator": "Telstra",
                    "site_name": "Alpha",
                    "state": "TAS",
                    "client_names": "Telstra Corporation Ltd",
                    "bands": "n78,n28",
                    "tech_mix": "4G,5G",
                    "sector_count": 2,
                    "carrier_count": 3,
                    "nr_carriers": 2,
                    "lte_carriers": 1,
                    "legacy_carriers": 0,
                    "max_bandwidth_mhz": 100,
                    "lat": -42.88,
                    "lon": 147.33,
                }
            ]
        )
        self.tab._detail_by_key = {
            "1001|Telstra": {
                "sector_rows": [
                    {"sector": "120", "rows": 5, "carrier_count": 2, "bands": "n78", "tech_mix": "5G"},
                    {"sector": "240", "rows": 4, "carrier_count": 1, "bands": "n28", "tech_mix": "4G"},
                ]
            }
        }

        self.tab._update_details_for_row(0)

        self.assertEqual(self.tab.sector_model.rowCount(), 2)
        self.assertEqual(self.tab.sector_model.columnCount(), 5)
        first_sector = self.tab.sector_model.data(self.tab.sector_model.index(0, 0))
        self.assertEqual(str(first_sector), "120")

