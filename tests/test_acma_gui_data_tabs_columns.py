import os
import unittest

import pandas as pd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qt_compat import QtWidgets
from acma_gui_data_tabs import (
    DataFrameTableModel,
    _column_prefs_settings,
    _enable_table_column_customization,
)


class TableColumnCustomizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self) -> None:
        self.table = QtWidgets.QTableView()
        self.model = DataFrameTableModel(
            pd.DataFrame(
                [
                    {"col_a": 1, "col_b": 2, "col_c": 3},
                ]
            )
        )
        self.table.setModel(self.model)
        _enable_table_column_customization(self.table)

    def tearDown(self) -> None:
        self.table.close()

    def test_columns_can_be_reordered(self) -> None:
        header = self.table.horizontalHeader()
        self.assertTrue(header.sectionsMovable())
        header.moveSection(header.visualIndex(0), 2)
        self.assertEqual(header.visualIndex(0), 2)

    def test_columns_can_be_hidden_and_shown(self) -> None:
        toggle = getattr(self.table, "_acma_toggle_column", None)
        show_all = getattr(self.table, "_acma_show_all_columns", None)
        self.assertTrue(callable(toggle))
        self.assertTrue(callable(show_all))

        toggle(1, False)
        self.assertTrue(self.table.isColumnHidden(1))
        show_all()
        self.assertFalse(self.table.isColumnHidden(1))

    def test_column_order_can_be_reset(self) -> None:
        header = self.table.horizontalHeader()
        reset = getattr(self.table, "_acma_reset_column_order", None)
        self.assertTrue(callable(reset))

        header.moveSection(header.visualIndex(0), 2)
        self.assertEqual(header.visualIndex(0), 2)
        reset()
        self.assertEqual(header.visualIndex(0), 0)

    def test_column_state_persists_by_settings_key(self) -> None:
        key = "tests/column_persist_case"
        settings = _column_prefs_settings()
        settings.remove(f"ui/table_columns/{key}")
        settings.sync()

        table1 = QtWidgets.QTableView()
        model1 = DataFrameTableModel(pd.DataFrame([{"col_a": 1, "col_b": 2, "col_c": 3}]))
        table1.setModel(model1)
        _enable_table_column_customization(table1, settings_key=key)
        QtWidgets.QApplication.processEvents()
        header1 = table1.horizontalHeader()
        header1.moveSection(header1.visualIndex(0), 2)
        table1.setColumnWidth(2, 240)
        toggle1 = getattr(table1, "_acma_toggle_column", None)
        save1 = getattr(table1, "_acma_save_column_state", None)
        self.assertTrue(callable(toggle1))
        self.assertTrue(callable(save1))
        toggle1(1, False)
        save1()

        table2 = QtWidgets.QTableView()
        model2 = DataFrameTableModel(pd.DataFrame([{"col_a": 9, "col_b": 8, "col_c": 7}]))
        table2.setModel(model2)
        _enable_table_column_customization(table2, settings_key=key)
        restore2 = getattr(table2, "_acma_restore_column_state", None)
        self.assertTrue(callable(restore2))
        restore2()
        QtWidgets.QApplication.processEvents()

        self.assertEqual(table2.horizontalHeader().visualIndex(0), 2)
        self.assertTrue(table2.isColumnHidden(1))
        self.assertGreaterEqual(table2.columnWidth(2), 220)

        table1.close()
        table2.close()
        settings.remove(f"ui/table_columns/{key}")
        settings.sync()
