import os
import unittest

import pandas as pd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qt_compat import QtCore, QtWidgets
from acma_gui_data_tabs import SitesTab


class SitesTabSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self) -> None:
        self.tab = SitesTab(lambda: {})
        df = pd.DataFrame(
            [
                {"SITE_ID": "100", "NAME": "Alpha"},
                {"SITE_ID": "200", "NAME": "Beta"},
            ]
        )
        self.tab._filtered_df = df.reset_index(drop=True)
        self.tab.model.set_dataframe(self.tab._filtered_df)

    def tearDown(self) -> None:
        self.tab.close()

    def test_selection_uses_selected_row_when_current_index_is_stale(self) -> None:
        self.tab.table.setCurrentIndex(self.tab.model.index(0, 0))
        selected = QtCore.QItemSelection(self.tab.model.index(1, 0), self.tab.model.index(1, 0))
        deselected = QtCore.QItemSelection()
        self.tab._on_selection_changed(selected, deselected)

        self.assertIn("SITE_ID: 200", self.tab.details_summary.text())
