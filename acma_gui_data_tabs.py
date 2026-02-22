#!/usr/bin/env python3
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable, Dict, List, Optional

import pandas as pd

from qt_compat import DISPLAY_ROLE, ORIENTATION_HORIZONTAL, QtCore, QtWidgets

from acma_backend import _validate_identifier, load_table_from_sqlite
from acma_radio_classifier import normalize_bandwidth_mhz, normalize_frequency_mhz
from acma_constants import (
    OPS_DEVICE_STATUS_TABLE,
    OPS_LINK_FACT_TABLE,
    OPS_LINK_INFERRED_TABLE,
    OPS_LINK_LICENCE_TABLE,
    OPS_LICENCE_STATUS_TABLE,
    OPS_RADIO_CLASS_TABLE,
    OPS_SITE_INTEL_TABLE,
    OPS_UNRESOLVED_TABLE,
)


def _safe_float(value: object) -> Optional[float]:
    try:
        out = float(str(value).strip())
    except Exception:
        return None
    if pd.isna(out):
        return None
    return float(out)


def _format_scaled(value: float) -> str:
    abs_v = abs(value)
    if abs_v >= 100:
        text = f"{value:.1f}"
    elif abs_v >= 10:
        text = f"{value:.2f}"
    else:
        text = f"{value:.3f}"
    return text.rstrip("0").rstrip(".")


def _semantic_column(column_name: str) -> str:
    key = str(column_name or "").strip().lower()
    if not key:
        return ""
    # Unitless diagnostics should never be coerced into frequency/bandwidth units.
    if "relative_error" in key:
        return ""
    # Identifier fields that happen to contain "freq" are not frequencies.
    if "freq" in key and ("ident" in key or "identifier" in key):
        return ""
    if (
        "latitude" in key
        or "longitude" in key
        or key in {"lat", "lon", "latitude", "longitude"}
        or key.endswith("_lat")
        or key.endswith("_lon")
    ):
        return ""
    if "bandwidth" in key or key in {"bw", "bw_mhz"} or key.endswith("_bw"):
        return "bandwidth"
    if "freq" in key or "frequency" in key:
        return "frequency"
    return ""


def _value_to_hz(value: float, *, semantic: str, column_name: str) -> float:
    key = str(column_name or "").strip().lower()
    if "_ghz" in key:
        return value * 1_000_000_000.0
    if "_mhz" in key:
        return value * 1_000_000.0
    if "_khz" in key:
        return value * 1_000.0
    if "_hz" in key:
        return value

    abs_v = abs(value)
    if semantic == "frequency":
        # ACMA raw often stores Hz; some derived fields are already MHz.
        if abs_v >= 100_000:
            return value
        return value * 1_000_000.0
    if semantic == "bandwidth":
        # Most raw bandwidth values are Hz; compact legacy values are often MHz.
        if abs_v >= 1_000:
            return value
        return value * 1_000_000.0
    return value


def _format_hz(value_hz: float) -> str:
    abs_hz = abs(value_hz)
    if abs_hz >= 1_000_000_000:
        return f"{_format_scaled(value_hz / 1_000_000_000.0)} GHz"
    if abs_hz >= 1_000_000:
        return f"{_format_scaled(value_hz / 1_000_000.0)} MHz"
    if abs_hz >= 1_000:
        return f"{_format_scaled(value_hz / 1_000.0)} kHz"
    return f"{_format_scaled(value_hz)} Hz"


def _format_signal_value(column_name: str, value: object) -> str:
    if pd.isna(value):
        return ""
    key = str(column_name or "").strip().lower()
    if "relative_error" in key:
        numeric = _safe_float(value)
        if numeric is None:
            return str(value).strip()
        return f"{_format_scaled(numeric * 100.0)} %"
    semantic = _semantic_column(column_name)
    if not semantic:
        return str(value)

    text = str(value).strip()
    if not text:
        return ""

    # Handle comma/pipe/semicolon numeric sets (e.g. bandwidth_set_mhz).
    if any(sep in text for sep in [",", ";", "|"]):
        parts = [p.strip() for p in re.split(r"[,;|]", text) if p.strip()]
        if parts:
            nums = [_safe_float(p) for p in parts]
            if all(v is not None for v in nums):
                return ", ".join([_format_hz(_value_to_hz(float(v), semantic=semantic, column_name=column_name)) for v in nums if v is not None])

    numeric = _safe_float(value)
    if numeric is None:
        return text
    return _format_hz(_value_to_hz(numeric, semantic=semantic, column_name=column_name))


def _detail_line(mapping: Dict[str, object], key: str) -> str:
    return f"{key}: {_format_signal_value(key, mapping.get(key, ''))}"


class DataFrameTableModel(QtCore.QAbstractTableModel):
    def __init__(self, df: Optional[pd.DataFrame] = None):
        super().__init__()
        self._df = df.copy() if df is not None else pd.DataFrame()

    def set_dataframe(self, df: pd.DataFrame) -> None:
        self.beginResetModel()
        self._df = df.copy()
        self.endResetModel()

    def get_dataframe(self) -> pd.DataFrame:
        return self._df.copy()

    def rowCount(self, parent=QtCore.QModelIndex()):  # type: ignore[override]
        if parent.isValid():
            return 0
        return len(self._df)

    def columnCount(self, parent=QtCore.QModelIndex()):  # type: ignore[override]
        if parent.isValid():
            return 0
        return len(self._df.columns)

    def data(self, index, role=DISPLAY_ROLE):  # type: ignore[override]
        if not index.isValid() or role != DISPLAY_ROLE:
            return None
        value = self._df.iat[index.row(), index.column()]
        if pd.isna(value):
            return ""
        column_name = str(self._df.columns[index.column()])
        return _format_signal_value(column_name, value)

    def headerData(self, section, orientation, role=DISPLAY_ROLE):  # type: ignore[override]
        if role != DISPLAY_ROLE:
            return None
        if orientation == ORIENTATION_HORIZONTAL:
            if section < len(self._df.columns):
                return str(self._df.columns[section])
            return ""
        return str(section + 1)

    def sort(self, column: int, order=QtCore.Qt.SortOrder.AscendingOrder):  # type: ignore[override]
        if self._df.empty or column < 0 or column >= len(self._df.columns):
            return
        ascending = order != QtCore.Qt.SortOrder.DescendingOrder
        col_name = self._df.columns[column]
        series = self._df[col_name]
        text_vals = series.fillna("").astype(str)
        non_empty = text_vals.str.strip().ne("")
        numeric_vals = pd.to_numeric(series, errors="coerce")
        non_empty_count = int(non_empty.sum())
        numeric_count = int(numeric_vals.notna().sum())
        use_numeric = non_empty_count > 0 and numeric_count >= max(1, int(non_empty_count * 0.85))

        helper = self._df.copy()
        if use_numeric:
            helper["_sort_key_"] = numeric_vals
            helper = helper.sort_values(
                by="_sort_key_",
                ascending=ascending,
                na_position="last",
                kind="mergesort",
            )
        else:
            helper["_sort_empty_"] = text_vals.str.strip().eq("")
            helper["_sort_key_"] = text_vals.str.lower()
            helper = helper.sort_values(
                by=["_sort_empty_", "_sort_key_"],
                ascending=[True, ascending],
                kind="mergesort",
            )

        self.beginResetModel()
        self._df = helper.drop(columns=[c for c in ["_sort_key_", "_sort_empty_"] if c in helper.columns]).reset_index(drop=True)
        self.endResetModel()


def _enable_click_column_sort(
    table: QtWidgets.QTableView,
    model: DataFrameTableModel,
    on_sorted: Optional[Callable[[pd.DataFrame], None]] = None,
) -> None:
    table.setSortingEnabled(False)
    header = table.horizontalHeader()
    header.setSortIndicatorShown(True)
    header.setSectionsClickable(True)
    sort_state: Dict[str, object] = {"column": None, "ascending": True}

    def _sort_for_column(column: int) -> None:
        if column < 0:
            return
        ascending = True
        if sort_state.get("column") == column:
            ascending = not bool(sort_state.get("ascending", True))
        sort_state["column"] = column
        sort_state["ascending"] = ascending
        order = QtCore.Qt.SortOrder.AscendingOrder if ascending else QtCore.Qt.SortOrder.DescendingOrder
        model.sort(column, order)
        header.setSortIndicator(column, order)
        if on_sorted is not None:
            on_sorted(model.get_dataframe())

    def _on_header_clicked(column: int) -> None:
        _sort_for_column(int(column))

    header.sectionClicked.connect(_on_header_clicked)


def _column_prefs_settings() -> QtCore.QSettings:
    settings_path = Path.home() / ".acma_extract_manager_ui.ini"
    return QtCore.QSettings(str(settings_path), QtCore.QSettings.Format.IniFormat)


def _enable_table_column_customization(table: QtWidgets.QTableView, *, settings_key: str = "") -> None:
    if bool(table.property("_acma_column_customize_enabled")):
        return
    table.setProperty("_acma_column_customize_enabled", True)
    header = table.horizontalHeader()
    header.setSectionsMovable(True)
    header.setSectionsClickable(True)
    header.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
    settings = _column_prefs_settings()
    key = settings_key.strip() or str(table.objectName() or "").strip()
    state_path = f"ui/table_columns/{key}" if key else ""
    restore_guard = {"active": False}
    widths_by_name: Dict[str, int] = {}

    def _column_name(logical: int) -> str:
        model = table.model()
        if model is None:
            return ""
        header_text = model.headerData(logical, ORIENTATION_HORIZONTAL, DISPLAY_ROLE)
        return str(header_text) if header_text is not None else ""

    def _column_map() -> Dict[str, int]:
        model = table.model()
        if model is None:
            return {}
        out: Dict[str, int] = {}
        for logical in range(int(model.columnCount())):
            name = _column_name(logical).strip()
            if name:
                out[name] = logical
        return out

    def _save_state() -> None:
        if restore_guard["active"] or not state_path:
            return
        model = table.model()
        if model is None:
            return
        order_pairs: List[tuple[int, str]] = []
        hidden_names: List[str] = []
        current_names: List[str] = []
        for logical in range(int(model.columnCount())):
            name = _column_name(logical).strip()
            if not name:
                continue
            current_names.append(name)
            order_pairs.append((int(header.visualIndex(logical)), name))
            if table.isColumnHidden(logical):
                hidden_names.append(name)
            width_px = max(int(header.sectionSize(logical)), int(table.columnWidth(logical)))
            if width_px > 0:
                widths_by_name[name] = int(width_px)
        keep = set(current_names)
        for name in list(widths_by_name.keys()):
            if name not in keep:
                del widths_by_name[name]
        order_names = [name for _, name in sorted(order_pairs, key=lambda p: p[0])]
        payload = {
            "order": order_names,
            "hidden": sorted(set(hidden_names)),
            "widths": {name: int(widths_by_name[name]) for name in current_names if name in widths_by_name},
        }
        try:
            settings.setValue(state_path, json.dumps(payload, separators=(",", ":")))
            settings.sync()
        except Exception:
            pass

    def _restore_state() -> None:
        if not state_path:
            return
        model = table.model()
        if model is None or int(model.columnCount()) <= 0:
            return
        raw = settings.value(state_path, "")
        if raw in (None, ""):
            return
        try:
            payload = json.loads(str(raw))
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        order_names = payload.get("order", [])
        hidden_names = payload.get("hidden", [])
        raw_widths = payload.get("widths", {})
        if not isinstance(order_names, list):
            order_names = []
        if not isinstance(hidden_names, list):
            hidden_names = []
        if not isinstance(raw_widths, dict):
            raw_widths = {}

        by_name = _column_map()
        widths_by_name.clear()
        for col_name, raw_width in raw_widths.items():
            name = str(col_name).strip()
            if not name:
                continue
            try:
                width = int(raw_width)
            except Exception:
                continue
            if width > 0:
                widths_by_name[name] = width
        restore_guard["active"] = True
        try:
            for target_visual, col_name in enumerate(order_names):
                logical = by_name.get(str(col_name).strip())
                if logical is None:
                    continue
                current_visual = int(header.visualIndex(logical))
                if current_visual != target_visual:
                    header.moveSection(current_visual, target_visual)
            for name, width in widths_by_name.items():
                logical = by_name.get(name)
                if logical is None:
                    continue
                table.setColumnWidth(int(logical), int(width))
            hidden_set = set([str(x).strip() for x in hidden_names if str(x).strip()])
            for name, logical in by_name.items():
                table.setColumnHidden(int(logical), name in hidden_set)
        finally:
            restore_guard["active"] = False

    def _toggle_column(logical: int, visible: bool) -> None:
        model = table.model()
        if model is None:
            return
        count = int(model.columnCount())
        if logical < 0 or logical >= count:
            return
        table.setColumnHidden(logical, not bool(visible))
        _save_state()

    def _show_all_columns() -> None:
        model = table.model()
        if model is None:
            return
        for logical in range(int(model.columnCount())):
            table.setColumnHidden(logical, False)
        _save_state()

    def _reset_column_order() -> None:
        model = table.model()
        if model is None:
            return
        for logical in range(int(model.columnCount())):
            current_visual = int(header.visualIndex(logical))
            if current_visual != logical:
                header.moveSection(current_visual, logical)
        _save_state()

    def _on_header_context_menu(pos: QtCore.QPoint) -> None:
        model = table.model()
        if model is None:
            return
        menu = QtWidgets.QMenu(table)
        show_all_action = menu.addAction("Show all columns")
        reset_order_action = menu.addAction("Reset column order")
        menu.addSeparator()
        action_to_logical: Dict[object, int] = {}
        for logical in range(int(model.columnCount())):
            header_text = model.headerData(logical, ORIENTATION_HORIZONTAL, DISPLAY_ROLE)
            label = str(header_text) if header_text is not None else f"Column {logical + 1}"
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(not table.isColumnHidden(logical))
            action_to_logical[action] = logical

        selected = menu.exec(header.mapToGlobal(pos))
        if selected is None:
            return
        if selected is show_all_action:
            _show_all_columns()
            return
        if selected is reset_order_action:
            _reset_column_order()
            return
        logical = action_to_logical.get(selected)
        if logical is None:
            return
        _toggle_column(int(logical), table.isColumnHidden(int(logical)))

    header.customContextMenuRequested.connect(_on_header_context_menu)
    header.sectionMoved.connect(lambda *_args: _save_state())
    header.sectionResized.connect(lambda *_args: _save_state())
    model = table.model()
    if model is not None and hasattr(model, "modelReset"):
        model.modelReset.connect(lambda: QtCore.QTimer.singleShot(0, _restore_state))
    QtCore.QTimer.singleShot(0, _restore_state)

    # Expose small hooks for tests and internal callers.
    table._acma_toggle_column = _toggle_column  # type: ignore[attr-defined]
    table._acma_show_all_columns = _show_all_columns  # type: ignore[attr-defined]
    table._acma_reset_column_order = _reset_column_order  # type: ignore[attr-defined]
    table._acma_restore_column_state = _restore_state  # type: ignore[attr-defined]
    table._acma_save_column_state = _save_state  # type: ignore[attr-defined]


def _selected_table_row(table: QtWidgets.QTableView) -> int:
    selection_model = table.selectionModel()
    if selection_model is not None:
        rows = selection_model.selectedRows()
        if rows:
            return int(rows[0].row())
    idx = table.currentIndex()
    if idx.isValid():
        return int(idx.row())
    return -1


def _selection_event_row(table: QtWidgets.QTableView, *event_args: object) -> int:
    if event_args:
        selected = event_args[0]
        if isinstance(selected, QtCore.QItemSelection):
            indexes = selected.indexes()
            if indexes:
                first = min(indexes, key=lambda idx: (int(idx.row()), int(idx.column())))
                return int(first.row())
    return _selected_table_row(table)


class SitesTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()
        self._site_intel_by_site: Dict[str, Dict[str, object]] = {}

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)

        self.site_id_filter = QtWidgets.QLineEdit()
        self.name_filter = QtWidgets.QLineEdit()
        self.lat_zone_filter = QtWidgets.QComboBox()
        self.lat_zone_filter.addItems(["None", "North", "Central", "South"])
        self.lon_zone_filter = QtWidgets.QComboBox()
        self.lon_zone_filter.addItems(["None", "West", "Central", "East"])
        for widget in [self.site_id_filter, self.name_filter]:
            widget.textChanged.connect(self.apply_filters)
        self.lat_zone_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.lon_zone_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.model = DataFrameTableModel()
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.model)
        _enable_click_column_sort(self.table, self.model, on_sorted=self._on_table_sorted)
        _enable_table_column_customization(self.table, settings_key="sites/main")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)

        self.details_title = QtWidgets.QLabel("Inferred details (selected site)")
        self.details_summary = QtWidgets.QLabel("No row selected.")
        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        top.addStretch(1)

        filters = QtWidgets.QFormLayout()
        filters.addRow("SITE_ID contains", self.site_id_filter)
        filters.addRow("NAME contains", self.name_filter)
        filters.addRow("Latitude zone", self.lat_zone_filter)
        filters.addRow("Longitude zone", self.lon_zone_filter)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(filters)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.status_label)
        left_layout.addWidget(self.table, 1)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_summary)
        right_layout.addWidget(self.details_text, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

    def _pick_column(self, columns: List[str], candidates: List[str]) -> str:
        lookup = {str(c).strip().upper(): str(c) for c in columns}
        for cand in candidates:
            key = str(cand).strip().upper()
            if key in lookup:
                return lookup[key]
        return ""

    def _apply_geo_zone_filters(self, df: pd.DataFrame, *, lat_zone: str, lon_zone: str) -> pd.DataFrame:
        lat_zone_norm = lat_zone.strip().lower()
        lon_zone_norm = lon_zone.strip().lower()
        if lat_zone_norm == "none" and lon_zone_norm == "none":
            return df

        cols = [str(c) for c in df.columns]
        state_col = self._pick_column(cols, ["STATE", "state", "STATE_ABBR", "STATE_CODE"])
        lat_col = self._pick_column(cols, ["LATITUDE", "lat", "latitude"])
        lon_col = self._pick_column(cols, ["LONGITUDE", "lon", "longitude"])
        if not state_col or not lat_col or not lon_col:
            return df

        work = df.copy()
        work["_state_key"] = work[state_col].fillna("").astype(str).str.strip().str.upper()
        work["_lat_value"] = pd.to_numeric(work[lat_col], errors="coerce")
        work["_lon_value"] = pd.to_numeric(work[lon_col], errors="coerce")

        keep_mask = pd.Series(False, index=work.index)
        grouped = work.groupby("_state_key", dropna=False).groups
        for idx in grouped.values():
            state_rows = work.loc[idx]
            row_mask = pd.Series(True, index=state_rows.index)

            if lat_zone_norm != "none":
                lat_vals = state_rows["_lat_value"]
                valid_lat = lat_vals.notna()
                if not bool(valid_lat.any()):
                    row_mask = pd.Series(False, index=state_rows.index)
                else:
                    lat_min = float(lat_vals[valid_lat].min())
                    lat_max = float(lat_vals[valid_lat].max())
                    span = lat_max - lat_min
                    if span <= 0.0:
                        lat_bucket = pd.Series("central", index=state_rows.index, dtype="object")
                    else:
                        edge_1 = lat_min + (span / 3.0)
                        edge_2 = lat_min + (2.0 * span / 3.0)
                        lat_bucket = pd.Series("south", index=state_rows.index, dtype="object")
                        lat_bucket.loc[(lat_vals >= edge_1) & (lat_vals < edge_2)] = "central"
                        lat_bucket.loc[lat_vals >= edge_2] = "north"
                    row_mask = row_mask & valid_lat & lat_bucket.eq(lat_zone_norm)

            if lon_zone_norm != "none":
                lon_vals = state_rows["_lon_value"]
                valid_lon = lon_vals.notna()
                if not bool(valid_lon.any()):
                    row_mask = pd.Series(False, index=state_rows.index)
                else:
                    lon_min = float(lon_vals[valid_lon].min())
                    lon_max = float(lon_vals[valid_lon].max())
                    span = lon_max - lon_min
                    if span <= 0.0:
                        lon_bucket = pd.Series("central", index=state_rows.index, dtype="object")
                    else:
                        edge_1 = lon_min + (span / 3.0)
                        edge_2 = lon_min + (2.0 * span / 3.0)
                        lon_bucket = pd.Series("west", index=state_rows.index, dtype="object")
                        lon_bucket.loc[(lon_vals > edge_1) & (lon_vals <= edge_2)] = "central"
                        lon_bucket.loc[lon_vals > edge_2] = "east"
                    row_mask = row_mask & valid_lon & lon_bucket.eq(lon_zone_norm)

            keep_mask.loc[state_rows.index] = row_mask

        out = work[keep_mask].copy()
        return out.drop(columns=["_state_key", "_lat_value", "_lon_value"], errors="ignore")

    def _build_site_intel_lookup(self, site_intel_df: pd.DataFrame) -> Dict[str, Dict[str, object]]:
        if site_intel_df.empty:
            return {}
        site_col = "site_id" if "site_id" in site_intel_df.columns else ("SITE_ID" if "SITE_ID" in site_intel_df.columns else "")
        if not site_col:
            return {}
        lookup: Dict[str, Dict[str, object]] = {}
        for _, row in site_intel_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            if site_id:
                lookup[site_id] = row.to_dict()
        return lookup

    def _clear_details(self) -> None:
        self.details_summary.setText("No row selected.")
        self.details_text.setPlainText("")

    def _select_first_row(self) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        self.table.selectRow(0)
        self._update_details_for_row(0)

    def _on_table_sorted(self, sorted_df: pd.DataFrame) -> None:
        self._filtered_df = sorted_df.reset_index(drop=True)
        row = _selected_table_row(self.table)
        if 0 <= row < len(self._filtered_df):
            self._update_details_for_row(row)
            return
        self._clear_details()

    def _on_selection_changed(self, *_args) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        row = _selection_event_row(self.table, *_args)
        if row < 0:
            self._clear_details()
            return
        if row < 0 or row >= len(self._filtered_df):
            self._clear_details()
            return
        self._update_details_for_row(row)

    def _update_details_for_row(self, row: int) -> None:
        details = self._filtered_df.iloc[row].to_dict()
        site_id = str(details.get("SITE_ID", details.get("site_id", ""))).strip()
        self.details_summary.setText(f"SITE_ID: {site_id or '-'} | row {row + 1} of {len(self._filtered_df)}")
        inferred = self._site_intel_by_site.get(site_id, {})
        lines: List[str] = []
        for key in ["NAME", "STATE", "POSTCODE", "LATITUDE", "LONGITUDE", "ELEVATION"]:
            if key in details:
                lines.append(_detail_line(details, key))
        lines.append("")
        if inferred:
            lines.append("Inferred Site Intelligence")
            preferred = [
                "active_link_degree",
                "hub_score",
                "single_point_of_failure_flag",
                "antenna_count",
                "unique_azimuth_count",
                "azimuth_spread_deg",
                "dominant_bands",
                "polarisation_mix",
                "avg_height_m",
                "max_height_m",
                "co_channel_density",
                "congestion_risk",
            ]
            for key in preferred:
                if key in inferred:
                    lines.append(_detail_line(inferred, key))
        else:
            lines.append("Inferred Site Intelligence: unavailable")
        self.details_text.setPlainText("\n".join(lines))

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        prefix = _validate_identifier(settings["db_table_prefix"], "db_table_prefix")
        table_name = f"{prefix}_site"
        try:
            self._raw_df = load_table_from_sqlite(sqlite_path, table_name, self.limit_input.value())
            try:
                site_intel_df = load_table_from_sqlite(sqlite_path, OPS_SITE_INTEL_TABLE, 0)
            except Exception:
                site_intel_df = pd.DataFrame()
            self._site_intel_by_site = self._build_site_intel_lookup(site_intel_df)
            self.apply_filters()
            self.status_label.setText(f"Loaded {len(self._raw_df)} rows from {table_name}")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self._site_intel_by_site = {}
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            self.status_label.setText("Failed to load data.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Sites Load Failed", str(exc))

    def apply_filters(self) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            return
        df = self._raw_df
        filter_map = {
            "SITE_ID": self.site_id_filter.text().strip().lower(),
            "NAME": self.name_filter.text().strip().lower(),
        }
        for col, token in filter_map.items():
            if token and col in df.columns:
                values = df[col].fillna("").astype(str).str.lower()
                df = df[values.str.contains(token, regex=False)]
        lat_zone = self.lat_zone_filter.currentText().strip().lower()
        lon_zone = self.lon_zone_filter.currentText().strip().lower()
        df = self._apply_geo_zone_filters(df, lat_zone=lat_zone, lon_zone=lon_zone)
        self._filtered_df = df.reset_index(drop=True)
        self.model.set_dataframe(self._filtered_df)
        self.status_label.setText(f"Showing {len(df)} of {len(self._raw_df)} rows")
        self._select_first_row()


class ClientsTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()
        self._inferred_by_client: Dict[str, Dict[str, object]] = {}

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)

        self.client_no_filter = QtWidgets.QLineEdit()
        self.licencee_filter = QtWidgets.QLineEdit()
        self.trading_name_filter = QtWidgets.QLineEdit()
        self.abn_filter = QtWidgets.QLineEdit()
        for widget in [self.client_no_filter, self.licencee_filter, self.trading_name_filter, self.abn_filter]:
            widget.textChanged.connect(self.apply_filters)

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.model = DataFrameTableModel()
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.model)
        _enable_click_column_sort(self.table, self.model, on_sorted=self._on_table_sorted)
        _enable_table_column_customization(self.table, settings_key="clients/main")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)

        self.details_title = QtWidgets.QLabel("Inferred details (selected client)")
        self.details_summary = QtWidgets.QLabel("No row selected.")
        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        top.addStretch(1)

        filters = QtWidgets.QFormLayout()
        filters.addRow("CLIENT_NO contains", self.client_no_filter)
        filters.addRow("LICENCEE contains", self.licencee_filter)
        filters.addRow("TRADING_NAME contains", self.trading_name_filter)
        filters.addRow("ABN contains", self.abn_filter)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(filters)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.status_label)
        left_layout.addWidget(self.table, 1)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_summary)
        right_layout.addWidget(self.details_text, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

    def _pick_column(self, columns: List[str], candidates: List[str]) -> str:
        lookup = {str(c).strip().upper(): str(c) for c in columns}
        for cand in candidates:
            key = str(cand).strip().upper()
            if key in lookup:
                return lookup[key]
        return ""

    def _split_client_tokens(self, raw: object) -> List[str]:
        text = str(raw or "").strip()
        if not text:
            return []
        normalized = text.replace("|", ",").replace(";", ",")
        return [x.strip() for x in normalized.split(",") if x.strip()]

    def _safe_load(self, sqlite_path: Path, table_name: str) -> pd.DataFrame:
        try:
            return load_table_from_sqlite(sqlite_path, table_name, 0)
        except Exception:
            return pd.DataFrame()

    def _entry(self, out: Dict[str, Dict[str, object]], client_no: str) -> Dict[str, object]:
        if client_no not in out:
            out[client_no] = {
                "_official_site_ids": set(),
                "_inferred_site_ids": set(),
                "_link_ids": set(),
                "_mapped_link_ids": set(),
                "_licence_ids": set(),
                "_device_ids": set(),
                "_risk_counts": {"expired": 0, "high": 0, "medium": 0, "watch": 0, "low": 0, "unknown": 0},
                "_score_sum": 0.0,
                "_score_count": 0,
                "_days": [],
            }
        return out[client_no]

    def _build_inferred_client_details(self, sqlite_path: Path, prefix: str) -> Dict[str, Dict[str, object]]:
        out: Dict[str, Dict[str, object]] = {}

        site_clients_df = self._safe_load(sqlite_path, f"{prefix}_site_clients")
        if not site_clients_df.empty:
            cols = [str(c) for c in site_clients_df.columns]
            site_col = self._pick_column(cols, ["SITE_ID", "SITEID"])
            client_col = self._pick_column(cols, ["CLIENT_NO", "CLIENT_NUMBER", "CLIENTNO"])
            if site_col and client_col:
                for _, row in site_clients_df.iterrows():
                    site_id = str(row.get(site_col, "")).strip()
                    for client_no in self._split_client_tokens(row.get(client_col, "")):
                        entry = self._entry(out, client_no)
                        if site_id:
                            entry["_official_site_ids"].add(site_id)

        lic_status_df = self._safe_load(sqlite_path, OPS_LICENCE_STATUS_TABLE)
        if not lic_status_df.empty and "inferred_client_no" in lic_status_df.columns:
            for _, row in lic_status_df.iterrows():
                licence_no = str(row.get("licence_no", "")).strip()
                raw_days = str(row.get("days_to_expiry", "")).strip()
                days: Optional[int] = None
                try:
                    days = int(raw_days) if raw_days != "" else None
                except Exception:
                    days = None
                for client_no in self._split_client_tokens(row.get("inferred_client_no", "")):
                    entry = self._entry(out, client_no)
                    if licence_no:
                        entry["_licence_ids"].add(licence_no)
                    if days is not None:
                        entry["_days"].append(days)

        device_df = self._safe_load(sqlite_path, OPS_DEVICE_STATUS_TABLE)
        if not device_df.empty:
            dev_id_col = self._pick_column(
                [str(c) for c in device_df.columns],
                ["DEVICE_ID", "SDD_ID", "DEVICE_REGISTRATION_IDENTIFIER"],
            )
            if "inferred_client_no" in device_df.columns and dev_id_col:
                for _, row in device_df.iterrows():
                    dev_id = str(row.get(dev_id_col, "")).strip()
                    for client_no in self._split_client_tokens(row.get("inferred_client_no", "")):
                        entry = self._entry(out, client_no)
                        if dev_id:
                            entry["_device_ids"].add(dev_id)

        link_fact_df = self._safe_load(sqlite_path, OPS_LINK_FACT_TABLE)
        if not link_fact_df.empty and "inferred_client_no" in link_fact_df.columns:
            for _, row in link_fact_df.iterrows():
                link_id = str(row.get("link_fact_id", "")).strip()
                mapping = str(row.get("mapping_status", "")).strip().lower()
                risk = str(row.get("renewal_risk", "")).strip().lower() or "unknown"
                score = pd.to_numeric(pd.Series([row.get("mapping_confidence_score", "")]), errors="coerce").iloc[0]
                for client_no in self._split_client_tokens(row.get("inferred_client_no", "")):
                    entry = self._entry(out, client_no)
                    if link_id:
                        entry["_link_ids"].add(link_id)
                        if mapping in {"mapped", "partial"}:
                            entry["_mapped_link_ids"].add(link_id)
                    if risk not in entry["_risk_counts"]:
                        risk = "unknown"
                    entry["_risk_counts"][risk] += 1
                    if pd.notna(score):
                        entry["_score_sum"] += float(score)
                        entry["_score_count"] += 1

        link_lic_df = self._safe_load(sqlite_path, OPS_LINK_LICENCE_TABLE)
        if not link_lic_df.empty and "inferred_client_no" in link_lic_df.columns and "licence_no" in link_lic_df.columns:
            for _, row in link_lic_df.iterrows():
                lic_no = str(row.get("licence_no", "")).strip()
                for client_no in self._split_client_tokens(row.get("inferred_client_no", "")):
                    entry = self._entry(out, client_no)
                    if lic_no:
                        entry["_licence_ids"].add(lic_no)

        site_intel_df = self._safe_load(sqlite_path, OPS_SITE_INTEL_TABLE)
        if not site_intel_df.empty and "inferred_client_no" in site_intel_df.columns:
            site_col = "site_id" if "site_id" in site_intel_df.columns else ("SITE_ID" if "SITE_ID" in site_intel_df.columns else "")
            for _, row in site_intel_df.iterrows():
                site_id = str(row.get(site_col, "")).strip() if site_col else ""
                for client_no in self._split_client_tokens(row.get("inferred_client_no", "")):
                    entry = self._entry(out, client_no)
                    if site_id:
                        entry["_inferred_site_ids"].add(site_id)

        finalized: Dict[str, Dict[str, object]] = {}
        for client_no, entry in out.items():
            days_vals = [int(v) for v in entry["_days"] if isinstance(v, int)]
            min_days = min(days_vals) if days_vals else ""
            score_avg = (
                round(float(entry["_score_sum"] / entry["_score_count"]), 2)
                if int(entry["_score_count"]) > 0
                else ""
            )
            risk_counts = entry["_risk_counts"]
            finalized[client_no] = {
                "official_site_count": len(entry["_official_site_ids"]),
                "inferred_site_count": len(entry["_inferred_site_ids"]),
                "inferred_link_count": len(entry["_link_ids"]),
                "mapped_link_count": len(entry["_mapped_link_ids"]),
                "inferred_licence_count": len(entry["_licence_ids"]),
                "inferred_device_count": len(entry["_device_ids"]),
                "min_days_to_expiry": min_days,
                "mapping_confidence_avg": score_avg,
                "renewal_expired_links": int(risk_counts.get("expired", 0)),
                "renewal_high_links": int(risk_counts.get("high", 0)),
                "renewal_medium_links": int(risk_counts.get("medium", 0)),
                "renewal_watch_links": int(risk_counts.get("watch", 0)),
                "renewal_low_links": int(risk_counts.get("low", 0)),
                "renewal_unknown_links": int(risk_counts.get("unknown", 0)),
            }
        return finalized

    def _clear_details(self) -> None:
        self.details_summary.setText("No row selected.")
        self.details_text.setPlainText("")

    def _select_first_row(self) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        self.table.selectRow(0)
        self._update_details_for_row(0)

    def _on_table_sorted(self, sorted_df: pd.DataFrame) -> None:
        self._filtered_df = sorted_df.reset_index(drop=True)
        row = _selected_table_row(self.table)
        if 0 <= row < len(self._filtered_df):
            self._update_details_for_row(row)
            return
        self._clear_details()

    def _on_selection_changed(self, *_args) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        row = _selection_event_row(self.table, *_args)
        if row < 0:
            self._clear_details()
            return
        if row < 0 or row >= len(self._filtered_df):
            self._clear_details()
            return
        self._update_details_for_row(row)

    def _update_details_for_row(self, row: int) -> None:
        details = self._filtered_df.iloc[row].to_dict()
        client_no = str(details.get("CLIENT_NO", details.get("client_no", ""))).strip()
        licencee = str(details.get("LICENCEE", details.get("licencee", ""))).strip()
        trading = str(details.get("TRADING_NAME", details.get("trading_name", ""))).strip()
        self.details_summary.setText(
            f"CLIENT_NO: {client_no or '-'} | {licencee or trading or '-'} | row {row + 1} of {len(self._filtered_df)}"
        )
        inferred = self._inferred_by_client.get(client_no, {})
        lines: List[str] = []
        for key in ["CLIENT_NO", "LICENCEE", "TRADING_NAME", "ABN"]:
            if key in details:
                lines.append(_detail_line(details, key))
        lines.append("")
        if inferred:
            lines.append("Inferred Client Intelligence")
            preferred = [
                "official_site_count",
                "inferred_site_count",
                "inferred_link_count",
                "mapped_link_count",
                "inferred_licence_count",
                "inferred_device_count",
                "min_days_to_expiry",
                "mapping_confidence_avg",
                "renewal_expired_links",
                "renewal_high_links",
                "renewal_medium_links",
                "renewal_watch_links",
                "renewal_low_links",
                "renewal_unknown_links",
            ]
            for key in preferred:
                if key in inferred:
                    lines.append(_detail_line(inferred, key))
        else:
            lines.append("Inferred Client Intelligence: unavailable")
        self.details_text.setPlainText("\n".join(lines))

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        prefix = _validate_identifier(settings["db_table_prefix"], "db_table_prefix")
        table_name = f"{prefix}_clients"
        try:
            self._raw_df = load_table_from_sqlite(sqlite_path, table_name, self.limit_input.value())
            self._inferred_by_client = self._build_inferred_client_details(sqlite_path, prefix)
            self.apply_filters()
            self.status_label.setText(f"Loaded {len(self._raw_df)} rows from {table_name}")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self._inferred_by_client = {}
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            self.status_label.setText("Failed to load data.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Clients Load Failed", str(exc))

    def apply_filters(self) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            return
        df = self._raw_df
        filter_map = {
            "CLIENT_NO": self.client_no_filter.text().strip().lower(),
            "LICENCEE": self.licencee_filter.text().strip().lower(),
            "TRADING_NAME": self.trading_name_filter.text().strip().lower(),
            "ABN": self.abn_filter.text().strip().lower(),
        }
        for col, token in filter_map.items():
            if token and col in df.columns:
                values = df[col].fillna("").astype(str).str.lower()
                df = df[values.str.contains(token, regex=False)]
        self._filtered_df = df.reset_index(drop=True)
        self.model.set_dataframe(self._filtered_df)
        self.status_label.setText(f"Showing {len(df)} of {len(self._raw_df)} rows")
        self._select_first_row()
class LicencesTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button = QtWidgets.QPushButton("Export Filtered CSV")
        self.export_button.clicked.connect(self.export_filtered_csv)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)

        self.licence_filter = QtWidgets.QLineEdit()
        self.client_filter = QtWidgets.QLineEdit()
        self.mapping_filter = QtWidgets.QComboBox()
        self.mapping_filter.addItems(["All", "mapped", "inferred_only", "unmapped"])
        self.expiry_filter = QtWidgets.QComboBox()
        self.expiry_filter.addItems(["All", "expired", "0-30d", "31-90d", "91-180d", ">180d", "unknown"])
        for widget in [self.licence_filter, self.client_filter]:
            widget.textChanged.connect(self.apply_filters)
        self.mapping_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.expiry_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.model = DataFrameTableModel()
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.model)
        _enable_click_column_sort(self.table, self.model, on_sorted=self._on_table_sorted)
        _enable_table_column_customization(self.table, settings_key="licences/main")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)

        self.details_title = QtWidgets.QLabel("Inferred details (selected licence)")
        self.details_summary = QtWidgets.QLabel("No row selected.")
        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(self.export_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        top.addStretch(1)

        filters = QtWidgets.QFormLayout()
        filters.addRow("LICENCE_NO contains", self.licence_filter)
        filters.addRow("Client contains", self.client_filter)
        filters.addRow("Mapping status", self.mapping_filter)
        filters.addRow("Expiry bucket", self.expiry_filter)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(filters)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.status_label)
        left_layout.addWidget(self.table, 1)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_summary)
        right_layout.addWidget(self.details_text, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        try:
            self._raw_df = load_table_from_sqlite(sqlite_path, OPS_LICENCE_STATUS_TABLE, self.limit_input.value())
            self.apply_filters()
            self.status_label.setText(f"Loaded {len(self._raw_df)} rows from {OPS_LICENCE_STATUS_TABLE}")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            self.status_label.setText("Failed to load data.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Licences Load Failed", str(exc))

    def apply_filters(self) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            return
        df = self._raw_df
        lic_token = self.licence_filter.text().strip().lower()
        client_token = self.client_filter.text().strip().lower()
        map_token = self.mapping_filter.currentText().strip().lower()
        exp_token = self.expiry_filter.currentText().strip().lower()

        if lic_token and "licence_no" in df.columns:
            vals = df["licence_no"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(lic_token, regex=False)]
        if client_token:
            no_vals = (
                df["inferred_client_no"].fillna("").astype(str).str.lower()
                if "inferred_client_no" in df.columns
                else pd.Series([""] * len(df), index=df.index, dtype="object")
            )
            name_vals = (
                df["inferred_client_name"].fillna("").astype(str).str.lower()
                if "inferred_client_name" in df.columns
                else pd.Series([""] * len(df), index=df.index, dtype="object")
            )
            df = df[no_vals.str.contains(client_token, regex=False) | name_vals.str.contains(client_token, regex=False)]
        if map_token and map_token != "all" and "mapping_status" in df.columns:
            vals = df["mapping_status"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.eq(map_token)]
        if exp_token and exp_token != "all" and "expiry_bucket" in df.columns:
            vals = df["expiry_bucket"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.eq(exp_token)]

        self._filtered_df = df.reset_index(drop=True)
        self.model.set_dataframe(self._filtered_df)
        self.status_label.setText(f"Showing {len(self._filtered_df)} of {len(self._raw_df)} rows")
        self._select_first_row()

    def _clear_details(self) -> None:
        self.details_summary.setText("No row selected.")
        self.details_text.setPlainText("")

    def _select_first_row(self) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        self.table.selectRow(0)
        self._update_details_for_row(0)

    def _on_table_sorted(self, sorted_df: pd.DataFrame) -> None:
        self._filtered_df = sorted_df.reset_index(drop=True)
        row = _selected_table_row(self.table)
        if 0 <= row < len(self._filtered_df):
            self._update_details_for_row(row)
            return
        self._clear_details()

    def _on_selection_changed(self, *_args) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        row = _selection_event_row(self.table, *_args)
        if row < 0:
            self._clear_details()
            return
        if row < 0 or row >= len(self._filtered_df):
            self._clear_details()
            return
        self._update_details_for_row(row)

    def _update_details_for_row(self, row: int) -> None:
        details = self._filtered_df.iloc[row].to_dict()
        licence_no = str(details.get("licence_no", "")).strip()
        self.details_summary.setText(f"LICENCE_NO: {licence_no or '-'} | row {row + 1} of {len(self._filtered_df)}")
        preferred = [
            "inferred_client_no",
            "inferred_client_name",
            "mapping_status",
            "inferred_links",
            "mapped_links",
            "expiry_date",
            "days_to_expiry",
            "expiry_bucket",
        ]
        lines: List[str] = []
        for key in preferred:
            if key in details:
                lines.append(_detail_line(details, key))
        for key in sorted(details.keys()):
            key_l = str(key).lower()
            if key in preferred:
                continue
            if "inferred" in key_l or "mapping" in key_l or "expiry" in key_l:
                lines.append(_detail_line(details, key))
        if not lines:
            lines = [_detail_line(details, k) for k in details.keys()]
        self.details_text.setPlainText("\n".join(lines))

    def export_filtered_csv(self) -> None:
        if self._filtered_df.empty:
            QtWidgets.QMessageBox.information(self, "No Data", "There is no filtered licence data to export.")
            return
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Licences CSV",
            "licences_filtered.csv",
            "CSV files (*.csv);;All files (*.*)",
        )
        if not filename:
            return
        self._filtered_df.to_csv(filename, index=False)
        self.status_label.setText(f"Exported {len(self._filtered_df)} rows to {filename}")
class LinksTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button = QtWidgets.QPushButton("Export Filtered CSV")
        self.export_button.clicked.connect(self.export_filtered_csv)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)

        self.licence_filter = QtWidgets.QLineEdit()
        self.client_filter = QtWidgets.QLineEdit()
        self.site_filter = QtWidgets.QLineEdit()
        self.confidence_filter = QtWidgets.QComboBox()
        self.confidence_filter.addItems(["All", "high", "medium", "low"])
        self.mapping_filter = QtWidgets.QComboBox()
        self.mapping_filter.addItems(["All", "mapped", "unmapped", "ambiguous"])
        for widget in [self.licence_filter, self.client_filter, self.site_filter]:
            widget.textChanged.connect(self.apply_filters)
        self.confidence_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.mapping_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.model = DataFrameTableModel()
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.model)
        _enable_click_column_sort(self.table, self.model, on_sorted=self._on_table_sorted)
        _enable_table_column_customization(self.table, settings_key="links/main")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.table.doubleClicked.connect(self._show_row_details)

        self.details_title = QtWidgets.QLabel("Inferred details (selected link)")
        self.details_summary = QtWidgets.QLabel("No row selected.")
        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(self.export_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        top.addStretch(1)

        filters = QtWidgets.QFormLayout()
        filters.addRow("LICENCE_NO contains", self.licence_filter)
        filters.addRow("Client contains", self.client_filter)
        filters.addRow("Site contains", self.site_filter)
        filters.addRow("Confidence", self.confidence_filter)
        filters.addRow("Mapping status", self.mapping_filter)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(filters)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.status_label)
        left_layout.addWidget(self.table, 1)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_summary)
        right_layout.addWidget(self.details_text, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        try:
            self._raw_df = load_table_from_sqlite(sqlite_path, OPS_LINK_INFERRED_TABLE, self.limit_input.value())
            self.apply_filters()
            self.status_label.setText(f"Loaded {len(self._raw_df)} rows from {OPS_LINK_INFERRED_TABLE}")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            self.status_label.setText("Failed to load data.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Links Load Failed", str(exc))

    def apply_filters(self) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            return
        df = self._raw_df
        lic_token = self.licence_filter.text().strip().lower()
        client_token = self.client_filter.text().strip().lower()
        site_token = self.site_filter.text().strip().lower()
        conf_token = self.confidence_filter.currentText().strip().lower()
        map_token = self.mapping_filter.currentText().strip().lower()

        if lic_token and "licence_no" in df.columns:
            vals = df["licence_no"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(lic_token, regex=False)]
        if client_token:
            no_vals = (
                df["inferred_client_no"].fillna("").astype(str).str.lower()
                if "inferred_client_no" in df.columns
                else pd.Series([""] * len(df), index=df.index, dtype="object")
            )
            name_vals = (
                df["inferred_client_name"].fillna("").astype(str).str.lower()
                if "inferred_client_name" in df.columns
                else pd.Series([""] * len(df), index=df.index, dtype="object")
            )
            df = df[no_vals.str.contains(client_token, regex=False) | name_vals.str.contains(client_token, regex=False)]
        if site_token:
            if "site_a_id" not in df.columns or "site_b_id" not in df.columns:
                df = df.iloc[0:0]
            else:
                site_a_vals = df["site_a_id"].fillna("").astype(str).str.lower()
                site_b_vals = df["site_b_id"].fillna("").astype(str).str.lower()
                df = df[site_a_vals.str.contains(site_token, regex=False) | site_b_vals.str.contains(site_token, regex=False)]
        if conf_token and conf_token != "all" and "confidence" in df.columns:
            vals = df["confidence"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.eq(conf_token)]
        if map_token and map_token != "all" and "mapping_status" in df.columns:
            vals = df["mapping_status"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.eq(map_token)]

        self._filtered_df = df.reset_index(drop=True)
        self.model.set_dataframe(self._filtered_df)
        self.status_label.setText(f"Showing {len(self._filtered_df)} of {len(self._raw_df)} rows")
        self._select_first_row()

    def _clear_details(self) -> None:
        self.details_summary.setText("No row selected.")
        self.details_text.setPlainText("")

    def _select_first_row(self) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        self.table.selectRow(0)
        self._update_details_for_row(0)

    def _on_table_sorted(self, sorted_df: pd.DataFrame) -> None:
        self._filtered_df = sorted_df.reset_index(drop=True)
        row = _selected_table_row(self.table)
        if 0 <= row < len(self._filtered_df):
            self._update_details_for_row(row)
            return
        self._clear_details()

    def _on_selection_changed(self, *_args) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        row = _selection_event_row(self.table, *_args)
        if row < 0:
            self._clear_details()
            return
        if row < 0 or row >= len(self._filtered_df):
            self._clear_details()
            return
        self._update_details_for_row(row)

    def _update_details_for_row(self, row: int) -> None:
        details = self._filtered_df.iloc[row].to_dict()
        licence_no = str(details.get("licence_no", "")).strip()
        site_a = str(details.get("site_a_id", "")).strip()
        site_b = str(details.get("site_b_id", "")).strip()
        self.details_summary.setText(
            f"LICENCE_NO: {licence_no or '-'} | {site_a or '?'} -> {site_b or '?'} | row {row + 1} of {len(self._filtered_df)}"
        )
        preferred = [
            "confidence",
            "mapping_status",
            "inferred_client_no",
            "inferred_client_name",
            "site_count",
            "candidate_site_ids",
            "link_ref_count",
        ]
        lines: List[str] = []
        for key in preferred:
            if key in details:
                lines.append(_detail_line(details, key))
        for key in sorted(details.keys()):
            key_l = str(key).lower()
            if key in preferred:
                continue
            if "inferred" in key_l or "mapping" in key_l or "confidence" in key_l or "candidate" in key_l:
                lines.append(_detail_line(details, key))
        if not lines:
            lines = [_detail_line(details, k) for k in details.keys()]
        self.details_text.setPlainText("\n".join(lines))

    def _show_row_details(self, index: QtCore.QModelIndex) -> None:
        if not index.isValid():
            return
        row = int(index.row())
        if row < 0 or row >= len(self._filtered_df):
            return
        self.table.selectRow(row)
        self._update_details_for_row(row)

    def export_filtered_csv(self) -> None:
        if self._filtered_df.empty:
            QtWidgets.QMessageBox.information(self, "No Data", "There is no filtered link data to export.")
            return
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Links CSV",
            "links_filtered.csv",
            "CSV files (*.csv);;All files (*.*)",
        )
        if not filename:
            return
        self._filtered_df.to_csv(filename, index=False)
        self.status_label.setText(f"Exported {len(self._filtered_df)} rows to {filename}")


class DevicesTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button = QtWidgets.QPushButton("Export Filtered CSV")
        self.export_button.clicked.connect(self.export_filtered_csv)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)

        self.licence_filter = QtWidgets.QLineEdit()
        self.site_filter = QtWidgets.QLineEdit()
        self.client_filter = QtWidgets.QLineEdit()
        self.usage_filter = QtWidgets.QComboBox()
        self.usage_filter.addItems(["All"])
        self.family_filter = QtWidgets.QComboBox()
        self.family_filter.addItems(["All"])
        self.subclass_filter = QtWidgets.QComboBox()
        self.subclass_filter.addItems(["All"])
        for widget in [self.licence_filter, self.site_filter, self.client_filter]:
            widget.textChanged.connect(self.apply_filters)
        self.usage_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.family_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.subclass_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.model = DataFrameTableModel()
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.model)
        _enable_click_column_sort(self.table, self.model, on_sorted=self._on_table_sorted)
        _enable_table_column_customization(self.table, settings_key="devices/main")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)

        self.details_title = QtWidgets.QLabel("Inferred details (selected device)")
        self.details_summary = QtWidgets.QLabel("No row selected.")
        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(self.export_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        top.addStretch(1)

        filters = QtWidgets.QFormLayout()
        filters.addRow("LICENCE_NO contains", self.licence_filter)
        filters.addRow("SITE_ID contains", self.site_filter)
        filters.addRow("Client contains", self.client_filter)
        filters.addRow("Usage class", self.usage_filter)
        filters.addRow("Usage family", self.family_filter)
        filters.addRow("Usage subclass", self.subclass_filter)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(filters)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.status_label)
        left_layout.addWidget(self.table, 1)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_summary)
        right_layout.addWidget(self.details_text, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        try:
            self._raw_df = load_table_from_sqlite(sqlite_path, OPS_DEVICE_STATUS_TABLE, self.limit_input.value())
            self._refresh_usage_filter_options()
            self.apply_filters()
            self.status_label.setText(f"Loaded {len(self._raw_df)} rows from {OPS_DEVICE_STATUS_TABLE}")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            self.status_label.setText("Failed to load data.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Devices Load Failed", str(exc))

    def apply_filters(self) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            return
        df = self._raw_df
        lic_token = self.licence_filter.text().strip().lower()
        site_token = self.site_filter.text().strip().lower()
        client_token = self.client_filter.text().strip().lower()
        usage_token = self.usage_filter.currentText().strip().lower()
        family_token = self.family_filter.currentText().strip().lower()
        subclass_token = self.subclass_filter.currentText().strip().lower()

        if lic_token:
            lic_col = "LICENCE_NO" if "LICENCE_NO" in df.columns else "licence_no" if "licence_no" in df.columns else ""
            if lic_col:
                vals = df[lic_col].fillna("").astype(str).str.lower()
                df = df[vals.str.contains(lic_token, regex=False)]
        if site_token:
            site_col = "SITE_ID" if "SITE_ID" in df.columns else "site_id" if "site_id" in df.columns else ""
            if site_col:
                vals = df[site_col].fillna("").astype(str).str.lower()
                df = df[vals.str.contains(site_token, regex=False)]
        if client_token:
            no_vals = (
                df["inferred_client_no"].fillna("").astype(str).str.lower()
                if "inferred_client_no" in df.columns
                else pd.Series([""] * len(df), index=df.index, dtype="object")
            )
            name_vals = (
                df["inferred_client_name"].fillna("").astype(str).str.lower()
                if "inferred_client_name" in df.columns
                else pd.Series([""] * len(df), index=df.index, dtype="object")
            )
            df = df[no_vals.str.contains(client_token, regex=False) | name_vals.str.contains(client_token, regex=False)]
        if usage_token and usage_token != "all":
            if "radio_usage_class" in df.columns:
                class_vals = df["radio_usage_class"].fillna("").astype(str).str.lower()
                df = df[class_vals.eq(usage_token)]
        if family_token and family_token != "all":
            if "radio_usage_family" in df.columns:
                vals = df["radio_usage_family"].fillna("").astype(str).str.lower()
                df = df[vals.eq(family_token)]
        if subclass_token and subclass_token != "all":
            if "radio_usage_subclass" in df.columns:
                vals = df["radio_usage_subclass"].fillna("").astype(str).str.lower()
                df = df[vals.eq(subclass_token)]

        self._filtered_df = df.reset_index(drop=True)
        self.model.set_dataframe(self._filtered_df)
        self.status_label.setText(f"Showing {len(self._filtered_df)} of {len(self._raw_df)} rows")
        self._select_first_row()

    def _refresh_usage_filter_options(self) -> None:
        current_class = self.usage_filter.currentText().strip()
        current_family = self.family_filter.currentText().strip()
        current_subclass = self.subclass_filter.currentText().strip()
        class_options = ["All"]
        family_options = ["All"]
        subclass_options = ["All"]
        if not self._raw_df.empty and "radio_usage_class" in self._raw_df.columns:
            classes = sorted(
                {
                    str(x).strip()
                    for x in self._raw_df["radio_usage_class"].fillna("").astype(str).tolist()
                    if str(x).strip()
                }
            )
            class_options.extend(classes)
        if not self._raw_df.empty and "radio_usage_family" in self._raw_df.columns:
            families = sorted(
                {
                    str(x).strip()
                    for x in self._raw_df["radio_usage_family"].fillna("").astype(str).tolist()
                    if str(x).strip()
                }
            )
            family_options.extend(families)
        if not self._raw_df.empty and "radio_usage_subclass" in self._raw_df.columns:
            subclasses = sorted(
                {
                    str(x).strip()
                    for x in self._raw_df["radio_usage_subclass"].fillna("").astype(str).tolist()
                    if str(x).strip()
                }
            )
            subclass_options.extend(subclasses)
        with QtCore.QSignalBlocker(self.usage_filter):
            self.usage_filter.clear()
            self.usage_filter.addItems(class_options)
            if current_class in class_options:
                self.usage_filter.setCurrentText(current_class)
        with QtCore.QSignalBlocker(self.family_filter):
            self.family_filter.clear()
            self.family_filter.addItems(family_options)
            if current_family in family_options:
                self.family_filter.setCurrentText(current_family)
        with QtCore.QSignalBlocker(self.subclass_filter):
            self.subclass_filter.clear()
            self.subclass_filter.addItems(subclass_options)
            if current_subclass in subclass_options:
                self.subclass_filter.setCurrentText(current_subclass)

    def _clear_details(self) -> None:
        self.details_summary.setText("No row selected.")
        self.details_text.setPlainText("")

    def _select_first_row(self) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        self.table.selectRow(0)
        self._update_details_for_row(0)

    def _on_table_sorted(self, sorted_df: pd.DataFrame) -> None:
        self._filtered_df = sorted_df.reset_index(drop=True)
        row = _selected_table_row(self.table)
        if 0 <= row < len(self._filtered_df):
            self._update_details_for_row(row)
            return
        self._clear_details()

    def _on_selection_changed(self, *_args) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        row = _selection_event_row(self.table, *_args)
        if row < 0:
            self._clear_details()
            return
        if row < 0 or row >= len(self._filtered_df):
            self._clear_details()
            return
        self._update_details_for_row(row)

    def _update_details_for_row(self, row: int) -> None:
        details = self._filtered_df.iloc[row].to_dict()
        licence_no = str(details.get("LICENCE_NO", details.get("licence_no", ""))).strip()
        site_id = str(details.get("SITE_ID", details.get("site_id", ""))).strip()
        self.details_summary.setText(
            f"SITE_ID: {site_id or '-'} | LICENCE_NO: {licence_no or '-'} | row {row + 1} of {len(self._filtered_df)}"
        )
        preferred = [
            "inferred_client_no",
            "inferred_client_name",
            "LICENCE_NO",
            "SITE_ID",
            "DEVICE_ID",
            "DEVICE_REGISTRATION_IDENTIFIER",
            "radio_usage_class",
            "radio_usage_family",
            "radio_usage_subclass",
            "radio_usage_confidence",
            "radio_usage_rationale",
            "EQUIPMENT_BAND",
            "CENTRE_FREQ",
            "POLARISATION",
        ]
        lines: List[str] = []
        for key in preferred:
            if key in details:
                lines.append(_detail_line(details, key))
        for key in sorted(details.keys()):
            key_l = str(key).lower()
            if key in preferred:
                continue
            if "inferred" in key_l or "freq" in key_l or "band" in key_l or "polar" in key_l or "client" in key_l:
                lines.append(_detail_line(details, key))
        if not lines:
            lines = [_detail_line(details, k) for k in details.keys()]
        self.details_text.setPlainText("\n".join(lines))

    def export_filtered_csv(self) -> None:
        if self._filtered_df.empty:
            QtWidgets.QMessageBox.information(self, "No Data", "There is no filtered device data to export.")
            return
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Devices CSV",
            "devices_filtered.csv",
            "CSV files (*.csv);;All files (*.*)",
        )
        if not filename:
            return
        self._filtered_df.to_csv(filename, index=False)
        self.status_label.setText(f"Exported {len(self._filtered_df)} rows to {filename}")


class ClassificationRelationshipsTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()
        self._device_df = pd.DataFrame()
        self._licence_status_df = pd.DataFrame()
        self._link_fact_df = pd.DataFrame()
        self._link_lic_df = pd.DataFrame()
        self._site_lookup: Dict[str, Dict[str, str]] = {}

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button = QtWidgets.QPushButton("Export Filtered CSV")
        self.export_button.clicked.connect(self.export_filtered_csv)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)

        self.class_filter = QtWidgets.QComboBox()
        self.class_filter.addItems(["All"])
        self.family_filter = QtWidgets.QComboBox()
        self.family_filter.addItems(["All"])
        self.subclass_filter = QtWidgets.QComboBox()
        self.subclass_filter.addItems(["All"])
        self.client_filter = QtWidgets.QLineEdit()
        self.site_filter = QtWidgets.QLineEdit()
        self.licence_filter = QtWidgets.QLineEdit()
        self.state_filter = QtWidgets.QLineEdit()
        for widget in [self.client_filter, self.site_filter, self.licence_filter, self.state_filter]:
            widget.textChanged.connect(self.apply_filters)
        for combo in [self.class_filter, self.family_filter, self.subclass_filter]:
            combo.currentIndexChanged.connect(lambda _i: self.apply_filters())

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.model = DataFrameTableModel()
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.model)
        _enable_click_column_sort(self.table, self.model, on_sorted=self._on_table_sorted)
        _enable_table_column_customization(self.table, settings_key="classification/main")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)

        self.details_title = QtWidgets.QLabel("Classification + Relationships (selected row)")
        self.details_summary = QtWidgets.QLabel("No row selected.")
        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)

        self.related_lic_title = QtWidgets.QLabel("Related Licences")
        self.related_lic_model = DataFrameTableModel()
        self.related_lic_table = QtWidgets.QTableView()
        self.related_lic_table.setModel(self.related_lic_model)
        _enable_click_column_sort(self.related_lic_table, self.related_lic_model)
        _enable_table_column_customization(self.related_lic_table, settings_key="classification/related_licences")
        self.related_lic_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.related_lic_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)

        self.related_link_title = QtWidgets.QLabel("Related Links")
        self.related_link_model = DataFrameTableModel()
        self.related_link_table = QtWidgets.QTableView()
        self.related_link_table.setModel(self.related_link_model)
        _enable_click_column_sort(self.related_link_table, self.related_link_model)
        _enable_table_column_customization(self.related_link_table, settings_key="classification/related_links")
        self.related_link_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.related_link_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(self.export_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        top.addStretch(1)

        filters = QtWidgets.QFormLayout()
        filters.addRow("Usage class", self.class_filter)
        filters.addRow("Usage family", self.family_filter)
        filters.addRow("Usage subclass", self.subclass_filter)
        filters.addRow("Client contains", self.client_filter)
        filters.addRow("Site contains", self.site_filter)
        filters.addRow("Licence contains", self.licence_filter)
        filters.addRow("State contains", self.state_filter)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(filters)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.status_label)
        left_layout.addWidget(self.table, 1)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_summary)
        right_layout.addWidget(self.details_text, 2)
        right_layout.addWidget(self.related_lic_title)
        right_layout.addWidget(self.related_lic_table, 2)
        right_layout.addWidget(self.related_link_title)
        right_layout.addWidget(self.related_link_table, 2)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, 1)

    def _pick_column(self, columns: List[str], candidates: List[str]) -> str:
        lookup = {str(c).strip().upper(): str(c) for c in columns}
        for cand in candidates:
            key = str(cand).strip().upper()
            if key in lookup:
                return lookup[key]
        return ""

    def _safe_load(self, sqlite_path: Path, table_name: str, limit: int = 0) -> pd.DataFrame:
        try:
            return load_table_from_sqlite(sqlite_path, table_name, limit)
        except Exception:
            return pd.DataFrame()

    def _build_site_lookup(self, site_df: pd.DataFrame) -> Dict[str, Dict[str, str]]:
        if site_df.empty:
            return {}
        cols = [str(c) for c in site_df.columns]
        site_col = self._pick_column(cols, ["SITE_ID", "site_id"])
        name_col = self._pick_column(cols, ["NAME", "site_name"])
        state_col = self._pick_column(cols, ["STATE", "state"])
        if not site_col:
            return {}
        out: Dict[str, Dict[str, str]] = {}
        for _, row in site_df.iterrows():
            sid = str(row.get(site_col, "")).strip()
            if not sid:
                continue
            out[sid] = {
                "site_name": str(row.get(name_col, "")).strip() if name_col else "",
                "site_state": str(row.get(state_col, "")).strip() if state_col else "",
            }
        return out

    def _join_preview(self, values: pd.Series, max_items: int = 5) -> str:
        unique = sorted(set([str(v).strip() for v in values.fillna("").astype(str).tolist() if str(v).strip()]))
        if not unique:
            return ""
        if len(unique) <= max_items:
            return ",".join(unique)
        shown = unique[:max_items]
        return ",".join(shown) + f",+{len(unique) - max_items}"

    def _build_overview_df(self, radio_df: pd.DataFrame) -> pd.DataFrame:
        if radio_df.empty:
            return pd.DataFrame()
        cols = [str(c) for c in radio_df.columns]
        site_col = self._pick_column(cols, ["site_id", "SITE_ID"])
        client_no_col = self._pick_column(cols, ["inferred_client_no"])
        client_name_col = self._pick_column(cols, ["inferred_client_name"])
        lic_col = self._pick_column(cols, ["licence_no", "LICENCE_NO"])
        class_col = self._pick_column(cols, ["radio_usage_class"])
        family_col = self._pick_column(cols, ["radio_usage_family"])
        subclass_col = self._pick_column(cols, ["radio_usage_subclass"])
        freq_col = self._pick_column(cols, ["frequency_mhz_norm"])
        bw_col = self._pick_column(cols, ["bandwidth_mhz_norm"])
        if not site_col or not lic_col or not class_col:
            return pd.DataFrame()

        df = radio_df.copy()
        df["_site_id"] = df[site_col].fillna("").astype(str).str.strip()
        df["_client_no"] = df[client_no_col].fillna("").astype(str).str.strip() if client_no_col else ""
        df["_client_name"] = df[client_name_col].fillna("").astype(str).str.strip() if client_name_col else ""
        df["_licence_no"] = df[lic_col].fillna("").astype(str).str.strip()
        df["_usage_class"] = df[class_col].fillna("").astype(str).str.strip()
        df["_usage_family"] = df[family_col].fillna("").astype(str).str.strip() if family_col else ""
        df["_usage_subclass"] = df[subclass_col].fillna("").astype(str).str.strip() if subclass_col else ""
        df["_freq_mhz"] = pd.to_numeric(df[freq_col], errors="coerce") if freq_col else pd.Series([pd.NA] * len(df), index=df.index)
        df["_bw_mhz"] = pd.to_numeric(df[bw_col], errors="coerce") if bw_col else pd.Series([pd.NA] * len(df), index=df.index)
        df = df[df["_site_id"].ne("") & df["_usage_class"].ne("")].copy()
        if df.empty:
            return pd.DataFrame()

        df["site_name"] = df["_site_id"].map(lambda s: self._site_lookup.get(s, {}).get("site_name", ""))
        df["site_state"] = df["_site_id"].map(lambda s: self._site_lookup.get(s, {}).get("site_state", ""))
        group_cols = [
            "_site_id",
            "site_name",
            "site_state",
            "_client_no",
            "_client_name",
            "_usage_class",
            "_usage_family",
            "_usage_subclass",
        ]
        grouped = (
            df.groupby(group_cols, dropna=False)
            .agg(
                device_count=("_licence_no", "size"),
                licence_count=("_licence_no", "nunique"),
                min_freq_mhz=("_freq_mhz", "min"),
                max_freq_mhz=("_freq_mhz", "max"),
                min_bandwidth_mhz=("_bw_mhz", "min"),
                max_bandwidth_mhz=("_bw_mhz", "max"),
                licence_preview=("_licence_no", self._join_preview),
            )
            .reset_index()
        )
        grouped = grouped.rename(
            columns={
                "_site_id": "site_id",
                "_client_no": "inferred_client_no",
                "_client_name": "inferred_client_name",
                "_usage_class": "radio_usage_class",
                "_usage_family": "radio_usage_family",
                "_usage_subclass": "radio_usage_subclass",
            }
        )
        return grouped.sort_values(by=["device_count", "licence_count"], ascending=[False, False]).reset_index(drop=True)

    def _reset_filter_options(self) -> None:
        current_class = self.class_filter.currentText().strip()
        current_family = self.family_filter.currentText().strip()
        current_subclass = self.subclass_filter.currentText().strip()

        class_opts = ["All"]
        family_opts = ["All"]
        subclass_opts = ["All"]
        if not self._raw_df.empty:
            if "radio_usage_class" in self._raw_df.columns:
                vals = sorted(set([x for x in self._raw_df["radio_usage_class"].fillna("").astype(str).str.strip().tolist() if x]))
                class_opts.extend(vals)
            if "radio_usage_family" in self._raw_df.columns:
                vals = sorted(set([x for x in self._raw_df["radio_usage_family"].fillna("").astype(str).str.strip().tolist() if x]))
                family_opts.extend(vals)
            if "radio_usage_subclass" in self._raw_df.columns:
                vals = sorted(set([x for x in self._raw_df["radio_usage_subclass"].fillna("").astype(str).str.strip().tolist() if x]))
                subclass_opts.extend(vals)

        with QtCore.QSignalBlocker(self.class_filter):
            self.class_filter.clear()
            self.class_filter.addItems(class_opts)
            if current_class in class_opts:
                self.class_filter.setCurrentText(current_class)
        with QtCore.QSignalBlocker(self.family_filter):
            self.family_filter.clear()
            self.family_filter.addItems(family_opts)
            if current_family in family_opts:
                self.family_filter.setCurrentText(current_family)
        with QtCore.QSignalBlocker(self.subclass_filter):
            self.subclass_filter.clear()
            self.subclass_filter.addItems(subclass_opts)
            if current_subclass in subclass_opts:
                self.subclass_filter.setCurrentText(current_subclass)

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        prefix = _validate_identifier(settings["db_table_prefix"], "db_table_prefix")
        try:
            radio_df = self._safe_load(sqlite_path, OPS_RADIO_CLASS_TABLE, self.limit_input.value())
            self._device_df = self._safe_load(sqlite_path, OPS_DEVICE_STATUS_TABLE, 0)
            self._licence_status_df = self._safe_load(sqlite_path, OPS_LICENCE_STATUS_TABLE, 0)
            self._link_fact_df = self._safe_load(sqlite_path, OPS_LINK_FACT_TABLE, 0)
            self._link_lic_df = self._safe_load(sqlite_path, OPS_LINK_LICENCE_TABLE, 0)
            site_df = self._safe_load(sqlite_path, f"{prefix}_site", 0)
            self._site_lookup = self._build_site_lookup(site_df)
            self._raw_df = self._build_overview_df(radio_df)
            self._reset_filter_options()
            self.apply_filters()
            self.status_label.setText(f"Loaded {len(self._raw_df)} classification relationship groups")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self._device_df = pd.DataFrame()
            self._licence_status_df = pd.DataFrame()
            self._link_fact_df = pd.DataFrame()
            self._link_lic_df = pd.DataFrame()
            self.model.set_dataframe(self._raw_df)
            self.related_lic_model.set_dataframe(pd.DataFrame())
            self.related_link_model.set_dataframe(pd.DataFrame())
            self._clear_details()
            self.status_label.setText("Failed to load classification relationships.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Classification Load Failed", str(exc))

    def apply_filters(self) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self.model.set_dataframe(self._raw_df)
            self.related_lic_model.set_dataframe(pd.DataFrame())
            self.related_link_model.set_dataframe(pd.DataFrame())
            self._clear_details()
            return
        df = self._raw_df
        class_token = self.class_filter.currentText().strip().lower()
        family_token = self.family_filter.currentText().strip().lower()
        subclass_token = self.subclass_filter.currentText().strip().lower()
        client_token = self.client_filter.text().strip().lower()
        site_token = self.site_filter.text().strip().lower()
        licence_token = self.licence_filter.text().strip().lower()
        state_token = self.state_filter.text().strip().lower()

        if class_token and class_token != "all" and "radio_usage_class" in df.columns:
            vals = df["radio_usage_class"].fillna("").astype(str).str.lower()
            df = df[vals.eq(class_token)]
        if family_token and family_token != "all" and "radio_usage_family" in df.columns:
            vals = df["radio_usage_family"].fillna("").astype(str).str.lower()
            df = df[vals.eq(family_token)]
        if subclass_token and subclass_token != "all" and "radio_usage_subclass" in df.columns:
            vals = df["radio_usage_subclass"].fillna("").astype(str).str.lower()
            df = df[vals.eq(subclass_token)]
        if client_token:
            c_no = df["inferred_client_no"].fillna("").astype(str).str.lower() if "inferred_client_no" in df.columns else pd.Series([""] * len(df), index=df.index)
            c_name = df["inferred_client_name"].fillna("").astype(str).str.lower() if "inferred_client_name" in df.columns else pd.Series([""] * len(df), index=df.index)
            df = df[c_no.str.contains(client_token, regex=False) | c_name.str.contains(client_token, regex=False)]
        if site_token:
            s_id = df["site_id"].fillna("").astype(str).str.lower() if "site_id" in df.columns else pd.Series([""] * len(df), index=df.index)
            s_name = df["site_name"].fillna("").astype(str).str.lower() if "site_name" in df.columns else pd.Series([""] * len(df), index=df.index)
            df = df[s_id.str.contains(site_token, regex=False) | s_name.str.contains(site_token, regex=False)]
        if licence_token and "licence_preview" in df.columns:
            vals = df["licence_preview"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(licence_token, regex=False)]
        if state_token and "site_state" in df.columns:
            vals = df["site_state"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(state_token, regex=False)]

        self._filtered_df = df.reset_index(drop=True)
        self.model.set_dataframe(self._filtered_df)
        self.status_label.setText(f"Showing {len(self._filtered_df)} of {len(self._raw_df)} groups")
        self._select_first_row()

    def _clear_details(self) -> None:
        self.details_summary.setText("No row selected.")
        self.details_text.setPlainText("")

    def _select_first_row(self) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        self.table.selectRow(0)
        self._update_details_for_row(0)

    def _on_table_sorted(self, sorted_df: pd.DataFrame) -> None:
        self._filtered_df = sorted_df.reset_index(drop=True)
        row = _selected_table_row(self.table)
        if 0 <= row < len(self._filtered_df):
            self._update_details_for_row(row)
            return
        self._clear_details()

    def _on_selection_changed(self, *_args) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        row = _selection_event_row(self.table, *_args)
        if row < 0:
            self._clear_details()
            return
        if row < 0 or row >= len(self._filtered_df):
            self._clear_details()
            return
        self._update_details_for_row(row)

    def _matching_devices(self, details: Dict[str, object]) -> pd.DataFrame:
        if self._device_df.empty:
            return pd.DataFrame()
        df = self._device_df.copy()
        site_id = str(details.get("site_id", "")).strip()
        client_no = str(details.get("inferred_client_no", "")).strip()
        usage_class = str(details.get("radio_usage_class", "")).strip()
        usage_family = str(details.get("radio_usage_family", "")).strip()
        usage_subclass = str(details.get("radio_usage_subclass", "")).strip()

        if site_id and "SITE_ID" in df.columns:
            vals = df["SITE_ID"].fillna("").astype(str).str.strip()
            df = df[vals.eq(site_id)]
        elif site_id and "site_id" in df.columns:
            vals = df["site_id"].fillna("").astype(str).str.strip()
            df = df[vals.eq(site_id)]
        if client_no and "inferred_client_no" in df.columns:
            vals = df["inferred_client_no"].fillna("").astype(str).str.strip()
            df = df[vals.eq(client_no)]
        if usage_class and "radio_usage_class" in df.columns:
            vals = df["radio_usage_class"].fillna("").astype(str).str.strip()
            df = df[vals.eq(usage_class)]
        if usage_family and "radio_usage_family" in df.columns:
            vals = df["radio_usage_family"].fillna("").astype(str).str.strip()
            df = df[vals.eq(usage_family)]
        if usage_subclass and "radio_usage_subclass" in df.columns:
            vals = df["radio_usage_subclass"].fillna("").astype(str).str.strip()
            df = df[vals.eq(usage_subclass)]
        return df

    def _build_related_licences(self, device_sub: pd.DataFrame) -> pd.DataFrame:
        if device_sub.empty:
            return pd.DataFrame()
        dcols = [str(c) for c in device_sub.columns]
        lic_col = self._pick_column(dcols, ["LICENCE_NO", "licence_no"])
        freq_col = self._pick_column(dcols, ["frequency_mhz_norm", "FREQUENCY_MHZ_NORM"])
        class_col = self._pick_column(dcols, ["radio_usage_class", "RADIO_USAGE_CLASS"])
        if not lic_col:
            return pd.DataFrame()
        work = device_sub.copy()
        work["_lic"] = work[lic_col].fillna("").astype(str).str.strip()
        work["_freq"] = pd.to_numeric(work[freq_col], errors="coerce") if freq_col else pd.Series([pd.NA] * len(work), index=work.index)
        work["_class"] = work[class_col].fillna("").astype(str) if class_col else pd.Series([""] * len(work), index=work.index)

        out = (
            work
            .groupby("_lic", dropna=False)
            .agg(
                device_count=("_lic", "size"),
                min_freq_mhz=("_freq", "min"),
                max_freq_mhz=("_freq", "max"),
                class_preview=("_class", self._join_preview),
            )
            .reset_index()
            .rename(columns={"_lic": "licence_no"})
        )
        out = out[out["licence_no"].astype(str).str.strip().ne("")].copy()

        if not out.empty and not self._licence_status_df.empty and "licence_no" in self._licence_status_df.columns:
            lic = self._licence_status_df.copy()
            merge_cols = [c for c in ["licence_no", "expiry_bucket", "days_to_expiry", "mapping_status", "renewal_risk"] if c in lic.columns]
            if merge_cols:
                lic = lic[merge_cols].copy()
                out = out.merge(lic, on="licence_no", how="left")
        return out.sort_values(by=["device_count", "licence_no"], ascending=[False, True]).reset_index(drop=True)

    def _build_related_links(self, related_lic_df: pd.DataFrame, *, site_id: str) -> pd.DataFrame:
        if related_lic_df.empty or self._link_lic_df.empty:
            return pd.DataFrame()
        lic_col_related = self._pick_column([str(c) for c in related_lic_df.columns], ["licence_no", "LICENCE_NO"])
        lic_col_link = self._pick_column([str(c) for c in self._link_lic_df.columns], ["licence_no", "LICENCE_NO"])
        if not lic_col_related or not lic_col_link:
            return pd.DataFrame()
        lic_set = set([x for x in related_lic_df[lic_col_related].fillna("").astype(str).str.strip().tolist() if x])
        if not lic_set:
            return pd.DataFrame()
        sub = self._link_lic_df[self._link_lic_df[lic_col_link].fillna("").astype(str).str.strip().isin(lic_set)].copy()
        if sub.empty:
            return pd.DataFrame()
        if lic_col_link != "licence_no":
            sub["licence_no"] = sub[lic_col_link]

        if not self._link_fact_df.empty and "link_fact_id" in sub.columns and "link_fact_id" in self._link_fact_df.columns:
            fact_cols = [
                c
                for c in [
                    "link_fact_id",
                    "site_a_id",
                    "site_b_id",
                    "path_km",
                    "mw_band_class",
                    "renewal_risk",
                    "mapping_status",
                    "inferred_client_name",
                ]
                if c in self._link_fact_df.columns
            ]
            fact = self._link_fact_df[fact_cols].copy()
            sub = sub.merge(fact, on="link_fact_id", how="left")
        if site_id:
            site_a = sub["site_a_id"].fillna("").astype(str).str.strip() if "site_a_id" in sub.columns else pd.Series([""] * len(sub), index=sub.index)
            site_b = sub["site_b_id"].fillna("").astype(str).str.strip() if "site_b_id" in sub.columns else pd.Series([""] * len(sub), index=sub.index)
            sub = sub[site_a.eq(site_id) | site_b.eq(site_id)]
        if sub.empty:
            return pd.DataFrame()

        keep = [
            c
            for c in [
                "link_fact_id",
                "licence_no",
                "site_a_id",
                "site_b_id",
                "path_km",
                "mapping_status",
                "renewal_risk",
                "mw_band_class",
                "inferred_client_name",
            ]
            if c in sub.columns
        ]
        out = sub[keep].drop_duplicates().reset_index(drop=True)
        return out

    def _update_details_for_row(self, row: int) -> None:
        details = self._filtered_df.iloc[row].to_dict()
        site_id = str(details.get("site_id", "")).strip()
        site_name = str(details.get("site_name", "")).strip()
        client = str(details.get("inferred_client_name", "")).strip()
        usage_class = str(details.get("radio_usage_class", "")).strip()
        self.details_summary.setText(
            f"SITE: {site_id or '-'} {('(' + site_name + ')') if site_name else ''} | CLIENT: {client or '-'} | CLASS: {usage_class or '-'}"
        )
        preferred = [
            "site_id",
            "site_name",
            "site_state",
            "inferred_client_no",
            "inferred_client_name",
            "radio_usage_class",
            "radio_usage_family",
            "radio_usage_subclass",
            "device_count",
            "licence_count",
            "min_freq_mhz",
            "max_freq_mhz",
            "min_bandwidth_mhz",
            "max_bandwidth_mhz",
            "licence_preview",
        ]
        lines: List[str] = []
        for key in preferred:
            if key in details:
                lines.append(_detail_line(details, key))
        self.details_text.setPlainText("\n".join(lines))

        matched_devices = self._matching_devices(details)
        related_lic = self._build_related_licences(matched_devices)
        self.related_lic_model.set_dataframe(related_lic)
        related_links = self._build_related_links(related_lic, site_id=site_id)
        self.related_link_model.set_dataframe(related_links)

    def export_filtered_csv(self) -> None:
        if self._filtered_df.empty:
            QtWidgets.QMessageBox.information(self, "No Data", "There is no filtered classification data to export.")
            return
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Classification Relationships CSV",
            "classification_relationships_filtered.csv",
            "CSV files (*.csv);;All files (*.*)",
        )
        if not filename:
            return
        self._filtered_df.to_csv(filename, index=False)
        self.status_label.setText(f"Exported {len(self._filtered_df)} rows to {filename}")


class MobileTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()
        self._detail_by_key: Dict[str, Dict[str, object]] = {}

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button = QtWidgets.QPushButton("Export Filtered CSV")
        self.export_button.clicked.connect(self.export_filtered_csv)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)

        self.site_filter = QtWidgets.QLineEdit()
        self.state_filter = QtWidgets.QLineEdit()
        self.client_filter = QtWidgets.QLineEdit()
        self.band_filter = QtWidgets.QLineEdit()
        self.operator_filter = QtWidgets.QComboBox()
        self.operator_filter.addItems(
            [
                "All",
                "Telstra",
                "Optus",
                "TPG Telecom (Vodafone)",
                "Unknown/Other Mobile",
                "Unknown/Other",
            ]
        )
        self.tech_filter = QtWidgets.QComboBox()
        self.tech_filter.addItems(["All", "5G", "4G", "3G", "Unknown"])
        for widget in [self.site_filter, self.state_filter, self.client_filter, self.band_filter]:
            widget.textChanged.connect(self.apply_filters)
        self.operator_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.tech_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.model = DataFrameTableModel()
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.model)
        _enable_click_column_sort(self.table, self.model, on_sorted=self._on_table_sorted)
        _enable_table_column_customization(self.table, settings_key="mobile/main")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)

        self.details_title = QtWidgets.QLabel("Mobile Site Details (selected row)")
        self.details_summary = QtWidgets.QLabel("No row selected.")
        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)
        self.sector_title = QtWidgets.QLabel("Antenna Sector Detail")
        self.sector_model = DataFrameTableModel()
        self.sector_table = QtWidgets.QTableView()
        self.sector_table.setModel(self.sector_model)
        self.sector_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.sector_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.sector_table.verticalHeader().setVisible(False)
        self.sector_table.setSortingEnabled(False)
        _enable_table_column_customization(self.sector_table, settings_key="mobile/sectors")

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(self.export_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        top.addStretch(1)

        filters = QtWidgets.QFormLayout()
        filters.addRow("SITE_ID / Name contains", self.site_filter)
        filters.addRow("STATE contains", self.state_filter)
        filters.addRow("Client contains", self.client_filter)
        filters.addRow("Band contains", self.band_filter)
        filters.addRow("Operator", self.operator_filter)
        filters.addRow("Technology", self.tech_filter)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(filters)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.status_label)
        left_layout.addWidget(self.table, 1)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_summary)
        right_layout.addWidget(self.details_text, 1)
        right_layout.addWidget(self.sector_title)
        right_layout.addWidget(self.sector_table, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

    def _pick_column(self, columns: List[str], candidates: List[str]) -> str:
        lookup = {str(c).strip().upper(): str(c) for c in columns}
        for cand in candidates:
            key = str(cand).strip().upper()
            if key in lookup:
                return lookup[key]
        return ""

    def _safe_load(self, sqlite_path: Path, table_name: str, limit: int) -> pd.DataFrame:
        try:
            return load_table_from_sqlite(sqlite_path, table_name, limit)
        except Exception:
            return pd.DataFrame()

    def _split_csv_tokens(self, raw: object) -> List[str]:
        text = str(raw or "").strip()
        if not text:
            return []
        text = text.replace(";", ",").replace("|", ",")
        return [x.strip() for x in text.split(",") if x.strip()]

    def _to_float(self, value: object) -> Optional[float]:
        try:
            f = float(str(value).strip())
        except Exception:
            return None
        if pd.isna(f):
            return None
        return float(f)

    def _bucket_azimuth(self, value: object) -> Optional[int]:
        az = self._to_float(value)
        if az is None:
            return None
        az_norm = az % 360.0
        return int(round(az_norm / 10.0) * 10) % 360

    def _normalize_freq(self, row: pd.Series, freq_col: str) -> Optional[float]:
        raw = row.get(freq_col, "")
        return normalize_frequency_mhz(raw)

    def _normalize_bw(self, row: pd.Series, bw_col: str) -> Optional[float]:
        raw = row.get(bw_col, "")
        return normalize_bandwidth_mhz(raw)

    def _derive_mobile_table(
        self,
        device_df: pd.DataFrame,
        site_df: pd.DataFrame,
    ) -> Tuple[pd.DataFrame, Dict[str, Dict[str, object]]]:
        out_cols = [
            "site_id",
            "site_name",
            "state",
            "operator",
            "client_names",
            "licence_count",
            "device_rows",
            "carrier_count",
            "sector_count",
            "bands",
            "tech_mix",
            "nr_carriers",
            "lte_carriers",
            "legacy_carriers",
            "max_bandwidth_mhz",
            "lat",
            "lon",
        ]
        if device_df.empty:
            return pd.DataFrame(columns=out_cols), {}

        dev = device_df.copy()
        cols = [str(c) for c in dev.columns]
        site_col = self._pick_column(cols, ["SITE_ID", "site_id"])
        if not site_col:
            return pd.DataFrame(columns=out_cols), {}
        usage_col = self._pick_column(cols, ["radio_usage_class"])
        operator_col = self._pick_column(cols, ["mobile_operator_guess"])
        band_col = self._pick_column(cols, ["mobile_band_label"])
        gen_col = self._pick_column(cols, ["mobile_generation_guess"])
        client_name_col = self._pick_column(cols, ["inferred_client_name"])
        lic_col = self._pick_column(cols, ["LICENCE_NO", "licence_no"])
        az_col = self._pick_column(cols, ["AZIMUTH", "azimuth"])
        freq_col = self._pick_column(cols, ["frequency_mhz_norm", "FREQUENCY", "CARRIER_FREQ", "CENTER_FREQUENCY"])
        bw_col = self._pick_column(cols, ["bandwidth_mhz_norm", "BANDWIDTH", "CHANNEL_BANDWIDTH"])

        if usage_col:
            usage_vals = dev[usage_col].fillna("").astype(str).str.strip().str.lower()
            dev = dev[usage_vals.eq("mobile_3g_4g_5g")].copy()
        if dev.empty:
            return pd.DataFrame(columns=out_cols), {}

        site_lookup: Dict[str, Dict[str, object]] = {}
        if not site_df.empty:
            scols = [str(c) for c in site_df.columns]
            s_site_col = self._pick_column(scols, ["SITE_ID", "site_id"])
            s_name_col = self._pick_column(scols, ["NAME", "SITE_NAME", "site_name"])
            s_state_col = self._pick_column(scols, ["STATE", "state"])
            s_lat_col = self._pick_column(scols, ["LATITUDE", "lat", "latitude"])
            s_lon_col = self._pick_column(scols, ["LONGITUDE", "lon", "longitude"])
            if s_site_col:
                for _, row in site_df.iterrows():
                    sid = str(row.get(s_site_col, "")).strip()
                    if not sid:
                        continue
                    site_lookup[sid] = {
                        "site_name": str(row.get(s_name_col, "")).strip() if s_name_col else "",
                        "state": str(row.get(s_state_col, "")).strip() if s_state_col else "",
                        "lat": row.get(s_lat_col, "") if s_lat_col else "",
                        "lon": row.get(s_lon_col, "") if s_lon_col else "",
                    }

        rows: List[Dict[str, object]] = []
        details: Dict[str, Dict[str, object]] = {}
        dev["_site_key"] = dev[site_col].fillna("").astype(str).str.strip()
        dev = dev[dev["_site_key"].ne("")]
        if operator_col:
            dev["_op_key"] = dev[operator_col].fillna("").astype(str).str.strip().replace("", "Unknown/Other")
        else:
            dev["_op_key"] = "Unknown/Other"

        for (site_id, operator), sub in dev.groupby(["_site_key", "_op_key"]):
            site_meta = site_lookup.get(site_id, {})
            licence_count = 0
            if lic_col:
                licence_count = len(set([x for x in sub[lic_col].fillna("").astype(str).str.strip().tolist() if x]))

            freq_values: List[float] = []
            bw_values: List[float] = []
            if freq_col:
                for _, drow in sub.iterrows():
                    f = self._normalize_freq(drow, freq_col)
                    if f is not None and f > 0:
                        freq_values.append(f)
            if bw_col:
                for _, drow in sub.iterrows():
                    b = self._normalize_bw(drow, bw_col)
                    if b is not None and b > 0:
                        bw_values.append(b)

            carrier_keys = set([round(v, 3) for v in freq_values])
            carrier_count = len(carrier_keys)

            band_set: List[str] = []
            if band_col:
                for raw in sub[band_col].fillna("").astype(str).tolist():
                    for token in self._split_csv_tokens(raw):
                        if token and token not in band_set:
                            band_set.append(token)

            gen_vals: List[str] = []
            if gen_col:
                gen_vals = [x for x in sub[gen_col].fillna("").astype(str).str.strip().tolist() if x]
            gen_unique = sorted(set(gen_vals))

            az_buckets: List[int] = []
            if az_col:
                for raw in sub[az_col].tolist():
                    b = self._bucket_azimuth(raw)
                    if b is not None:
                        az_buckets.append(b)
            sector_count = len(set(az_buckets))

            nr_carriers = 0
            lte_carriers = 0
            legacy_carriers = 0
            if gen_col and freq_col:
                carrier_by_gen: Dict[str, set[float]] = {"nr": set(), "lte": set(), "legacy": set()}
                for _, drow in sub.iterrows():
                    f = self._normalize_freq(drow, freq_col)
                    if f is None:
                        continue
                    g = str(drow.get(gen_col, "")).strip().lower()
                    key = round(f, 3)
                    if "5g" in g or "nr" in g:
                        carrier_by_gen["nr"].add(key)
                    elif "4g" in g or "lte" in g:
                        carrier_by_gen["lte"].add(key)
                    elif "3g" in g or "legacy" in g:
                        carrier_by_gen["legacy"].add(key)
                nr_carriers = len(carrier_by_gen["nr"])
                lte_carriers = len(carrier_by_gen["lte"])
                legacy_carriers = len(carrier_by_gen["legacy"])

            client_names = ""
            if client_name_col:
                client_names = ",".join(
                    sorted(
                        set([x for x in sub[client_name_col].fillna("").astype(str).str.strip().tolist() if x])
                    )
                )

            max_bw = max(bw_values) if bw_values else None
            row_key = f"{site_id}|{operator}"
            rows.append(
                {
                    "site_id": site_id,
                    "site_name": str(site_meta.get("site_name", "")),
                    "state": str(site_meta.get("state", "")),
                    "operator": operator,
                    "client_names": client_names,
                    "licence_count": licence_count,
                    "device_rows": len(sub),
                    "carrier_count": carrier_count,
                    "sector_count": sector_count,
                    "bands": ",".join(sorted(set(band_set))),
                    "tech_mix": ",".join(gen_unique),
                    "nr_carriers": nr_carriers,
                    "lte_carriers": lte_carriers,
                    "legacy_carriers": legacy_carriers,
                    "max_bandwidth_mhz": "" if max_bw is None else round(float(max_bw), 3),
                    "lat": site_meta.get("lat", ""),
                    "lon": site_meta.get("lon", ""),
                }
            )

            sector_rows: List[Dict[str, object]] = []
            if az_col:
                sector_map: Dict[str, Dict[str, object]] = {}
                for _, drow in sub.iterrows():
                    sb = self._bucket_azimuth(drow.get(az_col, ""))
                    sector_key = "unknown" if sb is None else str(int(sb))
                    band_val = str(drow.get(band_col, "")).strip() if band_col else ""
                    gen_val = str(drow.get(gen_col, "")).strip() if gen_col else ""
                    freq_val = self._normalize_freq(drow, freq_col) if freq_col else None
                    entry = sector_map.setdefault(
                        sector_key,
                        {
                            "bands": set(),
                            "techs": set(),
                            "freqs": set(),
                            "rows": 0,
                        },
                    )
                    if band_val:
                        for t in self._split_csv_tokens(band_val):
                            entry["bands"].add(t)
                    if gen_val:
                        entry["techs"].add(gen_val)
                    if freq_val is not None:
                        entry["freqs"].add(round(freq_val, 3))
                    entry["rows"] = int(entry["rows"]) + 1

                for sector_key, meta in sorted(sector_map.items(), key=lambda kv: (kv[0] == "unknown", kv[0])):
                    sector_rows.append(
                        {
                            "sector": sector_key,
                            "rows": int(meta["rows"]),
                            "bands": ",".join(sorted(meta["bands"])),
                            "tech_mix": ",".join(sorted(meta["techs"])),
                            "carrier_count": len(meta["freqs"]),
                        }
                    )

            details[row_key] = {
                "site_id": site_id,
                "operator": operator,
                "site_name": str(site_meta.get("site_name", "")),
                "state": str(site_meta.get("state", "")),
                "client_names": client_names,
                "bands": ",".join(sorted(set(band_set))),
                "tech_mix": ",".join(gen_unique),
                "sector_rows": sector_rows,
                "device_rows": len(sub),
            }

        df = pd.DataFrame(rows, columns=out_cols).sort_values(by=["operator", "state", "site_id"]).reset_index(drop=True)
        return df, details

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        prefix = _validate_identifier(settings["db_table_prefix"], "db_table_prefix")
        try:
            device_df = self._safe_load(sqlite_path, OPS_DEVICE_STATUS_TABLE, self.limit_input.value())
            site_df = self._safe_load(sqlite_path, f"{prefix}_site", 0)
            self._raw_df, self._detail_by_key = self._derive_mobile_table(device_df, site_df)
            self.apply_filters()
            self.status_label.setText(f"Loaded {len(self._raw_df)} mobile operator site rows")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self._detail_by_key = {}
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            self.status_label.setText("Failed to load mobile data.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Mobile Load Failed", str(exc))

    def apply_filters(self) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self.model.set_dataframe(self._raw_df)
            self._clear_details()
            return

        df = self._raw_df
        site_token = self.site_filter.text().strip().lower()
        state_token = self.state_filter.text().strip().lower()
        client_token = self.client_filter.text().strip().lower()
        band_token = self.band_filter.text().strip().lower()
        op_token = self.operator_filter.currentText().strip()
        tech_token = self.tech_filter.currentText().strip().lower()

        if site_token:
            site_vals = df["site_id"].fillna("").astype(str).str.lower()
            name_vals = df["site_name"].fillna("").astype(str).str.lower()
            df = df[site_vals.str.contains(site_token, regex=False) | name_vals.str.contains(site_token, regex=False)]
        if state_token:
            vals = df["state"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(state_token, regex=False)]
        if client_token:
            vals = df["client_names"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(client_token, regex=False)]
        if band_token:
            vals = df["bands"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(band_token, regex=False)]
        if op_token and op_token != "All":
            vals = df["operator"].fillna("").astype(str)
            df = df[vals.eq(op_token)]
        if tech_token and tech_token != "all":
            vals = df["tech_mix"].fillna("").astype(str).str.lower()
            if tech_token == "unknown":
                df = df[vals.eq("") | vals.str.contains("unknown", regex=False)]
            elif tech_token == "5g":
                df = df[vals.str.contains("5g", regex=False) | vals.str.contains("nr", regex=False)]
            elif tech_token == "4g":
                df = df[vals.str.contains("4g", regex=False) | vals.str.contains("lte", regex=False)]
            elif tech_token == "3g":
                df = df[vals.str.contains("3g", regex=False) | vals.str.contains("legacy", regex=False)]

        self._filtered_df = df.reset_index(drop=True)
        self.model.set_dataframe(self._filtered_df)
        self.status_label.setText(f"Showing {len(self._filtered_df)} of {len(self._raw_df)} rows")
        self._select_first_row()

    def _clear_details(self) -> None:
        self.details_summary.setText("No row selected.")
        self.details_text.setPlainText("")
        self.sector_model.set_dataframe(
            pd.DataFrame(columns=["sector", "rows", "carrier_count", "bands", "tech_mix"])
        )

    def _select_first_row(self) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        self.table.selectRow(0)
        self._update_details_for_row(0)

    def _on_table_sorted(self, sorted_df: pd.DataFrame) -> None:
        self._filtered_df = sorted_df.reset_index(drop=True)
        row = _selected_table_row(self.table)
        if 0 <= row < len(self._filtered_df):
            self._update_details_for_row(row)
            return
        self._clear_details()

    def _on_selection_changed(self, *_args) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        row = _selection_event_row(self.table, *_args)
        if row < 0:
            self._clear_details()
            return
        if row < 0 or row >= len(self._filtered_df):
            self._clear_details()
            return
        self._update_details_for_row(row)

    def _update_details_for_row(self, row: int) -> None:
        details = self._filtered_df.iloc[row].to_dict()
        site_id = str(details.get("site_id", "")).strip()
        operator = str(details.get("operator", "")).strip()
        row_key = f"{site_id}|{operator}"
        extra = self._detail_by_key.get(row_key, {})
        self.details_summary.setText(
            f"SITE_ID: {site_id or '-'} | {operator or '-'} | row {row + 1} of {len(self._filtered_df)}"
        )
        lines: List[str] = []
        for key in [
            "site_name",
            "state",
            "operator",
            "client_names",
            "bands",
            "tech_mix",
            "sector_count",
            "carrier_count",
            "nr_carriers",
            "lte_carriers",
            "legacy_carriers",
            "max_bandwidth_mhz",
            "lat",
            "lon",
        ]:
            if key in details:
                lines.append(_detail_line(details, key))

        sector_df = pd.DataFrame(columns=["sector", "rows", "carrier_count", "bands", "tech_mix"])
        sector_rows = extra.get("sector_rows", [])
        if isinstance(sector_rows, list) and sector_rows:
            cleaned: List[Dict[str, object]] = []
            for sector in sector_rows:
                if not isinstance(sector, dict):
                    continue
                cleaned.append(
                    {
                        "sector": sector.get("sector", "unknown"),
                        "rows": sector.get("rows", 0),
                        "carrier_count": sector.get("carrier_count", 0),
                        "bands": sector.get("bands", ""),
                        "tech_mix": sector.get("tech_mix", ""),
                    }
                )
            if cleaned:
                sector_df = pd.DataFrame(
                    cleaned, columns=["sector", "rows", "carrier_count", "bands", "tech_mix"]
                )

        self.details_text.setPlainText("\n".join(lines))
        self.sector_model.set_dataframe(sector_df)
        self.sector_table.resizeColumnsToContents()

    def export_filtered_csv(self) -> None:
        if self._filtered_df.empty:
            QtWidgets.QMessageBox.information(self, "No Data", "There is no filtered mobile-site data to export.")
            return
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Mobile Sites CSV",
            "mobile_sites_filtered.csv",
            "CSV files (*.csv);;All files (*.*)",
        )
        if not filename:
            return
        self._filtered_df.to_csv(filename, index=False)
        self.status_label.setText(f"Exported {len(self._filtered_df)} rows to {filename}")


class MicrowaveTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()
        self._link_lic_df = pd.DataFrame()

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button = QtWidgets.QPushButton("Export Filtered CSV")
        self.export_button.clicked.connect(self.export_filtered_csv)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)

        self.site_filter = QtWidgets.QLineEdit()
        self.client_filter = QtWidgets.QLineEdit()
        self.state_filter = QtWidgets.QLineEdit()
        self.band_class_filter = QtWidgets.QComboBox()
        self.band_class_filter.addItems(["All"])
        self.risk_filter = QtWidgets.QComboBox()
        self.risk_filter.addItems(["All", "low", "watch", "medium", "high", "expired", "unknown"])
        self.mapping_filter = QtWidgets.QComboBox()
        self.mapping_filter.addItems(["All", "mapped", "partial", "inferred_only", "ambiguous", "unmapped", "unknown"])
        self.min_freq_ghz_input = QtWidgets.QDoubleSpinBox()
        self.min_freq_ghz_input.setRange(5.0, 120.0)
        self.min_freq_ghz_input.setDecimals(1)
        self.min_freq_ghz_input.setSingleStep(0.5)
        self.min_freq_ghz_input.setValue(5.0)
        for widget in [self.site_filter, self.client_filter, self.state_filter]:
            widget.textChanged.connect(self.apply_filters)
        self.band_class_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.risk_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.mapping_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.min_freq_ghz_input.valueChanged.connect(lambda _v: self.apply_filters())

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.model = DataFrameTableModel()
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.model)
        _enable_click_column_sort(self.table, self.model, on_sorted=self._on_table_sorted)
        _enable_table_column_customization(self.table, settings_key="microwave/main")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)

        self.details_title = QtWidgets.QLabel("Microwave Link Details (selected link)")
        self.details_summary = QtWidgets.QLabel("No row selected.")
        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)

        self.licences_title = QtWidgets.QLabel("Associated Licences")
        self.licences_model = DataFrameTableModel()
        self.licences_table = QtWidgets.QTableView()
        self.licences_table.setModel(self.licences_model)
        _enable_click_column_sort(self.licences_table, self.licences_model)
        _enable_table_column_customization(self.licences_table, settings_key="microwave/licences")
        self.licences_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.licences_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(self.export_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        top.addStretch(1)

        filters = QtWidgets.QFormLayout()
        filters.addRow("SITE contains", self.site_filter)
        filters.addRow("Client contains", self.client_filter)
        filters.addRow("STATE contains", self.state_filter)
        filters.addRow("Band class", self.band_class_filter)
        filters.addRow("Renewal risk", self.risk_filter)
        filters.addRow("Mapping status", self.mapping_filter)
        filters.addRow("Min frequency (GHz)", self.min_freq_ghz_input)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(filters)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.status_label)
        left_layout.addWidget(self.table, 1)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_summary)
        right_layout.addWidget(self.details_text, 2)
        right_layout.addWidget(self.licences_title)
        right_layout.addWidget(self.licences_table, 2)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, 1)

    def _pick_column(self, columns: List[str], candidates: List[str]) -> str:
        lookup = {str(c).strip().upper(): str(c) for c in columns}
        for cand in candidates:
            key = str(cand).strip().upper()
            if key in lookup:
                return lookup[key]
        return ""

    def _safe_load(self, sqlite_path: Path, table_name: str, limit: int) -> pd.DataFrame:
        try:
            return load_table_from_sqlite(sqlite_path, table_name, limit)
        except Exception:
            return pd.DataFrame()

    def _enrich_link_fact_with_site_meta(self, link_df: pd.DataFrame, site_df: pd.DataFrame) -> pd.DataFrame:
        if link_df.empty or site_df.empty:
            return link_df
        out = link_df.copy()
        scols = [str(c) for c in site_df.columns]
        site_col = self._pick_column(scols, ["SITE_ID", "site_id"])
        state_col = self._pick_column(scols, ["STATE", "state"])
        name_col = self._pick_column(scols, ["NAME", "SITE_NAME", "site_name"])
        if not site_col:
            return out

        state_lookup: Dict[str, str] = {}
        name_lookup: Dict[str, str] = {}
        for _, row in site_df.iterrows():
            sid = str(row.get(site_col, "")).strip()
            if not sid:
                continue
            if state_col:
                state_lookup[sid] = str(row.get(state_col, "")).strip()
            if name_col:
                name_lookup[sid] = str(row.get(name_col, "")).strip()

        out["site_a_state"] = out["site_a_id"].fillna("").astype(str).map(lambda s: state_lookup.get(s.strip(), ""))
        out["site_b_state"] = out["site_b_id"].fillna("").astype(str).map(lambda s: state_lookup.get(s.strip(), ""))
        out["site_a_name"] = out["site_a_id"].fillna("").astype(str).map(lambda s: name_lookup.get(s.strip(), ""))
        out["site_b_name"] = out["site_b_id"].fillna("").astype(str).map(lambda s: name_lookup.get(s.strip(), ""))
        return out

    def _build_base_microwave_df(self, link_fact_df: pd.DataFrame) -> pd.DataFrame:
        if link_fact_df.empty:
            return link_fact_df
        df = link_fact_df.copy()
        if "mw_above_5ghz" in df.columns:
            flags = pd.to_numeric(df["mw_above_5ghz"], errors="coerce").fillna(0)
            df = df[flags.ge(1)]
        elif "freq_high_mhz" in df.columns:
            highs = pd.to_numeric(df["freq_high_mhz"], errors="coerce").fillna(0)
            df = df[highs.ge(5000.0)]
        if df.empty:
            return df
        if "path_label" not in df.columns:
            a_vals = df["site_a_id"].fillna("").astype(str)
            b_vals = df["site_b_id"].fillna("").astype(str)
            df["path_label"] = a_vals + " -> " + b_vals
        return df.reset_index(drop=True)

    def _reset_band_filter(self, df: pd.DataFrame) -> None:
        current = self.band_class_filter.currentText().strip()
        classes: List[str] = []
        if not df.empty and "mw_band_class" in df.columns:
            classes = sorted(set([x for x in df["mw_band_class"].fillna("").astype(str).str.strip().tolist() if x]))
        self.band_class_filter.blockSignals(True)
        self.band_class_filter.clear()
        self.band_class_filter.addItem("All")
        for c in classes:
            self.band_class_filter.addItem(c)
        if current and current in classes:
            self.band_class_filter.setCurrentText(current)
        else:
            self.band_class_filter.setCurrentText("All")
        self.band_class_filter.blockSignals(False)

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        prefix = _validate_identifier(settings["db_table_prefix"], "db_table_prefix")
        try:
            link_fact_df = self._safe_load(sqlite_path, OPS_LINK_FACT_TABLE, self.limit_input.value())
            self._link_lic_df = self._safe_load(sqlite_path, OPS_LINK_LICENCE_TABLE, 0)
            site_df = self._safe_load(sqlite_path, f"{prefix}_site", 0)
            link_fact_df = self._enrich_link_fact_with_site_meta(link_fact_df, site_df)
            self._raw_df = self._build_base_microwave_df(link_fact_df)
            self._reset_band_filter(self._raw_df)
            self.apply_filters()
            self.status_label.setText(f"Loaded {len(self._raw_df)} microwave links (>5 GHz)")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self._link_lic_df = pd.DataFrame()
            self.model.set_dataframe(self._raw_df)
            self.licences_model.set_dataframe(pd.DataFrame())
            self._clear_details()
            self.status_label.setText("Failed to load microwave links.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Microwave Load Failed", str(exc))

    def apply_filters(self) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self.model.set_dataframe(self._raw_df)
            self.licences_model.set_dataframe(pd.DataFrame())
            self._clear_details()
            return

        df = self._raw_df
        site_token = self.site_filter.text().strip().lower()
        client_token = self.client_filter.text().strip().lower()
        state_token = self.state_filter.text().strip().lower()
        band_class = self.band_class_filter.currentText().strip().lower()
        risk_token = self.risk_filter.currentText().strip().lower()
        map_token = self.mapping_filter.currentText().strip().lower()
        min_freq_ghz = float(self.min_freq_ghz_input.value())

        if site_token:
            site_a = df["site_a_id"].fillna("").astype(str).str.lower() if "site_a_id" in df.columns else pd.Series([""] * len(df), index=df.index)
            site_b = df["site_b_id"].fillna("").astype(str).str.lower() if "site_b_id" in df.columns else pd.Series([""] * len(df), index=df.index)
            name_a = df["site_a_name"].fillna("").astype(str).str.lower() if "site_a_name" in df.columns else pd.Series([""] * len(df), index=df.index)
            name_b = df["site_b_name"].fillna("").astype(str).str.lower() if "site_b_name" in df.columns else pd.Series([""] * len(df), index=df.index)
            df = df[
                site_a.str.contains(site_token, regex=False)
                | site_b.str.contains(site_token, regex=False)
                | name_a.str.contains(site_token, regex=False)
                | name_b.str.contains(site_token, regex=False)
            ]

        if client_token:
            no_vals = df["inferred_client_no"].fillna("").astype(str).str.lower() if "inferred_client_no" in df.columns else pd.Series([""] * len(df), index=df.index)
            name_vals = df["inferred_client_name"].fillna("").astype(str).str.lower() if "inferred_client_name" in df.columns else pd.Series([""] * len(df), index=df.index)
            df = df[no_vals.str.contains(client_token, regex=False) | name_vals.str.contains(client_token, regex=False)]

        if state_token:
            st_a = df["site_a_state"].fillna("").astype(str).str.lower() if "site_a_state" in df.columns else pd.Series([""] * len(df), index=df.index)
            st_b = df["site_b_state"].fillna("").astype(str).str.lower() if "site_b_state" in df.columns else pd.Series([""] * len(df), index=df.index)
            df = df[st_a.str.contains(state_token, regex=False) | st_b.str.contains(state_token, regex=False)]

        if band_class and band_class != "all" and "mw_band_class" in df.columns:
            vals = df["mw_band_class"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.eq(band_class)]

        if risk_token and risk_token != "all" and "renewal_risk" in df.columns:
            vals = df["renewal_risk"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.eq(risk_token)]

        if map_token and map_token != "all" and "mapping_status" in df.columns:
            vals = df["mapping_status"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.eq(map_token)]

        if "freq_high_mhz" in df.columns:
            high_mhz = pd.to_numeric(df["freq_high_mhz"], errors="coerce")
            df = df[high_mhz.ge(min_freq_ghz * 1000.0)]

        self._filtered_df = df.reset_index(drop=True)
        self.model.set_dataframe(self._filtered_df)
        self.status_label.setText(f"Showing {len(self._filtered_df)} of {len(self._raw_df)} microwave links")
        self._select_first_row()

    def _clear_details(self) -> None:
        self.details_summary.setText("No row selected.")
        self.details_text.setPlainText("")

    def _select_first_row(self) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        self.table.selectRow(0)
        self._update_details_for_row(0)

    def _on_table_sorted(self, sorted_df: pd.DataFrame) -> None:
        self._filtered_df = sorted_df.reset_index(drop=True)
        row = _selected_table_row(self.table)
        if 0 <= row < len(self._filtered_df):
            self._update_details_for_row(row)
            return
        self._clear_details()

    def _on_selection_changed(self, *_args) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        row = _selection_event_row(self.table, *_args)
        if row < 0:
            self._clear_details()
            return
        if row < 0 or row >= len(self._filtered_df):
            self._clear_details()
            return
        self._update_details_for_row(row)

    def _update_details_for_row(self, row: int) -> None:
        details = self._filtered_df.iloc[row].to_dict()
        link_id = str(details.get("link_fact_id", "")).strip()
        path = str(details.get("path_label", "")).strip()
        self.details_summary.setText(
            f"LINK: {link_id or '-'} | {path or '-'} | row {row + 1} of {len(self._filtered_df)}"
        )
        preferred = [
            "site_a_id",
            "site_a_name",
            "site_a_state",
            "site_b_id",
            "site_b_name",
            "site_b_state",
            "path_km",
            "freq_low_mhz",
            "freq_high_mhz",
            "mw_band_nominal_ghz",
            "mw_band_class",
            "mw_band_profile",
            "mw_classification_confidence",
            "channel_count",
            "bandwidth_set_mhz",
            "polarisation_set",
            "renewal_risk",
            "licence_count",
            "mapping_status",
            "inferred_client_name",
        ]
        lines: List[str] = []
        for key in preferred:
            if key in details:
                lines.append(_detail_line(details, key))
        self.details_text.setPlainText("\n".join(lines))

        if self._link_lic_df.empty or not link_id:
            self.licences_model.set_dataframe(pd.DataFrame())
            return
        if "link_fact_id" not in self._link_lic_df.columns:
            self.licences_model.set_dataframe(pd.DataFrame())
            return
        sub = self._link_lic_df[
            self._link_lic_df["link_fact_id"].fillna("").astype(str).str.strip().eq(link_id)
        ].copy()
        if not sub.empty and "licence_no" in sub.columns:
            sub = sub.sort_values(by=["licence_no"]).reset_index(drop=True)
        self.licences_model.set_dataframe(sub)

    def export_filtered_csv(self) -> None:
        if self._filtered_df.empty:
            QtWidgets.QMessageBox.information(self, "No Data", "There is no filtered microwave-link data to export.")
            return
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Microwave Links CSV",
            "microwave_links_filtered.csv",
            "CSV files (*.csv);;All files (*.*)",
        )
        if not filename:
            return
        self._filtered_df.to_csv(filename, index=False)
        self.status_label.setText(f"Exported {len(self._filtered_df)} rows to {filename}")


class ReconciliationTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button = QtWidgets.QPushButton("Export Filtered CSV")
        self.export_button.clicked.connect(self.export_filtered_csv)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)

        self.entity_filter = QtWidgets.QComboBox()
        self.entity_filter.addItems(["All"])
        self.severity_filter = QtWidgets.QComboBox()
        self.severity_filter.addItems(["All", "high", "medium", "low"])
        self.issue_filter = QtWidgets.QLineEdit()
        self.actionable_only_checkbox = QtWidgets.QCheckBox("Actionable only (medium/high)")
        self.actionable_only_checkbox.setChecked(True)
        self.entity_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.severity_filter.currentIndexChanged.connect(lambda _i: self.apply_filters())
        self.issue_filter.textChanged.connect(self.apply_filters)
        self.actionable_only_checkbox.toggled.connect(lambda _v: self.apply_filters())

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.summary_label = QtWidgets.QLabel("No issue summary available.")
        self.model = DataFrameTableModel()
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.model)
        _enable_click_column_sort(self.table, self.model, on_sorted=self._on_table_sorted)
        _enable_table_column_customization(self.table, settings_key="reconciliation/main")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)

        self.details_title = QtWidgets.QLabel("Reconciliation Details (selected row)")
        self.details_summary = QtWidgets.QLabel("No row selected.")
        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(self.export_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        top.addStretch(1)

        filters = QtWidgets.QFormLayout()
        filters.addRow("Entity type", self.entity_filter)
        filters.addRow("Severity", self.severity_filter)
        filters.addRow("Issue contains", self.issue_filter)
        filters.addRow("", self.actionable_only_checkbox)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(filters)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.status_label)
        left_layout.addWidget(self.summary_label)
        left_layout.addWidget(self.table, 1)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.details_title)
        right_layout.addWidget(self.details_summary)
        right_layout.addWidget(self.details_text, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, 1)

    def _severity_rank(self, severity: str) -> int:
        key = str(severity or "").strip().lower()
        if key == "high":
            return 3
        if key == "medium":
            return 2
        if key == "low":
            return 1
        return 0

    def _refresh_dynamic_filters(self) -> None:
        current_entity = self.entity_filter.currentText().strip()
        current_severity = self.severity_filter.currentText().strip()

        entity_values: List[str] = []
        if not self._raw_df.empty and "entity_type" in self._raw_df.columns:
            entity_values = sorted(
                set([x for x in self._raw_df["entity_type"].fillna("").astype(str).str.strip().tolist() if x])
            )

        severity_values: List[str] = []
        if not self._raw_df.empty and "severity" in self._raw_df.columns:
            severity_values = sorted(
                set([x for x in self._raw_df["severity"].fillna("").astype(str).str.strip().tolist() if x]),
                key=lambda s: (-self._severity_rank(s), str(s).lower()),
            )

        self.entity_filter.blockSignals(True)
        self.entity_filter.clear()
        self.entity_filter.addItem("All")
        for v in entity_values:
            self.entity_filter.addItem(v)
        if current_entity and current_entity in entity_values:
            self.entity_filter.setCurrentText(current_entity)
        else:
            self.entity_filter.setCurrentText("All")
        self.entity_filter.blockSignals(False)

        self.severity_filter.blockSignals(True)
        self.severity_filter.clear()
        self.severity_filter.addItem("All")
        for v in severity_values:
            self.severity_filter.addItem(v)
        if current_severity and current_severity in severity_values:
            self.severity_filter.setCurrentText(current_severity)
        else:
            self.severity_filter.setCurrentText("All")
        self.severity_filter.blockSignals(False)

    def _update_summary(self) -> None:
        if self._filtered_df.empty:
            if self._raw_df.empty:
                self.summary_label.setText("No reconciliation issues found.")
            else:
                self.summary_label.setText("No rows match current filters.")
            return

        high_count = 0
        medium_count = 0
        low_count = 0
        if "severity" in self._filtered_df.columns:
            sev = self._filtered_df["severity"].fillna("").astype(str).str.lower().str.strip()
            high_count = int(sev.eq("high").sum())
            medium_count = int(sev.eq("medium").sum())
            low_count = int(sev.eq("low").sum())

        top_issues: List[str] = []
        if "issue_code" in self._filtered_df.columns:
            counts = (
                self._filtered_df["issue_code"]
                .fillna("")
                .astype(str)
                .str.strip()
                .value_counts()
                .head(3)
            )
            for issue, count in counts.items():
                if issue:
                    top_issues.append(f"{issue} ({int(count)})")

        issue_text = ", ".join(top_issues) if top_issues else "-"
        self.summary_label.setText(
            f"Filtered issues: {len(self._filtered_df)} | High: {high_count} | Medium: {medium_count} | "
            f"Low: {low_count} | Top issues: {issue_text}"
        )

    def _clear_details(self) -> None:
        self.details_summary.setText("No row selected.")
        self.details_text.setPlainText("")

    def _select_first_row(self) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        self.table.selectRow(0)
        self._update_details_for_row(0)

    def _on_table_sorted(self, sorted_df: pd.DataFrame) -> None:
        self._filtered_df = sorted_df.reset_index(drop=True)
        row = _selected_table_row(self.table)
        if 0 <= row < len(self._filtered_df):
            self._update_details_for_row(row)
            return
        self._clear_details()

    def _on_selection_changed(self, *_args) -> None:
        if self._filtered_df.empty:
            self._clear_details()
            return
        row = _selection_event_row(self.table, *_args)
        if row < 0:
            self._clear_details()
            return
        if row < 0 or row >= len(self._filtered_df):
            self._clear_details()
            return
        self._update_details_for_row(row)

    def _recommended_action(self, issue_code: str, entity_type: str) -> str:
        code = str(issue_code or "").strip().lower()
        ent = str(entity_type or "").strip().lower()
        mapping = {
            "link_ambiguous": "Add or refine internal link references for this path/licence pair.",
            "link_unmapped": "Create missing internal link reference mapping for this inferred link.",
            "acma_site_unmapped": "Create or correct internal site reference mapping for this ACMA site.",
            "site_unmapped": "Create or correct internal site reference mapping for this ACMA site.",
        }
        if code in mapping:
            return mapping[code]
        if ent in {"inferred_link", "link_ref"}:
            return "Review link evidence and mapping confidence, then update link reference mappings."
        if ent in {"acma_site", "site_ref"}:
            return "Review site identity details and update site reference mappings."
        return "Review detail/evidence fields and add mapping metadata where missing."

    def _update_details_for_row(self, row: int) -> None:
        details = self._filtered_df.iloc[row].to_dict()
        entity_type = str(details.get("entity_type", "")).strip()
        entity_key = str(details.get("entity_key", "")).strip()
        issue_code = str(details.get("issue_code", "")).strip()
        severity = str(details.get("severity", "")).strip()
        self.details_summary.setText(
            f"{entity_type or '-'} | {entity_key or '-'} | {issue_code or '-'} | {severity or '-'} | "
            f"row {row + 1} of {len(self._filtered_df)}"
        )
        lines: List[str] = []
        for key in ["entity_type", "entity_key", "issue_code", "severity", "detail", "created_at_utc"]:
            if key in details:
                lines.append(_detail_line(details, key))
        lines.append("")
        lines.append("Suggested action")
        lines.append(self._recommended_action(issue_code, entity_type))
        self.details_text.setPlainText("\n".join(lines))

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        try:
            self._raw_df = load_table_from_sqlite(sqlite_path, OPS_UNRESOLVED_TABLE, self.limit_input.value())
            self._refresh_dynamic_filters()
            self.apply_filters()
            self.status_label.setText(f"Loaded {len(self._raw_df)} rows from {OPS_UNRESOLVED_TABLE}")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self.model.set_dataframe(self._raw_df)
            self.summary_label.setText("No issue summary available.")
            self._clear_details()
            self.status_label.setText("Failed to load data.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Reconciliation Load Failed", str(exc))

    def apply_filters(self) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self.model.set_dataframe(self._raw_df)
            self.summary_label.setText("No reconciliation issues found.")
            self._clear_details()
            return
        df = self._raw_df
        entity_token = self.entity_filter.currentText().strip().lower()
        severity_token = self.severity_filter.currentText().strip().lower()
        issue_token = self.issue_filter.text().strip().lower()

        if entity_token and entity_token != "all" and "entity_type" in df.columns:
            vals = df["entity_type"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.eq(entity_token)]
        if severity_token and severity_token != "all" and "severity" in df.columns:
            vals = df["severity"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.eq(severity_token)]
        if issue_token and "issue_code" in df.columns:
            vals = df["issue_code"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(issue_token, regex=False)]
        if self.actionable_only_checkbox.isChecked() and "severity" in df.columns:
            vals = df["severity"].fillna("").astype(str).str.lower().str.strip()
            df = df[vals.isin({"high", "medium"})]

        if not df.empty and "severity" in df.columns:
            helper = df.copy()
            helper["_sev_rank"] = helper["severity"].fillna("").astype(str).map(self._severity_rank)
            if "created_at_utc" in helper.columns:
                helper = helper.sort_values(
                    by=["_sev_rank", "created_at_utc"],
                    ascending=[False, False],
                    kind="mergesort",
                )
            else:
                helper = helper.sort_values(by=["_sev_rank"], ascending=[False], kind="mergesort")
            df = helper.drop(columns=["_sev_rank"])

        self._filtered_df = df.reset_index(drop=True)
        self.model.set_dataframe(self._filtered_df)
        self._update_summary()
        self.status_label.setText(f"Showing {len(self._filtered_df)} of {len(self._raw_df)} rows")
        self._select_first_row()

    def export_filtered_csv(self) -> None:
        if self._filtered_df.empty:
            QtWidgets.QMessageBox.information(self, "No Data", "There is no filtered unresolved data to export.")
            return
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Reconciliation CSV",
            "reconciliation_unresolved_filtered.csv",
            "CSV files (*.csv);;All files (*.*)",
        )
        if not filename:
            return
        self._filtered_df.to_csv(filename, index=False)
        self.status_label.setText(f"Exported {len(self._filtered_df)} rows to {filename}")
