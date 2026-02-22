#!/usr/bin/env python3
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import pandas as pd

from qt_compat import QT_SIGNAL, QtCore, QtGui, QtWebEngineWidgets, QtWidgets

from acma_backend import _validate_identifier, load_table_from_sqlite
from acma_constants import (
    AUS_STATE_TLAS,
    DEFAULT_IMPORT_STATE,
    MAP_HTML,
    OPS_LINK_FACT_TABLE,
    OPS_LINK_INFERRED_TABLE,
    OPS_LINK_LICENCE_TABLE,
    OPS_RADIO_CLASS_TABLE,
    OPS_SITE_INTEL_TABLE,
)
from australia_outline_data import AUS_OUTLINE_LODS


def _safe_float(value: object) -> Optional[float]:
    try:
        out = float(value)  # type: ignore[arg-type]
    except Exception:
        return None
    if pd.isna(out):
        return None
    return out


def _confidence_bucket_from_score(score: object) -> str:
    s = _safe_float(score)
    if s is None:
        return "medium"
    if s >= 70.0:
        return "high"
    if s <= 40.0:
        return "low"
    return "medium"


def _bearing_from_points(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1r = math.radians(lat1)
    lat2r = math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    y = math.sin(dlon) * math.cos(lat2r)
    x = math.cos(lat1r) * math.sin(lat2r) - math.sin(lat1r) * math.cos(lat2r) * math.cos(dlon)
    bearing = math.degrees(math.atan2(y, x))
    return float((bearing + 360.0) % 360.0)

class MapTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()
        self._links_df = pd.DataFrame()
        self._filtered_links_df = pd.DataFrame()
        self._site_client_no_by_site: Dict[str, str] = {}
        self._site_client_name_by_site: Dict[str, str] = {}
        self._site_intel_by_site: Dict[str, Dict[str, object]] = {}
        self._site_usage_family_by_site: Dict[str, str] = {}
        self._site_usage_class_by_site: Dict[str, str] = {}
        self._antenna_azimuth_by_site: Dict[str, List[Dict[str, object]]] = {}
        self._selected_site_id = ""
        self._map_ready = False
        self._status_timer = QtCore.QTimer(self)
        self._status_timer.setInterval(250)
        self._status_timer.timeout.connect(self._poll_map_status)

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)
        self.limit_input.valueChanged.connect(lambda _v: self.apply_filters(fit_all=True))

        self.site_id_filter = QtWidgets.QLineEdit()
        self.name_filter = QtWidgets.QLineEdit()
        self.postcode_filter = QtWidgets.QLineEdit()
        self.state_filter = QtWidgets.QComboBox()
        self.state_filter.addItems(["All"] + AUS_STATE_TLAS)
        self.state_filter.setCurrentText(DEFAULT_IMPORT_STATE)
        self.client_filter = QtWidgets.QLineEdit()
        self.site_usage_filter = QtWidgets.QComboBox()
        self.site_usage_filter.addItems(["All"])
        self.site_congestion_filter = QtWidgets.QComboBox()
        self.site_congestion_filter.addItems(["All", "low", "medium", "high", "unknown"])
        self.show_names_mode = QtWidgets.QComboBox()
        self.show_names_mode.addItem("Off", "off")
        self.show_names_mode.addItem("Selected/Hover", "selected")
        self.show_names_mode.addItem("All", "all")
        self.use_tiles_checkbox = QtWidgets.QCheckBox("Use web tiles")
        self.use_tiles_checkbox.setChecked(True)
        self.show_sites_checkbox = QtWidgets.QCheckBox("Show sites")
        self.show_sites_checkbox.setChecked(True)
        self.show_links_checkbox = QtWidgets.QCheckBox("Show links")
        self.show_links_checkbox.setChecked(True)
        self.pan_checkbox = QtWidgets.QCheckBox("Enable pan")
        self.pan_checkbox.setChecked(True)
        self.link_licence_filter = QtWidgets.QLineEdit()
        self.link_confidence_filter = QtWidgets.QComboBox()
        self.link_confidence_filter.addItems(["All", "high", "medium", "low"])
        self.link_band_filter = QtWidgets.QComboBox()
        self.link_band_filter.addItems(["All"])
        self.link_risk_filter = QtWidgets.QComboBox()
        self.link_risk_filter.addItems(["All", "low", "watch", "medium", "high", "expired", "unknown"])
        self.link_mapping_filter = QtWidgets.QComboBox()
        self.link_mapping_filter.addItems(["All", "mapped", "partial", "inferred_only", "ambiguous", "unmapped", "unknown"])
        self.site_color_mode = QtWidgets.QComboBox()
        self.site_color_mode.addItems(["Fixed", "Client", "Usage family", "Congestion risk", "Link degree"])
        self.link_color_mode = QtWidgets.QComboBox()
        self.link_color_mode.addItems(["Confidence", "Renewal risk", "Band class", "Mapping status", "Client"])

        self.zoom_in_button = QtWidgets.QPushButton("Zoom +")
        self.zoom_out_button = QtWidgets.QPushButton("Zoom -")
        self.fit_all_button = QtWidgets.QPushButton("Fit all")

        self.zoom_in_button.clicked.connect(lambda: self._run_js("window.acmaZoomIn && window.acmaZoomIn();"))
        self.zoom_out_button.clicked.connect(lambda: self._run_js("window.acmaZoomOut && window.acmaZoomOut();"))
        self.fit_all_button.clicked.connect(lambda: self._run_js("window.acmaFitAll && window.acmaFitAll();"))
        self.use_tiles_checkbox.toggled.connect(self._on_tiles_toggled)
        self.pan_checkbox.toggled.connect(self._on_pan_toggled)
        self.show_sites_checkbox.toggled.connect(self._on_show_sites_toggled)
        self.show_links_checkbox.toggled.connect(self._on_show_links_toggled)
        self.show_names_mode.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.link_confidence_filter.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=True))
        self.link_licence_filter.textChanged.connect(lambda _t: self.apply_filters(fit_all=True))
        self.client_filter.textChanged.connect(lambda _t: self.apply_filters(fit_all=True))

        for widget in [self.site_id_filter, self.name_filter, self.postcode_filter]:
            widget.textChanged.connect(lambda _t: self.apply_filters(fit_all=True))
        self.state_filter.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=True))

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.zoom_value_label = QtWidgets.QLabel("-")
        self.center_value_label = QtWidgets.QLabel("-")
        self.cursor_value_label = QtWidgets.QLabel("-")

        if QtWebEngineWidgets is not None:
            self.web_view = QtWebEngineWidgets.QWebEngineView()
            try:
                qes = QtWebEngineWidgets.QWebEngineSettings
                ws = self.web_view.settings()
                ws.setAttribute(qes.WebAttribute.JavascriptEnabled, True)
                ws.setAttribute(qes.WebAttribute.LocalContentCanAccessRemoteUrls, True)
                ws.setAttribute(qes.WebAttribute.LocalContentCanAccessFileUrls, True)
            except Exception:
                pass
            self.web_view.loadFinished.connect(self._on_map_loaded)
            self.web_view.setHtml(MAP_HTML)
            map_widget: QtWidgets.QWidget = self.web_view
        else:
            self.web_view = None
            fallback = QtWidgets.QLabel(
                "Map view requires Qt WebEngine.\nInstall PySide6-Addons or PyQt6-WebEngine."
            )
            fallback.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            map_widget = fallback

        panel = QtWidgets.QWidget()
        panel_layout = QtWidgets.QVBoxLayout(panel)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        panel_layout.addLayout(top)

        filters = QtWidgets.QFormLayout()
        filters.addRow("SITE_ID contains", self.site_id_filter)
        filters.addRow("NAME contains", self.name_filter)
        filters.addRow("POSTCODE contains", self.postcode_filter)
        filters.addRow("STATE", self.state_filter)
        filters.addRow("Client contains", self.client_filter)
        filters.addRow("Link LICENCE_NO contains", self.link_licence_filter)
        filters.addRow("Link confidence", self.link_confidence_filter)
        filters.addRow("Show site names", self.show_names_mode)
        filters.addRow("", self.show_sites_checkbox)
        filters.addRow("", self.show_links_checkbox)
        filters.addRow("", self.use_tiles_checkbox)
        filters.addRow("", self.pan_checkbox)
        panel_layout.addLayout(filters)

        controls = QtWidgets.QHBoxLayout()
        controls.addWidget(self.zoom_in_button)
        controls.addWidget(self.zoom_out_button)
        controls.addWidget(self.fit_all_button)
        panel_layout.addLayout(controls)
        panel_layout.addWidget(self.status_label)
        panel_layout.addStretch(1)

        content_layout = QtWidgets.QHBoxLayout()
        content_layout.addWidget(map_widget, 4)
        content_layout.addWidget(panel, 1)

        footer = QtWidgets.QFrame()
        footer_layout = QtWidgets.QHBoxLayout(footer)
        footer_layout.setContentsMargins(8, 4, 8, 4)
        footer_layout.addWidget(QtWidgets.QLabel("Zoom:"))
        footer_layout.addWidget(self.zoom_value_label)
        footer_layout.addSpacing(12)
        footer_layout.addWidget(QtWidgets.QLabel("Center:"))
        footer_layout.addWidget(self.center_value_label)
        footer_layout.addSpacing(12)
        footer_layout.addWidget(QtWidgets.QLabel("Cursor:"))
        footer_layout.addWidget(self.cursor_value_label)
        footer_layout.addStretch(1)

        root_layout = QtWidgets.QVBoxLayout(self)
        root_layout.addLayout(content_layout, 1)
        root_layout.addWidget(footer, 0)

    def _on_map_loaded(self, ok: bool) -> None:
        # Continue polling even if loadFinished reports false; subresource failures
        # can still leave the HTML page and JS bridge usable.
        self._map_ready = True
        self._status_timer.start()
        self._poll_map_status()
        self.apply_filters(fit_all=True)
        if not ok:
            self.status_label.setText("Map loaded with warnings; retrying status/data sync.")

    def _run_js(self, js_code: str) -> None:
        if self.web_view is None or not self._map_ready:
            return
        self.web_view.page().runJavaScript(js_code)

    def _fmt_coord(self, lat: object, lon: object) -> str:
        try:
            lat_f = float(lat)  # type: ignore[arg-type]
            lon_f = float(lon)  # type: ignore[arg-type]
            return f"{lat_f:.5f}, {lon_f:.5f}"
        except Exception:
            return "-"

    def _poll_map_status(self) -> None:
        if self.web_view is None or not self._map_ready:
            return

        def _on_status(result: object) -> None:
            if not isinstance(result, dict):
                return
            if result.get("available") is False:
                self.zoom_value_label.setText("-")
                self.center_value_label.setText("-")
                self.cursor_value_label.setText("-")
                return
            zoom = result.get("zoom")
            self.zoom_value_label.setText("-" if zoom is None else str(zoom))
            self.center_value_label.setText(self._fmt_coord(result.get("centerLat"), result.get("centerLon")))
            self.cursor_value_label.setText(self._fmt_coord(result.get("mouseLat"), result.get("mouseLon")))

        self.web_view.page().runJavaScript("window.acmaGetStatus && window.acmaGetStatus();", _on_status)

    def _label_mode(self) -> str:
        data = self.show_names_mode.currentData()
        return str(data or "off")

    def _on_tiles_toggled(self, enabled: bool) -> None:
        self._run_js(f"window.acmaSetTiles && window.acmaSetTiles({str(bool(enabled)).lower()});")

    def _on_pan_toggled(self, enabled: bool) -> None:
        self._run_js(f"window.acmaSetPan && window.acmaSetPan({str(bool(enabled)).lower()});")

    def _on_show_sites_toggled(self, enabled: bool) -> None:
        self._run_js(f"window.acmaSetShowSites && window.acmaSetShowSites({str(bool(enabled)).lower()});")

    def _on_show_links_toggled(self, enabled: bool) -> None:
        self._run_js(f"window.acmaSetShowLinks && window.acmaSetShowLinks({str(bool(enabled)).lower()});")

    def set_state_filter(self, state: str, *, fit_all: bool = True) -> None:
        state_norm = state.strip().upper()
        target = state_norm if state_norm in AUS_STATE_TLAS else "All"
        if self.state_filter.currentText().strip().upper() == target:
            self.apply_filters(fit_all=fit_all)
            return
        self.state_filter.setCurrentText(target)

    def _guess_lat_lon_cols(self, df: pd.DataFrame) -> Tuple[Optional[str], Optional[str]]:
        lat_col = None
        lon_col = None
        for c in df.columns:
            cu = str(c).upper()
            if lat_col is None and "LAT" in cu:
                lat_col = c
            if lon_col is None and ("LON" in cu or "LONG" in cu):
                lon_col = c
        return lat_col, lon_col

    def _build_site_coord_lookup(self) -> Dict[str, Dict[str, object]]:
        if self._filtered_df.empty or "SITE_ID" not in self._filtered_df.columns:
            return {}
        lat_col, lon_col = self._guess_lat_lon_cols(self._filtered_df)
        if not lat_col or not lon_col:
            return {}
        lat_vals = pd.to_numeric(self._filtered_df[lat_col], errors="coerce")
        lon_vals = pd.to_numeric(self._filtered_df[lon_col], errors="coerce")
        valid = lat_vals.notna() & lon_vals.notna()
        lookup: Dict[str, Dict[str, object]] = {}
        for idx, row in self._filtered_df.loc[valid].iterrows():
            site_id = str(row.get("SITE_ID", "")).strip()
            if not site_id:
                continue
            lookup[site_id] = {
                "lat": float(lat_vals.loc[idx]),
                "lon": float(lon_vals.loc[idx]),
            }
        return lookup

    def _pick_exact_column(self, columns: List[str], candidates: List[str]) -> str:
        lookup = {str(c).strip().upper(): str(c) for c in columns}
        for candidate in candidates:
            key = str(candidate).strip().upper()
            if key in lookup:
                return lookup[key]
        return ""

    def _pick_contains_column(self, columns: List[str], required_tokens: List[str]) -> str:
        for col in columns:
            col_norm = str(col).strip().upper()
            if all(token in col_norm for token in required_tokens):
                return str(col)
        return ""

    def _split_client_tokens(self, raw: object) -> List[str]:
        text = str(raw or "").strip()
        if not text:
            return []
        # ACMA/internal refs can contain comma/semicolon/pipe separated client keys.
        return [token.strip() for token in text.replace("|", ",").replace(";", ",").split(",") if token.strip()]

    def _rebuild_site_client_maps(
        self,
        site_clients_df: pd.DataFrame,
        clients_df: pd.DataFrame,
    ) -> None:
        self._site_client_no_by_site = {}
        self._site_client_name_by_site = {}
        if site_clients_df.empty:
            return

        site_client_cols = [str(c) for c in site_clients_df.columns]
        site_col = self._pick_exact_column(site_client_cols, ["SITE_ID", "SITEID"])
        if not site_col:
            site_col = self._pick_contains_column(site_client_cols, ["SITE"])
        client_col = self._pick_exact_column(site_client_cols, ["CLIENT_NO", "CLIENT_NUMBER", "CLIENTNO"])
        if not client_col:
            client_col = self._pick_contains_column(site_client_cols, ["CLIENT", "NO"])
        if not site_col or not client_col:
            return

        client_name_by_no: Dict[str, str] = {}
        if not clients_df.empty:
            client_cols = [str(c) for c in clients_df.columns]
            client_no_col = self._pick_exact_column(client_cols, ["CLIENT_NO", "CLIENT_NUMBER", "CLIENTNO"])
            if not client_no_col:
                client_no_col = self._pick_contains_column(client_cols, ["CLIENT", "NO"])
            name_col = self._pick_exact_column(
                client_cols,
                ["CLIENT_NAME", "NAME", "LEGAL_NAME", "TRADING_NAME", "CLIENT"],
            )
            if not name_col:
                name_col = self._pick_contains_column(client_cols, ["NAME"])
            if client_no_col:
                for _, row in clients_df.iterrows():
                    client_no = str(row.get(client_no_col, "")).strip()
                    if not client_no:
                        continue
                    raw_name = str(row.get(name_col, "")).strip() if name_col else ""
                    client_name_by_no[client_no] = raw_name or client_no

        no_values_by_site: Dict[str, set[str]] = {}
        for _, row in site_clients_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            if not site_id:
                continue
            tokens = self._split_client_tokens(row.get(client_col, ""))
            if not tokens:
                continue
            bucket = no_values_by_site.setdefault(site_id, set())
            for token in tokens:
                bucket.add(token)

        for site_id, client_nos in no_values_by_site.items():
            ordered_nos = sorted(client_nos)
            self._site_client_no_by_site[site_id] = ",".join(ordered_nos)
            names = [client_name_by_no.get(no, no) for no in ordered_nos]
            self._site_client_name_by_site[site_id] = ",".join(sorted(set(names)))

    def _rebuild_site_intel_maps(self, site_intel_df: pd.DataFrame) -> None:
        self._site_intel_by_site = {}
        if site_intel_df.empty:
            return
        cols = [str(c) for c in site_intel_df.columns]
        site_col = self._pick_exact_column(cols, ["site_id", "SITE_ID"]) or self._pick_contains_column(cols, ["SITE"])
        if not site_col:
            return
        for _, row in site_intel_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            if not site_id:
                continue
            self._site_intel_by_site[site_id] = {str(k): row.get(k) for k in site_intel_df.columns}

    def _rebuild_site_usage_maps(self, radio_df: pd.DataFrame) -> None:
        self._site_usage_family_by_site = {}
        self._site_usage_class_by_site = {}
        if radio_df.empty:
            return
        cols = [str(c) for c in radio_df.columns]
        site_col = self._pick_exact_column(cols, ["site_id", "SITE_ID"]) or self._pick_contains_column(cols, ["SITE"])
        fam_col = self._pick_exact_column(cols, ["radio_usage_family"]) or self._pick_contains_column(cols, ["USAGE", "FAMILY"])
        class_col = self._pick_exact_column(cols, ["radio_usage_class"]) or self._pick_contains_column(cols, ["USAGE", "CLASS"])
        if not site_col or not fam_col:
            return

        fam_count_by_site: Dict[str, Dict[str, int]] = {}
        class_count_by_site: Dict[str, Dict[str, int]] = {}
        for _, row in radio_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            if not site_id:
                continue
            family = str(row.get(fam_col, "")).strip().lower() or "unknown"
            fam_count_by_site.setdefault(site_id, {})
            fam_count_by_site[site_id][family] = fam_count_by_site[site_id].get(family, 0) + 1
            if class_col:
                klass = str(row.get(class_col, "")).strip().lower() or "unknown"
                class_count_by_site.setdefault(site_id, {})
                class_count_by_site[site_id][klass] = class_count_by_site[site_id].get(klass, 0) + 1

        for site_id, counts in fam_count_by_site.items():
            best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            self._site_usage_family_by_site[site_id] = best
        for site_id, counts in class_count_by_site.items():
            best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            self._site_usage_class_by_site[site_id] = best

    def _rebuild_antenna_azimuth_map(self, device_df: pd.DataFrame) -> None:
        self._antenna_azimuth_by_site = {}
        if device_df.empty:
            return
        cols = [str(c) for c in device_df.columns]
        site_col = self._pick_exact_column(cols, ["SITE_ID", "site_id"]) or self._pick_contains_column(cols, ["SITE"])
        az_col = self._pick_exact_column(cols, ["AZIMUTH", "azimuth"]) or self._pick_contains_column(cols, ["AZIMUTH"])
        pol_col = self._pick_exact_column(cols, ["POLARISATION", "POLARIZATION", "POL"]) or self._pick_contains_column(cols, ["POL"])
        if not site_col or not az_col:
            return

        by_site: Dict[str, Dict[float, Dict[str, object]]] = {}
        for _, row in device_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            azimuth = _safe_float(row.get(az_col))
            if not site_id or azimuth is None:
                continue
            key = round(float(azimuth) % 360.0, 1)
            entry = by_site.setdefault(site_id, {}).setdefault(key, {"bearing_deg": key, "count": 0, "pols": set()})
            entry["count"] = int(entry.get("count", 0)) + 1
            pol = str(row.get(pol_col, "")).strip().upper() if pol_col else ""
            if pol and isinstance(entry.get("pols"), set):
                entry["pols"].add(pol)  # type: ignore[index]

        for site_id, buckets in by_site.items():
            rows: List[Dict[str, object]] = []
            for _, meta in buckets.items():
                pols = meta.get("pols")
                pol_text = ",".join(sorted(list(pols))) if isinstance(pols, set) else ""
                rows.append(
                    {
                        "bearing_deg": float(meta.get("bearing_deg", 0.0)),
                        "count": int(meta.get("count", 0)),
                        "pol": pol_text,
                    }
                )
            rows.sort(key=lambda r: (-int(r.get("count", 0)), float(r.get("bearing_deg", 0.0))))
            self._antenna_azimuth_by_site[site_id] = rows

    def _merge_link_fact_with_licences(self, link_fact_df: pd.DataFrame, link_lic_df: pd.DataFrame) -> pd.DataFrame:
        if link_fact_df.empty:
            return link_fact_df
        out = link_fact_df.copy()
        if "confidence" not in out.columns:
            if "mapping_confidence_score" in out.columns:
                out["confidence"] = out["mapping_confidence_score"].map(_confidence_bucket_from_score)
            else:
                out["confidence"] = "medium"
        if "licence_no" not in out.columns:
            out["licence_no"] = ""

        if link_lic_df.empty or "link_fact_id" not in out.columns:
            return out
        if "link_fact_id" not in link_lic_df.columns or "licence_no" not in link_lic_df.columns:
            return out

        grouped = (
            link_lic_df[["link_fact_id", "licence_no"]]
            .copy()
            .fillna("")
            .groupby("link_fact_id")["licence_no"]
            .apply(lambda s: ",".join(sorted(set([str(x).strip() for x in s.tolist() if str(x).strip()]))))
            .reset_index()
            .rename(columns={"licence_no": "licence_no_joined"})
        )
        out = out.merge(grouped, how="left", on="link_fact_id")
        joined = out["licence_no_joined"].fillna("").astype(str)
        base = out["licence_no"].fillna("").astype(str)
        out["licence_no"] = joined.where(joined.str.strip().ne(""), base)
        out.drop(columns=["licence_no_joined"], inplace=True)
        return out

    # Backward-compatible alias for prior typo usage.
    def merge_link_fact_with_licaences(self, link_fact_df: pd.DataFrame, link_lic_df: pd.DataFrame) -> pd.DataFrame:
        return self._merge_link_fact_with_licences(link_fact_df, link_lic_df)

    def _merge_link_fact_with_licences(self, link_fact_df: pd.DataFrame, link_lic_df: pd.DataFrame) -> pd.DataFrame:
        if link_fact_df.empty:
            return link_fact_df
        out = link_fact_df.copy()
        if "confidence" not in out.columns:
            if "mapping_confidence_score" in out.columns:
                out["confidence"] = out["mapping_confidence_score"].map(_confidence_bucket_from_score)
            else:
                out["confidence"] = "medium"
        if "licence_no" not in out.columns:
            out["licence_no"] = ""

        if link_lic_df.empty or "link_fact_id" not in out.columns:
            return out
        if "link_fact_id" not in link_lic_df.columns or "licence_no" not in link_lic_df.columns:
            return out

        grouped = (
            link_lic_df[["link_fact_id", "licence_no"]]
            .copy()
            .fillna("")
            .groupby("link_fact_id")["licence_no"]
            .apply(lambda s: ",".join(sorted(set([str(x).strip() for x in s.tolist() if str(x).strip()]))))
            .reset_index()
            .rename(columns={"licence_no": "licence_no_joined"})
        )
        out = out.merge(grouped, how="left", on="link_fact_id")
        joined = out["licence_no_joined"].fillna("").astype(str)
        base = out["licence_no"].fillna("").astype(str)
        out["licence_no"] = joined.where(joined.str.strip().ne(""), base)
        out.drop(columns=["licence_no_joined"], inplace=True)
        return out

    def _rebuild_site_intel_maps(self, site_intel_df: pd.DataFrame) -> None:
        self._site_intel_by_site = {}
        if site_intel_df.empty:
            return
        cols = [str(c) for c in site_intel_df.columns]
        site_col = self._pick_exact_column(cols, ["site_id", "SITE_ID"]) or self._pick_contains_column(cols, ["SITE"])
        if not site_col:
            return
        for _, row in site_intel_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            if not site_id:
                continue
            self._site_intel_by_site[site_id] = {str(k): row.get(k) for k in site_intel_df.columns}

    def _rebuild_site_usage_maps(self, radio_df: pd.DataFrame) -> None:
        self._site_usage_family_by_site = {}
        self._site_usage_class_by_site = {}
        if radio_df.empty:
            return
        cols = [str(c) for c in radio_df.columns]
        site_col = self._pick_exact_column(cols, ["site_id", "SITE_ID"]) or self._pick_contains_column(cols, ["SITE"])
        fam_col = self._pick_exact_column(cols, ["radio_usage_family"]) or self._pick_contains_column(cols, ["USAGE", "FAMILY"])
        class_col = self._pick_exact_column(cols, ["radio_usage_class"]) or self._pick_contains_column(cols, ["USAGE", "CLASS"])
        if not site_col or not fam_col:
            return

        fam_count_by_site: Dict[str, Dict[str, int]] = {}
        class_count_by_site: Dict[str, Dict[str, int]] = {}
        for _, row in radio_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            if not site_id:
                continue
            family = str(row.get(fam_col, "")).strip().lower() or "unknown"
            fam_count_by_site.setdefault(site_id, {})
            fam_count_by_site[site_id][family] = fam_count_by_site[site_id].get(family, 0) + 1
            if class_col:
                klass = str(row.get(class_col, "")).strip().lower() or "unknown"
                class_count_by_site.setdefault(site_id, {})
                class_count_by_site[site_id][klass] = class_count_by_site[site_id].get(klass, 0) + 1

        for site_id, counts in fam_count_by_site.items():
            best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            self._site_usage_family_by_site[site_id] = best
        for site_id, counts in class_count_by_site.items():
            best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            self._site_usage_class_by_site[site_id] = best

    def _rebuild_antenna_azimuth_map(self, device_df: pd.DataFrame) -> None:
        self._antenna_azimuth_by_site = {}
        if device_df.empty:
            return
        cols = [str(c) for c in device_df.columns]
        site_col = self._pick_exact_column(cols, ["SITE_ID", "site_id"]) or self._pick_contains_column(cols, ["SITE"])
        az_col = self._pick_exact_column(cols, ["AZIMUTH", "azimuth"]) or self._pick_contains_column(cols, ["AZIMUTH"])
        pol_col = self._pick_exact_column(cols, ["POLARISATION", "POLARIZATION", "POL"]) or self._pick_contains_column(cols, ["POL"])
        if not site_col or not az_col:
            return

        by_site: Dict[str, Dict[float, Dict[str, object]]] = {}
        for _, row in device_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            azimuth = _safe_float(row.get(az_col))
            if not site_id or azimuth is None:
                continue
            key = round(float(azimuth) % 360.0, 1)
            entry = by_site.setdefault(site_id, {}).setdefault(key, {"bearing_deg": key, "count": 0, "pols": set()})
            entry["count"] = int(entry.get("count", 0)) + 1
            pol = str(row.get(pol_col, "")).strip().upper() if pol_col else ""
            if pol and isinstance(entry.get("pols"), set):
                entry["pols"].add(pol)  # type: ignore[index]

        for site_id, buckets in by_site.items():
            rows: List[Dict[str, object]] = []
            for _, meta in buckets.items():
                pols = meta.get("pols")
                pol_text = ",".join(sorted(list(pols))) if isinstance(pols, set) else ""
                rows.append(
                    {
                        "bearing_deg": float(meta.get("bearing_deg", 0.0)),
                        "count": int(meta.get("count", 0)),
                        "pol": pol_text,
                    }
                )
            rows.sort(key=lambda r: (-int(r.get("count", 0)), float(r.get("bearing_deg", 0.0))))
            self._antenna_azimuth_by_site[site_id] = rows

    def _merge_link_fact_with_licences(self, link_fact_df: pd.DataFrame, link_lic_df: pd.DataFrame) -> pd.DataFrame:
        if link_fact_df.empty:
            return link_fact_df
        out = link_fact_df.copy()
        if "confidence" not in out.columns:
            if "mapping_confidence_score" in out.columns:
                out["confidence"] = out["mapping_confidence_score"].map(_confidence_bucket_from_score)
            else:
                out["confidence"] = "medium"
        if "licence_no" not in out.columns:
            out["licence_no"] = ""

        if link_lic_df.empty or "link_fact_id" not in out.columns:
            return out
        if "link_fact_id" not in link_lic_df.columns or "licence_no" not in link_lic_df.columns:
            return out

        grouped = (
            link_lic_df[["link_fact_id", "licence_no"]]
            .copy()
            .fillna("")
            .groupby("link_fact_id")["licence_no"]
            .apply(lambda s: ",".join(sorted(set([str(x).strip() for x in s.tolist() if str(x).strip()]))))
            .reset_index()
            .rename(columns={"licence_no": "licence_no_joined"})
        )
        out = out.merge(grouped, how="left", on="link_fact_id")
        joined = out["licence_no_joined"].fillna("").astype(str)
        base = out["licence_no"].fillna("").astype(str)
        out["licence_no"] = joined.where(joined.str.strip().ne(""), base)
        out.drop(columns=["licence_no_joined"], inplace=True)
        return out

    def _push_map_data(self, fit_all: bool) -> None:
        if self.web_view is None or not self._map_ready:
            return
        if self._filtered_df.empty:
            rows: List[Dict[str, object]] = []
        else:
            lat_col, lon_col = self._guess_lat_lon_cols(self._filtered_df)
            if not lat_col or not lon_col:
                self.status_label.setText("Missing latitude/longitude columns in site data.")
                rows = []
            else:
                lat_vals = pd.to_numeric(self._filtered_df[lat_col], errors="coerce")
                lon_vals = pd.to_numeric(self._filtered_df[lon_col], errors="coerce")
                valid = lat_vals.notna() & lon_vals.notna()
                sub = self._filtered_df.loc[valid].copy()
                rows = []
                for idx, row in sub.iterrows():
                    site_id = str(row.get("SITE_ID", "")).strip()
                    rows.append(
                        {
                            "site_id": site_id,
                            "name": str(row.get("NAME", "")),
                            "state": str(row.get("STATE", "")),
                            "postcode": str(row.get("POSTCODE", "")),
                            "client_no": self._site_client_no_by_site.get(site_id, ""),
                            "client_name": self._site_client_name_by_site.get(site_id, ""),
                            "lat": float(lat_vals.loc[idx]),
                            "lon": float(lon_vals.loc[idx]),
                        }
                    )
        site_lookup = self._build_site_coord_lookup()
        links: List[Dict[str, object]] = []
        if not self._filtered_links_df.empty:
            for _, row in self._filtered_links_df.iterrows():
                site_a = str(row.get("site_a_id", "")).strip()
                site_b = str(row.get("site_b_id", "")).strip()
                if not site_a or not site_b:
                    continue
                a = site_lookup.get(site_a)
                b = site_lookup.get(site_b)
                if not a or not b:
                    continue
                links.append(
                    {
                        "licence_no": str(row.get("licence_no", "")),
                        "site_a_id": site_a,
                        "site_b_id": site_b,
                        "confidence": str(row.get("confidence", "")),
                        "mapping_status": str(row.get("mapping_status", "")),
                        "inferred_client_no": str(row.get("inferred_client_no", "")),
                        "inferred_client_name": str(row.get("inferred_client_name", "")),
                        "lat1": float(a["lat"]),  # type: ignore[arg-type]
                        "lon1": float(a["lon"]),  # type: ignore[arg-type]
                        "lat2": float(b["lat"]),  # type: ignore[arg-type]
                        "lon2": float(b["lon"]),  # type: ignore[arg-type]
                    }
                )
        payload = {
            "rows": rows,
            "links": links,
            "labelMode": self._label_mode(),
            "useTiles": self.use_tiles_checkbox.isChecked(),
            "showSites": self.show_sites_checkbox.isChecked(),
            "showLinks": self.show_links_checkbox.isChecked(),
            "panEnabled": self.pan_checkbox.isChecked(),
            "fitAll": bool(fit_all),
        }
        js_code = "window.acmaSetData && window.acmaSetData(" + json.dumps(payload) + ");"
        self._run_js(js_code)

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        prefix = _validate_identifier(settings["db_table_prefix"], "db_table_prefix")
        table_name = f"{prefix}_site"
        site_clients_table = f"{prefix}_site_clients"
        clients_table = f"{prefix}_clients"
        try:
            self._raw_df = load_table_from_sqlite(sqlite_path, table_name, self.limit_input.value())
            try:
                self._links_df = load_table_from_sqlite(sqlite_path, OPS_LINK_INFERRED_TABLE, 0)
            except Exception:
                self._links_df = pd.DataFrame()
            try:
                site_clients_df = load_table_from_sqlite(sqlite_path, site_clients_table, 0)
            except Exception:
                site_clients_df = pd.DataFrame()
            try:
                clients_df = load_table_from_sqlite(sqlite_path, clients_table, 0)
            except Exception:
                clients_df = pd.DataFrame()
            self._rebuild_site_client_maps(site_clients_df, clients_df)
            self.apply_filters(fit_all=True)
            self.status_label.setText(f"Loaded {len(self._raw_df)} rows from {table_name}")
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self._links_df = pd.DataFrame()
            self._filtered_links_df = pd.DataFrame()
            self._site_client_no_by_site = {}
            self._site_client_name_by_site = {}
            self._push_map_data(fit_all=True)
            self.status_label.setText("Failed to load map data.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Map Load Failed", str(exc))

    def apply_filters(self, fit_all: bool = False) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self._filtered_links_df = pd.DataFrame()
            self._push_map_data(fit_all=fit_all)
            return

        df = self._raw_df
        site_id_token = self.site_id_filter.text().strip().lower()
        name_token = self.name_filter.text().strip().lower()
        post_token = self.postcode_filter.text().strip().lower()
        client_token = self.client_filter.text().strip().lower()
        state_token = self.state_filter.currentText().strip().upper()
        usage_token = self.site_usage_filter.currentText().strip().lower()
        congestion_token = self.site_congestion_filter.currentText().strip().lower()

        if site_id_token and "SITE_ID" in df.columns:
            vals = df["SITE_ID"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(site_id_token, regex=False)]
        if name_token and "NAME" in df.columns:
            vals = df["NAME"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(name_token, regex=False)]
        if post_token and "POSTCODE" in df.columns:
            vals = df["POSTCODE"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(post_token, regex=False)]
        if state_token and state_token != "ALL" and "STATE" in df.columns:
            vals = df["STATE"].fillna("").astype(str).str.upper().str.strip()
            df = df[vals.eq(state_token)]
        if client_token:
            if "SITE_ID" not in df.columns:
                df = df.iloc[0:0]
            else:
                site_keys = df["SITE_ID"].fillna("").astype(str).str.strip()
                client_no_vals = site_keys.map(lambda site_id: self._site_client_no_by_site.get(site_id, ""))
                client_name_vals = site_keys.map(lambda site_id: self._site_client_name_by_site.get(site_id, ""))
                mask = (
                    client_no_vals.astype(str).str.lower().str.contains(client_token, regex=False)
                    | client_name_vals.astype(str).str.lower().str.contains(client_token, regex=False)
                )
                df = df[mask]
        if usage_token and usage_token != "all":
            if "SITE_ID" in df.columns:
                site_keys = df["SITE_ID"].fillna("").astype(str).str.strip()
                usage_vals = site_keys.map(lambda sid: self._site_usage_family_by_site.get(sid, "unknown")).astype(str).str.lower()
                df = df[usage_vals.eq(usage_token)]
            else:
                df = df.iloc[0:0]
        if congestion_token and congestion_token != "all":
            if "SITE_ID" in df.columns:
                site_keys = df["SITE_ID"].fillna("").astype(str).str.strip()
                risk_vals = site_keys.map(
                    lambda sid: str(self._site_intel_by_site.get(sid, {}).get("congestion_risk", "unknown")).lower()
                )
                df = df[risk_vals.eq(congestion_token)]
            else:
                df = df.iloc[0:0]

        self._filtered_df = df.reset_index(drop=True)
        link_df = self._links_df
        if not link_df.empty:
            if "site_count" in link_df.columns:
                link_df = link_df[pd.to_numeric(link_df["site_count"], errors="coerce").eq(2)]
            if "site_a_id" in link_df.columns and "site_b_id" in link_df.columns and "SITE_ID" in self._filtered_df.columns:
                allowed_sites = set(self._filtered_df["SITE_ID"].fillna("").astype(str).str.strip().tolist())
                a_vals = link_df["site_a_id"].fillna("").astype(str).str.strip()
                b_vals = link_df["site_b_id"].fillna("").astype(str).str.strip()
                link_df = link_df[a_vals.isin(allowed_sites) & b_vals.isin(allowed_sites)]
            link_lic_token = self.link_licence_filter.text().strip().lower()
            if link_lic_token and "licence_no" in link_df.columns:
                vals = link_df["licence_no"].fillna("").astype(str).str.lower()
                link_df = link_df[vals.str.contains(link_lic_token, regex=False)]
            if client_token:
                no_vals = (
                    link_df["inferred_client_no"].fillna("").astype(str).str.lower()
                    if "inferred_client_no" in link_df.columns
                    else pd.Series([""] * len(link_df), index=link_df.index, dtype="object")
                )
                name_vals = (
                    link_df["inferred_client_name"].fillna("").astype(str).str.lower()
                    if "inferred_client_name" in link_df.columns
                    else pd.Series([""] * len(link_df), index=link_df.index, dtype="object")
                )
                link_df = link_df[
                    no_vals.str.contains(client_token, regex=False) | name_vals.str.contains(client_token, regex=False)
                ]
            conf_token = self.link_confidence_filter.currentText().strip().lower()
            if conf_token and conf_token != "all":
                if "confidence" in link_df.columns:
                    vals = link_df["confidence"].fillna("").astype(str).str.lower().str.strip()
                elif "mapping_confidence_score" in link_df.columns:
                    vals = link_df["mapping_confidence_score"].map(_confidence_bucket_from_score).astype(str)
                else:
                    vals = pd.Series([""] * len(link_df), index=link_df.index, dtype="object")
                link_df = link_df[vals.eq(conf_token)]
            band_token = self.link_band_filter.currentText().strip().lower()
            if band_token and band_token != "all" and "mw_band_class" in link_df.columns:
                vals = link_df["mw_band_class"].fillna("").astype(str).str.lower().str.strip()
                link_df = link_df[vals.eq(band_token)]
            risk_token = self.link_risk_filter.currentText().strip().lower()
            if risk_token and risk_token != "all" and "renewal_risk" in link_df.columns:
                vals = link_df["renewal_risk"].fillna("").astype(str).str.lower().str.strip()
                link_df = link_df[vals.eq(risk_token)]
            mapping_token = self.link_mapping_filter.currentText().strip().lower()
            if mapping_token and mapping_token != "all" and "mapping_status" in link_df.columns:
                vals = link_df["mapping_status"].fillna("").astype(str).str.lower().str.strip()
                link_df = link_df[vals.eq(mapping_token)]
            self._filtered_links_df = link_df.reset_index(drop=True)
        else:
            self._filtered_links_df = pd.DataFrame()
        self.status_label.setText(
            f"Showing {len(self._filtered_df)} of {len(self._raw_df)} sites | "
            f"{len(self._filtered_links_df)} links | selected site: {self._selected_site_id or '-'}"
        )
        self._push_map_data(fit_all=fit_all)


class LocalMapCanvas(QtWidgets.QGraphicsView):
    view_changed = QT_SIGNAL(object)
    cursor_changed = QT_SIGNAL(object)
    site_selected = QT_SIGNAL(object)

    def __init__(self):
        super().__init__()
        self._scene = QtWidgets.QGraphicsScene(self)
        self.setScene(self._scene)
        self.setMouseTracking(True)
        self.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        self.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing, True)
        self.setTransformationAnchor(QtWidgets.QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QtWidgets.QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QtWidgets.QGraphicsView.DragMode.ScrollHandDrag)
        self._apply_crosshair_cursor()

        self._rows: List[Dict[str, object]] = []
        self._links: List[Dict[str, object]] = []
        self._selected_site_id = ""
        self._label_mode = "off"
        self._show_sites = True
        self._show_links = True
        self._site_color_mode = "fixed"
        self._link_color_mode = "confidence"
        self._show_bitmap_background = True
        self._outline_bounds = QtCore.QRectF(113.0, 10.0, 41.0, 34.8)
        self._outline_lods: Dict[str, List[List[Tuple[float, float]]]] = AUS_OUTLINE_LODS
        self._bg_pixmaps = self._build_background_pixmaps()
        self._bg_items: List[QtWidgets.QGraphicsPixmapItem] = []
        self._active_bg_level = -1
        self._outline_items: Dict[str, List[QtWidgets.QGraphicsPolygonItem]] = {}
        self._active_outline_level = ""
        self._google_zoom_min = 0.0
        self._google_zoom_max = 22.0
        self._google_fit_zoom = 4.0
        self._google_base_scale = 1.0

    def _apply_crosshair_cursor(self) -> None:
        self.setCursor(QtCore.Qt.CursorShape.CrossCursor)
        self.viewport().setCursor(QtCore.Qt.CursorShape.CrossCursor)

    def _map_point(self, lat: float, lon: float) -> QtCore.QPointF:
        return QtCore.QPointF(float(lon), float(-lat))

    def _outline_polygons(self, level: str = "high") -> List[List[Tuple[float, float]]]:
        if level in self._outline_lods:
            return self._outline_lods[level]
        return self._outline_lods.get("high", [])

    def _status_payload(self) -> Dict[str, object]:
        center_scene = self.mapToScene(self.viewport().rect().center())
        scale = self.transform().m11()
        return {
            "zoom": f"{self._google_zoom_from_scale(scale):.1f}",
            "center_lat": -float(center_scene.y()),
            "center_lon": float(center_scene.x()),
            "bitmap_level": self._current_bitmap_level_name(),
            "vector_level": self._current_outline_level_name(),
        }

    def _google_zoom_from_scale(self, scale: float) -> float:
        if scale <= 0.0 or self._google_base_scale <= 0.0:
            return self._google_fit_zoom
        zoom = self._google_fit_zoom + math.log2(scale / self._google_base_scale)
        return max(self._google_zoom_min, min(self._google_zoom_max, zoom))

    def _scale_from_google_zoom(self, zoom: float) -> float:
        z = max(self._google_zoom_min, min(self._google_zoom_max, float(zoom)))
        return max(1e-9, self._google_base_scale * (2.0 ** (z - self._google_fit_zoom)))

    def _set_google_zoom(self, zoom: float) -> None:
        current_scale = float(self.transform().m11())
        if current_scale <= 0.0:
            return
        target_scale = self._scale_from_google_zoom(zoom)
        factor = target_scale / current_scale
        self.scale(factor, factor)
        self._emit_view_changed()

    def _emit_view_changed(self) -> None:
        self._sync_background_for_zoom()
        self._sync_outline_for_zoom()
        self.view_changed.emit(self._status_payload())

    def _lon_lat_to_pixel(self, lon: float, lat: float, width: int, height: int) -> QtCore.QPointF:
        min_lon = float(self._outline_bounds.left())
        max_lon = float(self._outline_bounds.right())
        min_lat = -float(self._outline_bounds.bottom())
        max_lat = -float(self._outline_bounds.top())
        x = (float(lon) - min_lon) / max(max_lon - min_lon, 0.00001) * float(max(width - 1, 1))
        y = (max_lat - float(lat)) / max(max_lat - min_lat, 0.00001) * float(max(height - 1, 1))
        return QtCore.QPointF(x, y)

    def _local_bitmap_lod_dir(self) -> Path:
        return Path(__file__).resolve().parent / "data" / "local_map_bitmap_lods"

    def _load_external_background_pixmaps(self) -> List[QtGui.QPixmap]:
        base_dir = self._local_bitmap_lod_dir()
        if not base_dir.exists():
            return []

        metadata_path = base_dir / "metadata.json"
        files: List[Path] = []
        dims_by_file: Dict[str, Tuple[int, int]] = {}
        if metadata_path.exists():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                levels = metadata.get("levels", {})
                if isinstance(levels, dict):
                    for level in ["low", "medium", "high"]:
                        level_info = levels.get(level, {})
                        if isinstance(level_info, dict):
                            filename = level_info.get("filename")
                            if isinstance(filename, str) and filename.strip():
                                clean_name = filename.strip()
                                files.append(base_dir / clean_name)
                                try:
                                    w = int(level_info.get("width", 0))
                                    h = int(level_info.get("height", 0))
                                    if w > 0 and h > 0:
                                        dims_by_file[clean_name] = (w, h)
                                except Exception:
                                    pass
            except Exception:
                files = []

        if len(files) != 3:
            files = [
                base_dir / "lod_low.png",
                base_dir / "lod_medium.png",
                base_dir / "lod_high.png",
            ]

        def _image_dims(path: Path) -> Optional[Tuple[int, int]]:
            key = path.name
            if key in dims_by_file:
                return dims_by_file[key]
            try:
                reader = QtGui.QImageReader(str(path))
                size = reader.size()
                if size.isValid() and size.width() > 0 and size.height() > 0:
                    return int(size.width()), int(size.height())
            except Exception:
                return None
            return None

        def _allocation_limit_mb() -> int:
            if hasattr(QtGui.QImageReader, "allocationLimit"):
                try:
                    return max(1, int(QtGui.QImageReader.allocationLimit()))
                except Exception:
                    return 256
            return 256

        limit_mb = _allocation_limit_mb()

        pixmaps: List[QtGui.QPixmap] = []
        for path in files:
            pixmap = QtGui.QPixmap()
            if path.exists():
                dims = _image_dims(path)
                if dims is not None:
                    est_mb = (float(dims[0]) * float(dims[1]) * 4.0) / (1024.0 * 1024.0)
                    # Leave headroom under Qt's image allocation ceiling.
                    if est_mb <= float(limit_mb) * 0.9:
                        pixmap = QtGui.QPixmap(str(path))
                else:
                    pixmap = QtGui.QPixmap(str(path))
            if pixmap.isNull():
                if not pixmaps:
                    return []
                pixmaps.append(pixmaps[-1])
                continue
            pixmaps.append(pixmap)
        while len(pixmaps) < 3 and pixmaps:
            pixmaps.append(pixmaps[-1])
        return pixmaps

    def _build_background_pixmaps(self) -> List[QtGui.QPixmap]:
        external = self._load_external_background_pixmaps()
        if external:
            return external
        return self._build_fallback_background_pixmaps()

    def _build_fallback_background_pixmaps(self) -> List[QtGui.QPixmap]:
        levels = [(320, 240, 8), (640, 480, 4), (1280, 960, 2)]
        polygons = self._outline_polygons("high")
        out: List[QtGui.QPixmap] = []
        for width, height, grid_step in levels:
            image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_ARGB32)
            image.fill(QtGui.QColor("#d6e5f2"))
            painter = QtGui.QPainter(image)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)

            # Coarse lat/lon grid improves orientation when zooming and panning.
            grid_pen = QtGui.QPen(QtGui.QColor(255, 255, 255, 90))
            grid_pen.setWidth(1)
            painter.setPen(grid_pen)
            lon = 114
            while lon <= 154:
                p0 = self._lon_lat_to_pixel(float(lon), -10.0, width, height)
                p1 = self._lon_lat_to_pixel(float(lon), -44.8, width, height)
                painter.drawLine(QtCore.QPointF(p0.x(), p0.y()), QtCore.QPointF(p1.x(), p1.y()))
                lon += grid_step
            lat = -44
            while lat <= -10:
                p0 = self._lon_lat_to_pixel(113.0, float(lat), width, height)
                p1 = self._lon_lat_to_pixel(154.0, float(lat), width, height)
                painter.drawLine(QtCore.QPointF(p0.x(), p0.y()), QtCore.QPointF(p1.x(), p1.y()))
                lat += grid_step

            land_brush = QtGui.QBrush(QtGui.QColor("#bdd4b5"))
            coast_pen = QtGui.QPen(QtGui.QColor("#617d58"))
            coast_pen.setWidth(1)
            painter.setPen(coast_pen)
            painter.setBrush(land_brush)
            for points in polygons:
                poly = QtGui.QPolygonF(
                    [self._lon_lat_to_pixel(lon, lat, width, height) for (lon, lat) in points]
                )
                painter.drawPolygon(poly)

            painter.end()
            out.append(QtGui.QPixmap.fromImage(image))
        return out

    def _draw_bitmap_background(self) -> None:
        self._bg_items = []
        self._active_bg_level = -1
        if not self._show_bitmap_background or not self._bg_pixmaps:
            return
        for idx, pixmap in enumerate(self._bg_pixmaps):
            item = self._scene.addPixmap(pixmap)
            transform = QtGui.QTransform()
            transform.scale(
                float(self._outline_bounds.width()) / max(float(pixmap.width()), 1.0),
                float(self._outline_bounds.height()) / max(float(pixmap.height()), 1.0),
            )
            item.setTransform(transform)
            item.setPos(self._outline_bounds.left(), self._outline_bounds.top())
            item.setVisible(False)
            item.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
            item.setZValue(-1000.0 + float(idx))
            self._bg_items.append(item)

    def _pick_background_level(self, scale: float) -> int:
        # Local map zoom uses transform scale (often hundreds at close zoom).
        if scale < 300.0:
            return 0
        if scale < 700.0:
            return 1
        return 2

    def _pick_outline_level(self, scale: float) -> str:
        # Always use highest-detail vector outline for consistency.
        _ = scale
        return "high"

    def _bitmap_level_name(self, level: int) -> str:
        if level <= 0:
            return "low"
        if level == 1:
            return "medium"
        return "high"

    def _current_bitmap_level_name(self) -> str:
        if not self._show_bitmap_background:
            return "off"
        if not self._bg_items:
            return "none"
        scale = float(self.transform().m11())
        return self._bitmap_level_name(self._pick_background_level(scale))

    def _current_outline_level_name(self) -> str:
        if self._active_outline_level:
            return self._active_outline_level
        return self._pick_outline_level(float(self.transform().m11()))

    def _sync_background_for_zoom(self) -> None:
        if not self._bg_items:
            return
        if not self._show_bitmap_background:
            for item in self._bg_items:
                item.setVisible(False)
            self._active_bg_level = -1
            return
        scale = float(self.transform().m11())
        level = self._pick_background_level(scale)
        if level == self._active_bg_level:
            return
        for idx, item in enumerate(self._bg_items):
            item.setVisible(idx == level)
        self._active_bg_level = level

    def _sync_outline_for_zoom(self) -> None:
        if not self._outline_items:
            return
        level = self._pick_outline_level(float(self.transform().m11()))
        if level == self._active_outline_level:
            return
        for lod, items in self._outline_items.items():
            visible = lod == level
            for item in items:
                item.setVisible(visible)
        self._active_outline_level = level

    def set_bitmap_background_enabled(self, enabled: bool) -> None:
        self._show_bitmap_background = bool(enabled)
        self.redraw()

    def _draw_outline(self) -> None:
        outline_pen = QtGui.QPen(QtGui.QColor("#707070"))
        outline_pen.setWidth(0)
        outline_brush = QtGui.QBrush(QtCore.Qt.BrushStyle.NoBrush)
        self._outline_items = {}
        self._active_outline_level = ""
        for lod in ["low", "medium", "high"]:
            items: List[QtWidgets.QGraphicsPolygonItem] = []
            for points in self._outline_polygons(lod):
                poly = QtGui.QPolygonF([self._map_point(lat, lon) for (lon, lat) in points])
                item = self._scene.addPolygon(poly, outline_pen, outline_brush)
                item.setVisible(False)
                item.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
                item.setZValue(-200.0)
                items.append(item)
            self._outline_items[lod] = items
        self._sync_outline_for_zoom()

    def _palette_color(self, key: str, palette: List[str]) -> QtGui.QColor:
        if not key.strip():
            return QtGui.QColor("#7f8c8d")
        idx = abs(hash(key.strip().lower())) % len(palette)
        return QtGui.QColor(palette[idx])

    def _link_color(self, row: Dict[str, object]) -> QtGui.QColor:
        mode = self._link_color_mode.strip().lower()
        confidence = str(row.get("confidence", "")).strip().lower()
        if mode == "renewal risk":
            risk = str(row.get("renewal_risk", "")).strip().lower()
            if risk in {"expired", "high"}:
                return QtGui.QColor("#d7191c")
            if risk in {"watch", "medium"}:
                return QtGui.QColor("#fdae61")
            if risk == "low":
                return QtGui.QColor("#1a9641")
            return QtGui.QColor("#757575")
        if mode == "band class":
            band = str(row.get("mw_band_class", "")).strip()
            return self._palette_color(
                band,
                ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#17becf", "#8c564b"],
            )
        if mode == "mapping status":
            status = str(row.get("mapping_status", "")).strip().lower()
            if status == "mapped":
                return QtGui.QColor("#1a9641")
            if status in {"partial", "inferred_only"}:
                return QtGui.QColor("#fdae61")
            if status in {"ambiguous", "unmapped"}:
                return QtGui.QColor("#d7191c")
            return QtGui.QColor("#7f8c8d")
        if mode == "client":
            client_key = str(row.get("inferred_client_no", "") or row.get("inferred_client_name", "")).strip()
            return self._palette_color(
                client_key,
                ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f", "#edc949", "#af7aa1", "#ff9da7"],
            )
        if confidence == "high":
            return QtGui.QColor("#1b9e77")
        if confidence == "low":
            return QtGui.QColor("#7570b3")
        return QtGui.QColor("#d95f02")

    def _site_color(self, row: Dict[str, object]) -> QtGui.QColor:
        mode = self._site_color_mode.strip().lower()
        if mode == "client":
            key = str(row.get("client_no", "") or row.get("client_name", "")).strip()
            return self._palette_color(
                key,
                ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f", "#edc949", "#af7aa1", "#ff9da7"],
            )
        if mode == "usage family":
            family = str(row.get("usage_family", "")).strip().lower()
            if family == "mobile":
                return QtGui.QColor("#2a9d8f")
            if family == "fixed":
                return QtGui.QColor("#457b9d")
            if family == "satellite":
                return QtGui.QColor("#9b5de5")
            return QtGui.QColor("#7f8c8d")
        if mode == "congestion risk":
            risk = str(row.get("congestion_risk", "")).strip().lower()
            if risk == "high":
                return QtGui.QColor("#d7191c")
            if risk == "medium":
                return QtGui.QColor("#fdae61")
            if risk == "low":
                return QtGui.QColor("#1a9641")
            return QtGui.QColor("#7f8c8d")
        if mode == "link degree":
            degree = _safe_float(row.get("active_link_degree", ""))
            if degree is None:
                return QtGui.QColor("#7f8c8d")
            if degree >= 10:
                return QtGui.QColor("#d7191c")
            if degree >= 5:
                return QtGui.QColor("#fdae61")
            return QtGui.QColor("#1a9641")
        return QtGui.QColor("#1f78b4")

    def color_for_link_row(self, row: Dict[str, object]) -> QtGui.QColor:
        return self._link_color(row)

    def _draw_links(self) -> None:
        if not self._show_links:
            return
        for row in self._links:
            try:
                lat1 = float(row.get("lat1", "nan"))
                lon1 = float(row.get("lon1", "nan"))
                lat2 = float(row.get("lat2", "nan"))
                lon2 = float(row.get("lon2", "nan"))
            except Exception:
                continue
            if any(pd.isna(v) for v in [lat1, lon1, lat2, lon2]):
                continue
            p1 = self._map_point(lat1, lon1)
            p2 = self._map_point(lat2, lon2)
            pen = QtGui.QPen(self._link_color(row))
            pen.setWidth(0)
            line = self._scene.addLine(QtCore.QLineF(p1, p2), pen)
            line.setToolTip(
                "\n".join(
                    [
                        f"LINK_FACT_ID: {row.get('link_fact_id', '')}",
                        f"LICENCE_NO(s): {row.get('licence_no', '')}",
                        f"SITE_A: {row.get('site_a_id', '')}",
                        f"SITE_B: {row.get('site_b_id', '')}",
                        f"CONFIDENCE: {row.get('confidence', '')}",
                        f"MAPPING: {row.get('mapping_status', '')}",
                        f"RENEWAL RISK: {row.get('renewal_risk', '')}",
                        f"BAND CLASS: {row.get('mw_band_class', '')}",
                        f"CLIENT_NO: {row.get('inferred_client_no', '')}",
                        f"CLIENT: {row.get('inferred_client_name', '')}",
                    ]
                )
            )

    def _draw_sites(self) -> None:
        if not self._show_sites:
            return
        label_brush = QtGui.QBrush(QtGui.QColor("#202020"))
        label_mode = str(self._label_mode or "").strip().lower()
        show_all_labels = label_mode == "all"
        show_selected_label = label_mode == "selected"
        for row in self._rows:
            try:
                lat = float(row.get("lat", "nan"))
                lon = float(row.get("lon", "nan"))
            except Exception:
                continue
            if any(pd.isna(v) for v in [lat, lon]):
                continue
            p = self._map_point(lat, lon)
            site_id = str(row.get("site_id", "")).strip()
            is_selected = bool(site_id and site_id == self._selected_site_id)
            marker_radius_px = 3.2 if is_selected else 2.0
            marker_color = self._site_color(row)
            marker_pen = QtGui.QPen(QtGui.QColor("#f6c945") if is_selected else QtGui.QColor("#144a75"))
            marker_pen.setWidth(2 if is_selected else 1)
            marker_brush = QtGui.QBrush(marker_color)
            item = QtWidgets.QGraphicsEllipseItem(
                -marker_radius_px,
                -marker_radius_px,
                2.0 * marker_radius_px,
                2.0 * marker_radius_px,
            )
            item.setPen(marker_pen)
            item.setBrush(marker_brush)
            item.setFlag(QtWidgets.QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            item.setPos(p)
            item.setData(0, "site_marker")
            item.setData(1, site_id)
            self._scene.addItem(item)
            site_name = str(row.get("name", "") or row.get("site_id", "") or "Site")
            item.setToolTip(
                "\n".join(
                    [
                        site_name,
                        f"SITE_ID: {row.get('site_id', '')}",
                        f"STATE: {row.get('state', '')}",
                        f"POSTCODE: {row.get('postcode', '')}",
                        f"CLIENT_NO: {row.get('client_no', '')}",
                        f"CLIENT: {row.get('client_name', '')}",
                        f"USAGE FAMILY: {row.get('usage_family', '')}",
                        f"CONGESTION: {row.get('congestion_risk', '')}",
                        f"LINK DEGREE: {row.get('active_link_degree', '')}",
                    ]
                )
            )
            if show_all_labels or (show_selected_label and is_selected):
                text = self._scene.addSimpleText(site_name)
                text.setBrush(label_brush)
                text.setPos(p.x() + 0.1, p.y() - 0.3)
                # Keep labels readable regardless of zoom level and draw above markers/links.
                text.setFlag(QtWidgets.QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
                text.setZValue(20.0)

    def _bounds_from_data(self) -> Optional[QtCore.QRectF]:
        xs: List[float] = []
        ys: List[float] = []
        for row in self._rows:
            try:
                lat = float(row.get("lat", "nan"))
                lon = float(row.get("lon", "nan"))
            except Exception:
                continue
            if any(pd.isna(v) for v in [lat, lon]):
                continue
            p = self._map_point(lat, lon)
            xs.append(float(p.x()))
            ys.append(float(p.y()))
        for row in self._links:
            try:
                lat1 = float(row.get("lat1", "nan"))
                lon1 = float(row.get("lon1", "nan"))
                lat2 = float(row.get("lat2", "nan"))
                lon2 = float(row.get("lon2", "nan"))
            except Exception:
                continue
            if any(pd.isna(v) for v in [lat1, lon1, lat2, lon2]):
                continue
            p1 = self._map_point(lat1, lon1)
            p2 = self._map_point(lat2, lon2)
            xs.extend([float(p1.x()), float(p2.x())])
            ys.extend([float(p1.y()), float(p2.y())])
        if not xs or not ys:
            return None
        min_x = min(xs)
        max_x = max(xs)
        min_y = min(ys)
        max_y = max(ys)
        return QtCore.QRectF(min_x, min_y, max(max_x - min_x, 0.001), max(max_y - min_y, 0.001))

    def redraw(self) -> None:
        self._scene.clear()
        self._draw_bitmap_background()
        self._draw_outline()
        self._draw_links()
        self._draw_sites()
        self._apply_crosshair_cursor()
        self._emit_view_changed()

    def set_map_data(
        self,
        rows: List[Dict[str, object]],
        links: List[Dict[str, object]],
        *,
        label_mode: str,
        show_sites: bool,
        show_links: bool,
        site_color_mode: str,
        link_color_mode: str,
        selected_site_id: str,
        fit_all: bool,
    ) -> None:
        self._rows = rows
        self._links = links
        self._label_mode = label_mode
        self._show_sites = bool(show_sites)
        self._show_links = bool(show_links)
        self._site_color_mode = str(site_color_mode or "fixed")
        self._link_color_mode = str(link_color_mode or "confidence")
        self._selected_site_id = str(selected_site_id or "").strip()
        self.redraw()
        if fit_all:
            self.fit_all()

    def fit_all(self) -> None:
        rect = self._bounds_from_data()
        if rect is None:
            rect = self._outline_bounds
        pad = max(rect.width(), rect.height()) * 0.05
        rect = rect.adjusted(-pad, -pad, pad, pad)
        self.fitInView(rect, QtCore.Qt.AspectRatioMode.KeepAspectRatio)
        scale = float(self.transform().m11())
        if scale > 0.0:
            self._google_base_scale = scale / (2.0 ** self._google_fit_zoom)
        self._emit_view_changed()

    def zoom_in(self) -> None:
        current = self._google_zoom_from_scale(float(self.transform().m11()))
        self._set_google_zoom(current + 1.0)

    def zoom_out(self) -> None:
        current = self._google_zoom_from_scale(float(self.transform().m11()))
        self._set_google_zoom(current - 1.0)

    def set_pan_enabled(self, enabled: bool) -> None:
        self.setDragMode(
            QtWidgets.QGraphicsView.DragMode.ScrollHandDrag
            if enabled
            else QtWidgets.QGraphicsView.DragMode.NoDrag
        )
        # Keep a consistent crosshair pointer even when pan mode changes.
        self._apply_crosshair_cursor()

    def wheelEvent(self, event):  # type: ignore[override]
        delta = event.angleDelta().y() if hasattr(event, "angleDelta") else 0
        if delta > 0:
            steps = max(1, int(delta / 120))
            current = self._google_zoom_from_scale(float(self.transform().m11()))
            self._set_google_zoom(current + float(steps))
        elif delta < 0:
            steps = max(1, int(abs(delta) / 120))
            current = self._google_zoom_from_scale(float(self.transform().m11()))
            self._set_google_zoom(current - float(steps))
        else:
            super().wheelEvent(event)

    def mousePressEvent(self, event):  # type: ignore[override]
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        item = self.itemAt(pos)
        selected_site_id = ""
        if item is not None:
            marker_type = str(item.data(0) or "")
            if marker_type == "site_marker":
                selected_site_id = str(item.data(1) or "").strip()
        if selected_site_id:
            self._selected_site_id = selected_site_id
            self.site_selected.emit({"site_id": selected_site_id})
            self.redraw()
        super().mousePressEvent(event)
        self._apply_crosshair_cursor()

    def mouseMoveEvent(self, event):  # type: ignore[override]
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        point = self.mapToScene(pos)
        self.cursor_changed.emit({"lat": -float(point.y()), "lon": float(point.x())})
        super().mouseMoveEvent(event)
        self._apply_crosshair_cursor()

    def leaveEvent(self, event):  # type: ignore[override]
        self.cursor_changed.emit(None)
        super().leaveEvent(event)

    def enterEvent(self, event):  # type: ignore[override]
        super().enterEvent(event)
        self._apply_crosshair_cursor()

    def mouseReleaseEvent(self, event):  # type: ignore[override]
        super().mouseReleaseEvent(event)
        self._apply_crosshair_cursor()
        self._emit_view_changed()

    def resizeEvent(self, event):  # type: ignore[override]
        super().resizeEvent(event)
        self._emit_view_changed()


class SiteDirectionDiagram(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(160)
        self._site_name = ""
        self._links: List[Dict[str, object]] = []
        self._antennas: List[Dict[str, object]] = []

    def clear(self) -> None:
        self._site_name = ""
        self._links = []
        self._antennas = []
        self.update()

    def set_payload(
        self,
        *,
        site_name: str,
        links: List[Dict[str, object]],
        antennas: List[Dict[str, object]],
    ) -> None:
        self._site_name = site_name.strip()
        self._links = links[:32]
        self._antennas = antennas[:32]
        self.update()

    def _endpoint(self, cx: float, cy: float, radius: float, bearing_deg: float) -> QtCore.QPointF:
        rad = math.radians(float(bearing_deg))
        x = cx + radius * math.sin(rad)
        y = cy - radius * math.cos(rad)
        return QtCore.QPointF(x, y)

    def paintEvent(self, event):  # type: ignore[override]
        del event
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(8, 8, -8, -8)
        painter.fillRect(rect, QtGui.QColor("#f7f9fc"))

        if rect.width() <= 20 or rect.height() <= 20:
            painter.end()
            return

        center_x = float(rect.center().x())
        center_y = float(rect.center().y()) + 10.0
        radius = min(float(rect.width()), float(rect.height())) * 0.34

        # Compass scaffold
        ring_pen = QtGui.QPen(QtGui.QColor("#b7c3d0"))
        ring_pen.setWidth(1)
        painter.setPen(ring_pen)
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QtCore.QPointF(center_x, center_y), radius, radius)
        painter.drawLine(QtCore.QPointF(center_x, center_y - radius), QtCore.QPointF(center_x, center_y + radius))
        painter.drawLine(QtCore.QPointF(center_x - radius, center_y), QtCore.QPointF(center_x + radius, center_y))

        text_pen = QtGui.QPen(QtGui.QColor("#4e5d6c"))
        painter.setPen(text_pen)
        painter.drawText(int(center_x - 5), int(center_y - radius - 6), "N")
        painter.drawText(int(center_x - 5), int(center_y + radius + 14), "S")
        painter.drawText(int(center_x + radius + 6), int(center_y + 4), "E")
        painter.drawText(int(center_x - radius - 14), int(center_y + 4), "W")

        # Directional antennas
        for ant in self._antennas:
            bearing = _safe_float(ant.get("bearing_deg"))
            if bearing is None:
                continue
            color = QtGui.QColor(str(ant.get("color", "#6f42c1")))
            pen = QtGui.QPen(color)
            pen.setStyle(QtCore.Qt.PenStyle.DashLine)
            pen.setWidth(2)
            painter.setPen(pen)
            end = self._endpoint(center_x, center_y, radius * 0.75, bearing)
            painter.drawLine(QtCore.QPointF(center_x, center_y), end)

        # Link rays
        for link in self._links:
            bearing = _safe_float(link.get("bearing_deg"))
            if bearing is None:
                continue
            color = QtGui.QColor(str(link.get("color", "#1f78b4")))
            pen = QtGui.QPen(color)
            pen.setWidth(2)
            painter.setPen(pen)
            end = self._endpoint(center_x, center_y, radius * 0.98, bearing)
            painter.drawLine(QtCore.QPointF(center_x, center_y), end)
            painter.setBrush(QtGui.QBrush(color))
            painter.drawEllipse(end, 2.5, 2.5)

        # Site center
        painter.setPen(QtGui.QPen(QtGui.QColor("#334155")))
        painter.setBrush(QtGui.QBrush(QtGui.QColor("#f6c945")))
        painter.drawEllipse(QtCore.QPointF(center_x, center_y), 4.0, 4.0)

        title = self._site_name or "No site selected"
        painter.setPen(QtGui.QPen(QtGui.QColor("#1f2937")))
        painter.drawText(rect.adjusted(6, 0, -6, -6), QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignHCenter, title)
        legend = f"Links: {len(self._links)}  |  Antenna azimuths: {len(self._antennas)}"
        painter.setPen(QtGui.QPen(QtGui.QColor("#5b6672")))
        painter.drawText(rect.adjusted(6, 0, -6, -6), QtCore.Qt.AlignmentFlag.AlignBottom | QtCore.Qt.AlignmentFlag.AlignHCenter, legend)
        painter.end()


class LocalMapTab(QtWidgets.QWidget):
    def __init__(self, get_db_settings: Callable[[], Dict[str, str]]):
        super().__init__()
        self._get_db_settings = get_db_settings
        self._raw_df = pd.DataFrame()
        self._filtered_df = pd.DataFrame()
        self._links_df = pd.DataFrame()
        self._filtered_links_df = pd.DataFrame()
        self._site_client_no_by_site: Dict[str, str] = {}
        self._site_client_name_by_site: Dict[str, str] = {}
        self._site_intel_by_site: Dict[str, Dict[str, object]] = {}
        self._site_usage_family_by_site: Dict[str, str] = {}
        self._site_usage_class_by_site: Dict[str, str] = {}
        self._antenna_azimuth_by_site: Dict[str, List[Dict[str, object]]] = {}
        self._selected_site_id = ""

        self.refresh_button = QtWidgets.QPushButton("Refresh from DB")
        self.refresh_button.clicked.connect(self.refresh)
        self.limit_input = QtWidgets.QSpinBox()
        self.limit_input.setRange(0, 1_000_000)
        self.limit_input.setValue(0)
        self.limit_input.valueChanged.connect(lambda _v: self.apply_filters(fit_all=True))

        self.site_id_filter = QtWidgets.QLineEdit()
        self.name_filter = QtWidgets.QLineEdit()
        self.postcode_filter = QtWidgets.QLineEdit()
        self.state_filter = QtWidgets.QComboBox()
        self.state_filter.addItems(["All"] + AUS_STATE_TLAS)
        self.state_filter.setCurrentText(DEFAULT_IMPORT_STATE)
        self.client_filter = QtWidgets.QLineEdit()
        self.site_usage_filter = QtWidgets.QComboBox()
        self.site_usage_filter.addItems(["All"])
        self.site_congestion_filter = QtWidgets.QComboBox()
        self.site_congestion_filter.addItems(["All", "low", "medium", "high", "unknown"])
        self.show_names_mode = QtWidgets.QComboBox()
        self.show_names_mode.addItem("Off", "off")
        self.show_names_mode.addItem("Selected/Hover", "selected")
        self.show_names_mode.addItem("All", "all")
        self.show_sites_checkbox = QtWidgets.QCheckBox("Show sites")
        self.show_sites_checkbox.setChecked(True)
        self.show_links_checkbox = QtWidgets.QCheckBox("Show links")
        self.show_links_checkbox.setChecked(True)
        self.bitmap_bg_checkbox = QtWidgets.QCheckBox("Show bitmap background")
        self.bitmap_bg_checkbox.setChecked(True)
        self.pan_checkbox = QtWidgets.QCheckBox("Enable pan")
        self.pan_checkbox.setChecked(True)
        self.link_licence_filter = QtWidgets.QLineEdit()
        self.link_confidence_filter = QtWidgets.QComboBox()
        self.link_confidence_filter.addItems(["All", "high", "medium", "low"])
        self.link_band_filter = QtWidgets.QComboBox()
        self.link_band_filter.addItems(["All"])
        self.link_risk_filter = QtWidgets.QComboBox()
        self.link_risk_filter.addItems(["All", "low", "watch", "medium", "high", "expired", "unknown"])
        self.link_mapping_filter = QtWidgets.QComboBox()
        self.link_mapping_filter.addItems(["All", "mapped", "partial", "inferred_only", "ambiguous", "unmapped", "unknown"])
        self.site_color_mode = QtWidgets.QComboBox()
        self.site_color_mode.addItems(["Fixed", "Client", "Usage family", "Congestion risk", "Link degree"])
        self.link_color_mode = QtWidgets.QComboBox()
        self.link_color_mode.addItems(["Confidence", "Renewal risk", "Band class", "Mapping status", "Client"])

        self.zoom_in_button = QtWidgets.QPushButton("Zoom +")
        self.zoom_out_button = QtWidgets.QPushButton("Zoom -")
        self.fit_all_button = QtWidgets.QPushButton("Fit all")

        self.map_canvas = LocalMapCanvas()
        self.map_canvas.view_changed.connect(self._on_view_changed)
        self.map_canvas.cursor_changed.connect(self._on_cursor_changed)
        self.map_canvas.site_selected.connect(self._on_site_selected)

        self.zoom_in_button.clicked.connect(self.map_canvas.zoom_in)
        self.zoom_out_button.clicked.connect(self.map_canvas.zoom_out)
        self.fit_all_button.clicked.connect(self.map_canvas.fit_all)
        self.pan_checkbox.toggled.connect(self.map_canvas.set_pan_enabled)
        self.bitmap_bg_checkbox.toggled.connect(self.map_canvas.set_bitmap_background_enabled)
        self.show_sites_checkbox.toggled.connect(lambda _enabled: self.apply_filters(fit_all=False))
        self.show_links_checkbox.toggled.connect(lambda _enabled: self.apply_filters(fit_all=False))
        self.show_names_mode.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.link_confidence_filter.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.link_band_filter.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.link_risk_filter.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.link_mapping_filter.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.site_usage_filter.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.site_congestion_filter.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.site_color_mode.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.link_color_mode.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))
        self.link_licence_filter.textChanged.connect(lambda _t: self.apply_filters(fit_all=False))
        self.client_filter.textChanged.connect(lambda _t: self.apply_filters(fit_all=False))

        for widget in [self.site_id_filter, self.name_filter, self.postcode_filter]:
            widget.textChanged.connect(lambda _t: self.apply_filters(fit_all=False))
        self.state_filter.currentIndexChanged.connect(lambda _i: self.apply_filters(fit_all=False))

        self.status_label = QtWidgets.QLabel("No data loaded.")
        self.zoom_value_label = QtWidgets.QLabel("-")
        self.bitmap_level_value_label = QtWidgets.QLabel("-")
        self.vector_level_value_label = QtWidgets.QLabel("-")
        self.center_value_label = QtWidgets.QLabel("-")
        self.cursor_value_label = QtWidgets.QLabel("-")
        self.selected_site_title_label = QtWidgets.QLabel("Selected Site")
        self.selected_site_meta_label = QtWidgets.QLabel("No site selected.")
        self.selected_site_meta_label.setWordWrap(True)
        self.site_diagram = SiteDirectionDiagram()

        panel = QtWidgets.QWidget()
        panel_layout = QtWidgets.QVBoxLayout(panel)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(QtWidgets.QLabel("Limit (0 = all)"))
        top.addWidget(self.limit_input)
        panel_layout.addLayout(top)

        filters = QtWidgets.QFormLayout()
        filters.addRow("SITE_ID contains", self.site_id_filter)
        filters.addRow("NAME contains", self.name_filter)
        filters.addRow("POSTCODE contains", self.postcode_filter)
        filters.addRow("STATE", self.state_filter)
        filters.addRow("Client contains", self.client_filter)
        filters.addRow("Site usage family", self.site_usage_filter)
        filters.addRow("Site congestion", self.site_congestion_filter)
        filters.addRow("Link LICENCE_NO contains", self.link_licence_filter)
        filters.addRow("Link confidence", self.link_confidence_filter)
        filters.addRow("Link band class", self.link_band_filter)
        filters.addRow("Link renewal risk", self.link_risk_filter)
        filters.addRow("Link mapping", self.link_mapping_filter)
        filters.addRow("Site color mode", self.site_color_mode)
        filters.addRow("Link color mode", self.link_color_mode)
        filters.addRow("Show site names", self.show_names_mode)
        filters.addRow("", self.show_sites_checkbox)
        filters.addRow("", self.show_links_checkbox)
        filters.addRow("", self.bitmap_bg_checkbox)
        filters.addRow("", self.pan_checkbox)
        panel_layout.addLayout(filters)

        controls = QtWidgets.QHBoxLayout()
        controls.addWidget(self.zoom_in_button)
        controls.addWidget(self.zoom_out_button)
        controls.addWidget(self.fit_all_button)
        panel_layout.addLayout(controls)
        detail_group = QtWidgets.QGroupBox("Selected Site Directional View")
        detail_layout = QtWidgets.QVBoxLayout(detail_group)
        detail_layout.addWidget(self.selected_site_title_label)
        detail_layout.addWidget(self.selected_site_meta_label)
        detail_layout.addWidget(self.site_diagram)
        panel_layout.addWidget(detail_group, 1)
        panel_layout.addWidget(self.status_label)
        panel_layout.addStretch(1)
        panel_scroll = QtWidgets.QScrollArea()
        panel_scroll.setWidgetResizable(True)
        panel_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        panel_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        panel_scroll.setWidget(panel)
        panel_scroll.setMinimumWidth(360)

        content_layout = QtWidgets.QHBoxLayout()
        content_layout.addWidget(self.map_canvas, 4)
        content_layout.addWidget(panel_scroll, 2)

        footer = QtWidgets.QFrame()
        footer_layout = QtWidgets.QHBoxLayout(footer)
        footer_layout.setContentsMargins(8, 4, 8, 4)
        footer_layout.addWidget(QtWidgets.QLabel("Zoom:"))
        footer_layout.addWidget(self.zoom_value_label)
        footer_layout.addSpacing(12)
        footer_layout.addWidget(QtWidgets.QLabel("Bitmap LOD:"))
        footer_layout.addWidget(self.bitmap_level_value_label)
        footer_layout.addSpacing(12)
        footer_layout.addWidget(QtWidgets.QLabel("Vector LOD:"))
        footer_layout.addWidget(self.vector_level_value_label)
        footer_layout.addSpacing(12)
        footer_layout.addWidget(QtWidgets.QLabel("Center:"))
        footer_layout.addWidget(self.center_value_label)
        footer_layout.addSpacing(12)
        footer_layout.addWidget(QtWidgets.QLabel("Cursor:"))
        footer_layout.addWidget(self.cursor_value_label)
        footer_layout.addStretch(1)

        root_layout = QtWidgets.QVBoxLayout(self)
        root_layout.addLayout(content_layout, 1)
        root_layout.addWidget(footer, 0)
        self.setMinimumSize(320, 220)
        self.map_canvas.set_pan_enabled(self.pan_checkbox.isChecked())
        self.map_canvas.set_bitmap_background_enabled(self.bitmap_bg_checkbox.isChecked())

    def _fmt_coord(self, lat: object, lon: object) -> str:
        try:
            lat_f = float(lat)  # type: ignore[arg-type]
            lon_f = float(lon)  # type: ignore[arg-type]
            return f"{lat_f:.5f}, {lon_f:.5f}"
        except Exception:
            return "-"

    def _on_view_changed(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        self.zoom_value_label.setText(str(payload.get("zoom", "-")))
        self.bitmap_level_value_label.setText(str(payload.get("bitmap_level", "-")))
        self.vector_level_value_label.setText(str(payload.get("vector_level", "-")))
        self.center_value_label.setText(self._fmt_coord(payload.get("center_lat"), payload.get("center_lon")))

    def _on_cursor_changed(self, payload: object) -> None:
        if not isinstance(payload, dict):
            self.cursor_value_label.setText("-")
            return
        self.cursor_value_label.setText(self._fmt_coord(payload.get("lat"), payload.get("lon")))

    def _on_site_selected(self, payload: object) -> None:
        if isinstance(payload, dict):
            site_id = str(payload.get("site_id", "")).strip()
            if site_id:
                self._selected_site_id = site_id
        self._push_map_data(fit_all=False)

    def _label_mode(self) -> str:
        data = self.show_names_mode.currentData()
        return str(data or "off")

    def set_state_filter(self, state: str, *, fit_all: bool = True) -> None:
        state_norm = state.strip().upper()
        target = state_norm if state_norm in AUS_STATE_TLAS else "All"
        if self.state_filter.currentText().strip().upper() == target:
            self.apply_filters(fit_all=fit_all)
            return
        self.state_filter.setCurrentText(target)

    def _guess_lat_lon_cols(self, df: pd.DataFrame) -> Tuple[Optional[str], Optional[str]]:
        lat_col = None
        lon_col = None
        for c in df.columns:
            cu = str(c).upper()
            if lat_col is None and "LAT" in cu:
                lat_col = c
            if lon_col is None and ("LON" in cu or "LONG" in cu):
                lon_col = c
        return lat_col, lon_col

    def _build_site_coord_lookup(self) -> Dict[str, Dict[str, object]]:
        if self._filtered_df.empty or "SITE_ID" not in self._filtered_df.columns:
            return {}
        lat_col, lon_col = self._guess_lat_lon_cols(self._filtered_df)
        if not lat_col or not lon_col:
            return {}
        lat_vals = pd.to_numeric(self._filtered_df[lat_col], errors="coerce")
        lon_vals = pd.to_numeric(self._filtered_df[lon_col], errors="coerce")
        valid = lat_vals.notna() & lon_vals.notna()
        lookup: Dict[str, Dict[str, object]] = {}
        for idx, row in self._filtered_df.loc[valid].iterrows():
            site_id = str(row.get("SITE_ID", "")).strip()
            if not site_id:
                continue
            lookup[site_id] = {
                "lat": float(lat_vals.loc[idx]),
                "lon": float(lon_vals.loc[idx]),
            }
        return lookup

    def _pick_exact_column(self, columns: List[str], candidates: List[str]) -> str:
        lookup = {str(c).strip().upper(): str(c) for c in columns}
        for candidate in candidates:
            key = str(candidate).strip().upper()
            if key in lookup:
                return lookup[key]
        return ""

    def _pick_contains_column(self, columns: List[str], required_tokens: List[str]) -> str:
        for col in columns:
            col_norm = str(col).strip().upper()
            if all(token in col_norm for token in required_tokens):
                return str(col)
        return ""

    def _split_client_tokens(self, raw: object) -> List[str]:
        text = str(raw or "").strip()
        if not text:
            return []
        return [token.strip() for token in text.replace("|", ",").replace(";", ",").split(",") if token.strip()]

    def _set_combo_values(self, combo: QtWidgets.QComboBox, values: List[str]) -> None:
        current = combo.currentText().strip()
        combo.blockSignals(True)
        combo.clear()
        for value in values:
            combo.addItem(value)
        if current and combo.findText(current) >= 0:
            combo.setCurrentText(current)
        else:
            combo.setCurrentIndex(0)
        combo.blockSignals(False)

    def _refresh_dynamic_filters(self) -> None:
        usage_values = ["All"] + sorted(
            set([v for v in self._site_usage_family_by_site.values() if str(v).strip()])
        )
        self._set_combo_values(self.site_usage_filter, usage_values)
        band_values: List[str] = []
        if not self._links_df.empty and "mw_band_class" in self._links_df.columns:
            band_values = sorted(
                set([x for x in self._links_df["mw_band_class"].fillna("").astype(str).str.strip().tolist() if x])
            )
        self._set_combo_values(self.link_band_filter, ["All"] + band_values)

    def _rebuild_site_client_maps(
        self,
        site_clients_df: pd.DataFrame,
        clients_df: pd.DataFrame,
    ) -> None:
        self._site_client_no_by_site = {}
        self._site_client_name_by_site = {}
        if site_clients_df.empty:
            return

        site_client_cols = [str(c) for c in site_clients_df.columns]
        site_col = self._pick_exact_column(site_client_cols, ["SITE_ID", "SITEID"])
        if not site_col:
            site_col = self._pick_contains_column(site_client_cols, ["SITE"])
        client_col = self._pick_exact_column(site_client_cols, ["CLIENT_NO", "CLIENT_NUMBER", "CLIENTNO"])
        if not client_col:
            client_col = self._pick_contains_column(site_client_cols, ["CLIENT", "NO"])
        if not site_col or not client_col:
            return

        client_name_by_no: Dict[str, str] = {}
        if not clients_df.empty:
            client_cols = [str(c) for c in clients_df.columns]
            client_no_col = self._pick_exact_column(client_cols, ["CLIENT_NO", "CLIENT_NUMBER", "CLIENTNO"])
            if not client_no_col:
                client_no_col = self._pick_contains_column(client_cols, ["CLIENT", "NO"])
            name_col = self._pick_exact_column(
                client_cols,
                ["CLIENT_NAME", "NAME", "LEGAL_NAME", "TRADING_NAME", "CLIENT"],
            )
            if not name_col:
                name_col = self._pick_contains_column(client_cols, ["NAME"])
            if client_no_col:
                for _, row in clients_df.iterrows():
                    client_no = str(row.get(client_no_col, "")).strip()
                    if not client_no:
                        continue
                    raw_name = str(row.get(name_col, "")).strip() if name_col else ""
                    client_name_by_no[client_no] = raw_name or client_no

        no_values_by_site: Dict[str, set[str]] = {}
        for _, row in site_clients_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            if not site_id:
                continue
            tokens = self._split_client_tokens(row.get(client_col, ""))
            if not tokens:
                continue
            bucket = no_values_by_site.setdefault(site_id, set())
            for token in tokens:
                bucket.add(token)

        for site_id, client_nos in no_values_by_site.items():
            ordered_nos = sorted(client_nos)
            self._site_client_no_by_site[site_id] = ",".join(ordered_nos)
            names = [client_name_by_no.get(no, no) for no in ordered_nos]
            self._site_client_name_by_site[site_id] = ",".join(sorted(set(names)))

    def _rebuild_site_intel_maps(self, site_intel_df: pd.DataFrame) -> None:
        self._site_intel_by_site = {}
        if site_intel_df.empty:
            return
        cols = [str(c) for c in site_intel_df.columns]
        site_col = self._pick_exact_column(cols, ["site_id", "SITE_ID"]) or self._pick_contains_column(cols, ["SITE"])
        if not site_col:
            return
        for _, row in site_intel_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            if not site_id:
                continue
            self._site_intel_by_site[site_id] = {str(k): row.get(k) for k in site_intel_df.columns}

    def _rebuild_site_usage_maps(self, radio_df: pd.DataFrame) -> None:
        self._site_usage_family_by_site = {}
        self._site_usage_class_by_site = {}
        if radio_df.empty:
            return
        cols = [str(c) for c in radio_df.columns]
        site_col = self._pick_exact_column(cols, ["site_id", "SITE_ID"]) or self._pick_contains_column(cols, ["SITE"])
        fam_col = self._pick_exact_column(cols, ["radio_usage_family"]) or self._pick_contains_column(cols, ["USAGE", "FAMILY"])
        class_col = self._pick_exact_column(cols, ["radio_usage_class"]) or self._pick_contains_column(cols, ["USAGE", "CLASS"])
        if not site_col or not fam_col:
            return

        fam_count_by_site: Dict[str, Dict[str, int]] = {}
        class_count_by_site: Dict[str, Dict[str, int]] = {}
        for _, row in radio_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            if not site_id:
                continue
            family = str(row.get(fam_col, "")).strip().lower() or "unknown"
            fam_count_by_site.setdefault(site_id, {})
            fam_count_by_site[site_id][family] = fam_count_by_site[site_id].get(family, 0) + 1
            if class_col:
                klass = str(row.get(class_col, "")).strip().lower() or "unknown"
                class_count_by_site.setdefault(site_id, {})
                class_count_by_site[site_id][klass] = class_count_by_site[site_id].get(klass, 0) + 1

        for site_id, counts in fam_count_by_site.items():
            best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            self._site_usage_family_by_site[site_id] = best
        for site_id, counts in class_count_by_site.items():
            best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            self._site_usage_class_by_site[site_id] = best

    def _rebuild_antenna_azimuth_map(self, device_df: pd.DataFrame) -> None:
        self._antenna_azimuth_by_site = {}
        if device_df.empty:
            return
        cols = [str(c) for c in device_df.columns]
        site_col = self._pick_exact_column(cols, ["SITE_ID", "site_id"]) or self._pick_contains_column(cols, ["SITE"])
        az_col = self._pick_exact_column(cols, ["AZIMUTH", "azimuth"]) or self._pick_contains_column(cols, ["AZIMUTH"])
        pol_col = self._pick_exact_column(cols, ["POLARISATION", "POLARIZATION", "POL"]) or self._pick_contains_column(cols, ["POL"])
        if not site_col or not az_col:
            return

        by_site: Dict[str, Dict[float, Dict[str, object]]] = {}
        for _, row in device_df.iterrows():
            site_id = str(row.get(site_col, "")).strip()
            azimuth = _safe_float(row.get(az_col))
            if not site_id or azimuth is None:
                continue
            key = round(float(azimuth) % 360.0, 1)
            entry = by_site.setdefault(site_id, {}).setdefault(key, {"bearing_deg": key, "count": 0, "pols": set()})
            entry["count"] = int(entry.get("count", 0)) + 1
            pol = str(row.get(pol_col, "")).strip().upper() if pol_col else ""
            if pol and isinstance(entry.get("pols"), set):
                entry["pols"].add(pol)  # type: ignore[index]

        for site_id, buckets in by_site.items():
            rows: List[Dict[str, object]] = []
            for _, meta in buckets.items():
                pols = meta.get("pols")
                pol_text = ",".join(sorted(list(pols))) if isinstance(pols, set) else ""
                rows.append(
                    {
                        "bearing_deg": float(meta.get("bearing_deg", 0.0)),
                        "count": int(meta.get("count", 0)),
                        "pol": pol_text,
                    }
                )
            rows.sort(key=lambda r: (-int(r.get("count", 0)), float(r.get("bearing_deg", 0.0))))
            self._antenna_azimuth_by_site[site_id] = rows

    def _merge_link_fact_with_licences(self, link_fact_df: pd.DataFrame, link_lic_df: pd.DataFrame) -> pd.DataFrame:
        if link_fact_df.empty:
            return link_fact_df
        out = link_fact_df.copy()
        if "confidence" not in out.columns:
            if "mapping_confidence_score" in out.columns:
                out["confidence"] = out["mapping_confidence_score"].map(_confidence_bucket_from_score)
            else:
                out["confidence"] = "medium"
        if "licence_no" not in out.columns:
            out["licence_no"] = ""

        if link_lic_df.empty or "link_fact_id" not in out.columns:
            return out
        if "link_fact_id" not in link_lic_df.columns or "licence_no" not in link_lic_df.columns:
            return out

        grouped = (
            link_lic_df[["link_fact_id", "licence_no"]]
            .copy()
            .fillna("")
            .groupby("link_fact_id")["licence_no"]
            .apply(lambda s: ",".join(sorted(set([str(x).strip() for x in s.tolist() if str(x).strip()]))))
            .reset_index()
            .rename(columns={"licence_no": "licence_no_joined"})
        )
        out = out.merge(grouped, how="left", on="link_fact_id")
        joined = out["licence_no_joined"].fillna("").astype(str)
        base = out["licence_no"].fillna("").astype(str)
        out["licence_no"] = joined.where(joined.str.strip().ne(""), base)
        out.drop(columns=["licence_no_joined"], inplace=True)
        return out

    # Backward-compatible alias for prior typo usage.
    def merge_link_fact_with_licaences(self, link_fact_df: pd.DataFrame, link_lic_df: pd.DataFrame) -> pd.DataFrame:
        return self._merge_link_fact_with_licences(link_fact_df, link_lic_df)

    def _push_map_data(self, fit_all: bool) -> None:
        if self._filtered_df.empty:
            rows: List[Dict[str, object]] = []
        else:
            lat_col, lon_col = self._guess_lat_lon_cols(self._filtered_df)
            if not lat_col or not lon_col:
                self.status_label.setText("Missing latitude/longitude columns in site data.")
                rows = []
            else:
                lat_vals = pd.to_numeric(self._filtered_df[lat_col], errors="coerce")
                lon_vals = pd.to_numeric(self._filtered_df[lon_col], errors="coerce")
                valid = lat_vals.notna() & lon_vals.notna()
                sub = self._filtered_df.loc[valid].copy()
                rows = []
                for idx, row in sub.iterrows():
                    site_id = str(row.get("SITE_ID", "")).strip()
                    intel = self._site_intel_by_site.get(site_id, {})
                    rows.append(
                        {
                            "site_id": site_id,
                            "name": str(row.get("NAME", "")),
                            "state": str(row.get("STATE", "")),
                            "postcode": str(row.get("POSTCODE", "")),
                            "client_no": self._site_client_no_by_site.get(site_id, ""),
                            "client_name": self._site_client_name_by_site.get(site_id, ""),
                            "usage_family": self._site_usage_family_by_site.get(site_id, ""),
                            "usage_class": self._site_usage_class_by_site.get(site_id, ""),
                            "active_link_degree": intel.get("active_link_degree", ""),
                            "congestion_risk": str(intel.get("congestion_risk", "") or ""),
                            "antenna_count": intel.get("antenna_count", ""),
                            "lat": float(lat_vals.loc[idx]),
                            "lon": float(lon_vals.loc[idx]),
                        }
                    )

        visible_site_ids = [str(r.get("site_id", "")).strip() for r in rows if str(r.get("site_id", "")).strip()]
        if self._selected_site_id not in visible_site_ids:
            self._selected_site_id = visible_site_ids[0] if visible_site_ids else ""

        site_lookup = self._build_site_coord_lookup()
        links: List[Dict[str, object]] = []
        if not self._filtered_links_df.empty:
            for _, row in self._filtered_links_df.iterrows():
                site_a = str(row.get("site_a_id", "")).strip()
                site_b = str(row.get("site_b_id", "")).strip()
                if not site_a or not site_b:
                    continue
                a = site_lookup.get(site_a)
                b = site_lookup.get(site_b)
                if not a or not b:
                    continue
                links.append(
                    {
                        "link_fact_id": str(row.get("link_fact_id", "")),
                        "licence_no": str(row.get("licence_no", "")),
                        "site_a_id": site_a,
                        "site_b_id": site_b,
                        "confidence": str(row.get("confidence", "")),
                        "mapping_status": str(row.get("mapping_status", "")),
                        "renewal_risk": str(row.get("renewal_risk", "")),
                        "mw_band_class": str(row.get("mw_band_class", "")),
                        "inferred_client_no": str(row.get("inferred_client_no", "")),
                        "inferred_client_name": str(row.get("inferred_client_name", "")),
                        "bearing_ab_deg": row.get("bearing_ab_deg", ""),
                        "bearing_ba_deg": row.get("bearing_ba_deg", ""),
                        "lat1": float(a["lat"]),  # type: ignore[arg-type]
                        "lon1": float(a["lon"]),  # type: ignore[arg-type]
                        "lat2": float(b["lat"]),  # type: ignore[arg-type]
                        "lon2": float(b["lon"]),  # type: ignore[arg-type]
                    }
                )
        self.map_canvas.set_map_data(
            rows,
            links,
            label_mode=self._label_mode(),
            show_sites=self.show_sites_checkbox.isChecked(),
            show_links=self.show_links_checkbox.isChecked(),
            site_color_mode=self.site_color_mode.currentText(),
            link_color_mode=self.link_color_mode.currentText(),
            selected_site_id=self._selected_site_id,
            fit_all=bool(fit_all),
        )
        self._update_selected_site_panel(rows, links)

    def _update_selected_site_panel(self, rows: List[Dict[str, object]], links: List[Dict[str, object]]) -> None:
        site_id = self._selected_site_id
        if not site_id:
            self.selected_site_title_label.setText("Selected Site")
            self.selected_site_meta_label.setText("No site selected.")
            self.site_diagram.clear()
            return

        row = next((r for r in rows if str(r.get("site_id", "")).strip() == site_id), None)
        if row is None:
            self.selected_site_title_label.setText("Selected Site")
            self.selected_site_meta_label.setText(f"SITE_ID: {site_id}")
            self.site_diagram.clear()
            return

        site_name = str(row.get("name", "") or site_id)
        self.selected_site_title_label.setText(f"{site_name} ({site_id})")
        meta_lines = [
            f"Client: {row.get('client_name', '-') or '-'}",
            f"Usage: {row.get('usage_family', '-') or '-'} / {row.get('usage_class', '-') or '-'}",
            f"State/Postcode: {row.get('state', '-') or '-'} / {row.get('postcode', '-') or '-'}",
            f"Link degree: {row.get('active_link_degree', '-') or '-'} | Congestion: {row.get('congestion_risk', '-') or '-'}",
            f"Antenna count: {row.get('antenna_count', '-') or '-'}",
        ]
        self.selected_site_meta_label.setText("\n".join(meta_lines))

        link_vectors: List[Dict[str, object]] = []
        for link in links:
            site_a = str(link.get("site_a_id", "")).strip()
            site_b = str(link.get("site_b_id", "")).strip()
            if site_id not in {site_a, site_b}:
                continue
            if site_id == site_a:
                bearing = _safe_float(link.get("bearing_ab_deg"))
                if bearing is None:
                    lat1 = _safe_float(link.get("lat1"))
                    lon1 = _safe_float(link.get("lon1"))
                    lat2 = _safe_float(link.get("lat2"))
                    lon2 = _safe_float(link.get("lon2"))
                    if None not in {lat1, lon1, lat2, lon2}:
                        bearing = _bearing_from_points(float(lat1), float(lon1), float(lat2), float(lon2))
            else:
                bearing = _safe_float(link.get("bearing_ba_deg"))
                if bearing is None:
                    lat1 = _safe_float(link.get("lat2"))
                    lon1 = _safe_float(link.get("lon2"))
                    lat2 = _safe_float(link.get("lat1"))
                    lon2 = _safe_float(link.get("lon1"))
                    if None not in {lat1, lon1, lat2, lon2}:
                        bearing = _bearing_from_points(float(lat1), float(lon1), float(lat2), float(lon2))
            if bearing is None:
                continue
            link_vectors.append(
                {
                    "bearing_deg": round(float(bearing), 2),
                    "color": self.map_canvas.color_for_link_row(link).name(),
                }
            )

        antennas = []
        for ant in self._antenna_azimuth_by_site.get(site_id, [])[:24]:
            pol = str(ant.get("pol", "")).upper()
            if "H" in pol and "V" in pol:
                color = "#6f42c1"
            elif "H" in pol:
                color = "#1f77b4"
            elif "V" in pol:
                color = "#ff7f0e"
            else:
                color = "#6f42c1"
            antennas.append(
                {
                    "bearing_deg": ant.get("bearing_deg", ""),
                    "count": ant.get("count", 0),
                    "color": color,
                }
            )

        self.site_diagram.set_payload(site_name=site_name, links=link_vectors, antennas=antennas)

    def refresh(self, silent: bool = False) -> None:
        settings = self._get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        prefix = _validate_identifier(settings["db_table_prefix"], "db_table_prefix")
        table_name = f"{prefix}_site"
        site_clients_table = f"{prefix}_site_clients"
        clients_table = f"{prefix}_clients"
        device_details_table = f"{prefix}_device_details"
        try:
            self._raw_df = load_table_from_sqlite(sqlite_path, table_name, self.limit_input.value())

            try:
                link_fact_df = load_table_from_sqlite(sqlite_path, OPS_LINK_FACT_TABLE, 0)
            except Exception:
                link_fact_df = pd.DataFrame()
            try:
                link_lic_df = load_table_from_sqlite(sqlite_path, OPS_LINK_LICENCE_TABLE, 0)
            except Exception:
                link_lic_df = pd.DataFrame()
            if not link_fact_df.empty:
                self._links_df = self._merge_link_fact_with_licences(link_fact_df, link_lic_df)
            else:
                try:
                    self._links_df = load_table_from_sqlite(sqlite_path, OPS_LINK_INFERRED_TABLE, 0)
                except Exception:
                    self._links_df = pd.DataFrame()

            try:
                site_clients_df = load_table_from_sqlite(sqlite_path, site_clients_table, 0)
            except Exception:
                site_clients_df = pd.DataFrame()
            try:
                clients_df = load_table_from_sqlite(sqlite_path, clients_table, 0)
            except Exception:
                clients_df = pd.DataFrame()
            try:
                site_intel_df = load_table_from_sqlite(sqlite_path, OPS_SITE_INTEL_TABLE, 0)
            except Exception:
                site_intel_df = pd.DataFrame()
            try:
                radio_class_df = load_table_from_sqlite(sqlite_path, OPS_RADIO_CLASS_TABLE, 0)
            except Exception:
                radio_class_df = pd.DataFrame()
            try:
                device_details_df = load_table_from_sqlite(sqlite_path, device_details_table, 0)
            except Exception:
                device_details_df = pd.DataFrame()

            self._rebuild_site_client_maps(site_clients_df, clients_df)
            self._rebuild_site_intel_maps(site_intel_df)
            self._rebuild_site_usage_maps(radio_class_df)
            self._rebuild_antenna_azimuth_map(device_details_df)
            self._refresh_dynamic_filters()
            self.apply_filters(fit_all=True)
            self.status_label.setText(
                f"Loaded {len(self._raw_df)} sites | {len(self._links_df)} links | "
                f"{len(self._antenna_azimuth_by_site)} sites with antenna azimuths"
            )
        except Exception as exc:
            self._raw_df = pd.DataFrame()
            self._filtered_df = pd.DataFrame()
            self._links_df = pd.DataFrame()
            self._filtered_links_df = pd.DataFrame()
            self._site_client_no_by_site = {}
            self._site_client_name_by_site = {}
            self._site_intel_by_site = {}
            self._site_usage_family_by_site = {}
            self._site_usage_class_by_site = {}
            self._antenna_azimuth_by_site = {}
            self._selected_site_id = ""
            self._push_map_data(fit_all=True)
            self.status_label.setText("Failed to load local map data.")
            if not silent:
                QtWidgets.QMessageBox.warning(self, "Local Map Load Failed", str(exc))

    def apply_filters(self, fit_all: bool = False) -> None:
        if self._raw_df.empty:
            self._filtered_df = self._raw_df
            self._filtered_links_df = pd.DataFrame()
            self._push_map_data(fit_all=fit_all)
            return

        df = self._raw_df
        site_id_token = self.site_id_filter.text().strip().lower()
        name_token = self.name_filter.text().strip().lower()
        post_token = self.postcode_filter.text().strip().lower()
        client_token = self.client_filter.text().strip().lower()
        state_token = self.state_filter.currentText().strip().upper()
        usage_token = self.site_usage_filter.currentText().strip().lower()
        congestion_token = self.site_congestion_filter.currentText().strip().lower()

        if site_id_token and "SITE_ID" in df.columns:
            vals = df["SITE_ID"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(site_id_token, regex=False)]
        if name_token and "NAME" in df.columns:
            vals = df["NAME"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(name_token, regex=False)]
        if post_token and "POSTCODE" in df.columns:
            vals = df["POSTCODE"].fillna("").astype(str).str.lower()
            df = df[vals.str.contains(post_token, regex=False)]
        if state_token and state_token != "ALL" and "STATE" in df.columns:
            vals = df["STATE"].fillna("").astype(str).str.upper().str.strip()
            df = df[vals.eq(state_token)]
        if client_token:
            if "SITE_ID" not in df.columns:
                df = df.iloc[0:0]
            else:
                site_keys = df["SITE_ID"].fillna("").astype(str).str.strip()
                client_no_vals = site_keys.map(lambda site_id: self._site_client_no_by_site.get(site_id, ""))
                client_name_vals = site_keys.map(lambda site_id: self._site_client_name_by_site.get(site_id, ""))
                mask = (
                    client_no_vals.astype(str).str.lower().str.contains(client_token, regex=False)
                    | client_name_vals.astype(str).str.lower().str.contains(client_token, regex=False)
                )
                df = df[mask]
        if usage_token and usage_token != "all":
            if "SITE_ID" in df.columns:
                site_keys = df["SITE_ID"].fillna("").astype(str).str.strip()
                usage_vals = site_keys.map(lambda sid: self._site_usage_family_by_site.get(sid, "unknown")).astype(str).str.lower()
                df = df[usage_vals.eq(usage_token)]
            else:
                df = df.iloc[0:0]
        if congestion_token and congestion_token != "all":
            if "SITE_ID" in df.columns:
                site_keys = df["SITE_ID"].fillna("").astype(str).str.strip()
                risk_vals = site_keys.map(
                    lambda sid: str(self._site_intel_by_site.get(sid, {}).get("congestion_risk", "unknown")).lower()
                )
                df = df[risk_vals.eq(congestion_token)]
            else:
                df = df.iloc[0:0]

        self._filtered_df = df.reset_index(drop=True)
        link_df = self._links_df
        if not link_df.empty:
            if "site_count" in link_df.columns:
                link_df = link_df[pd.to_numeric(link_df["site_count"], errors="coerce").eq(2)]
            if "site_a_id" in link_df.columns and "site_b_id" in link_df.columns and "SITE_ID" in self._filtered_df.columns:
                allowed_sites = set(self._filtered_df["SITE_ID"].fillna("").astype(str).str.strip().tolist())
                a_vals = link_df["site_a_id"].fillna("").astype(str).str.strip()
                b_vals = link_df["site_b_id"].fillna("").astype(str).str.strip()
                link_df = link_df[a_vals.isin(allowed_sites) & b_vals.isin(allowed_sites)]
            link_lic_token = self.link_licence_filter.text().strip().lower()
            if link_lic_token and "licence_no" in link_df.columns:
                vals = link_df["licence_no"].fillna("").astype(str).str.lower()
                link_df = link_df[vals.str.contains(link_lic_token, regex=False)]
            if client_token:
                no_vals = (
                    link_df["inferred_client_no"].fillna("").astype(str).str.lower()
                    if "inferred_client_no" in link_df.columns
                    else pd.Series([""] * len(link_df), index=link_df.index, dtype="object")
                )
                name_vals = (
                    link_df["inferred_client_name"].fillna("").astype(str).str.lower()
                    if "inferred_client_name" in link_df.columns
                    else pd.Series([""] * len(link_df), index=link_df.index, dtype="object")
                )
                link_df = link_df[
                    no_vals.str.contains(client_token, regex=False) | name_vals.str.contains(client_token, regex=False)
                ]
            conf_token = self.link_confidence_filter.currentText().strip().lower()
            if conf_token and conf_token != "all":
                if "confidence" in link_df.columns:
                    vals = link_df["confidence"].fillna("").astype(str).str.lower().str.strip()
                elif "mapping_confidence_score" in link_df.columns:
                    vals = link_df["mapping_confidence_score"].map(_confidence_bucket_from_score).astype(str)
                else:
                    vals = pd.Series([""] * len(link_df), index=link_df.index, dtype="object")
                link_df = link_df[vals.eq(conf_token)]
            band_token = self.link_band_filter.currentText().strip().lower()
            if band_token and band_token != "all" and "mw_band_class" in link_df.columns:
                vals = link_df["mw_band_class"].fillna("").astype(str).str.lower().str.strip()
                link_df = link_df[vals.eq(band_token)]
            risk_token = self.link_risk_filter.currentText().strip().lower()
            if risk_token and risk_token != "all" and "renewal_risk" in link_df.columns:
                vals = link_df["renewal_risk"].fillna("").astype(str).str.lower().str.strip()
                link_df = link_df[vals.eq(risk_token)]
            mapping_token = self.link_mapping_filter.currentText().strip().lower()
            if mapping_token and mapping_token != "all" and "mapping_status" in link_df.columns:
                vals = link_df["mapping_status"].fillna("").astype(str).str.lower().str.strip()
                link_df = link_df[vals.eq(mapping_token)]
            self._filtered_links_df = link_df.reset_index(drop=True)
        else:
            self._filtered_links_df = pd.DataFrame()
        self.status_label.setText(
            f"Showing {len(self._filtered_df)} of {len(self._raw_df)} sites | "
            f"{len(self._filtered_links_df)} links | selected site: {self._selected_site_id or '-'}"
        )
        self._push_map_data(fit_all=fit_all)
