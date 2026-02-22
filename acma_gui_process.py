#!/usr/bin/env python3
from __future__ import annotations

import json
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Optional

from qt_compat import QT_SIGNAL, QtCore, QtWidgets

from acma_backend import (
    DEFAULT_URL,
    PipelineSettings,
    _validate_identifier,
    run_extract_pipeline,
    save_subset_to_sqlite,
)
from acma_constants import AUS_STATE_TLAS, DEFAULT_CHUNKSIZE, DEFAULT_IMPORT_STATE, DEFAULT_TABLE_PREFIX

class PipelineWorker(QtCore.QThread):
    progress = QT_SIGNAL(str)
    finished_ok = QT_SIGNAL(object)
    failed = QT_SIGNAL(str)

    def __init__(self, settings: PipelineSettings):
        super().__init__()
        self.settings = settings

    def run(self) -> None:
        try:
            extract_result = run_extract_pipeline(
                url=self.settings.url,
                zip_dir=self.settings.zip_dir,
                state=self.settings.state,
                force_download=self.settings.force_download,
                log=self.progress.emit,
            )
            self.progress.emit("Saving filtered data to SQLite...")
            db_result = save_subset_to_sqlite(
                sqlite_path=self.settings.sqlite_path,
                db_table_prefix=self.settings.db_table_prefix,
                zip_path=extract_result["download"].zip_path,  # type: ignore[index]
                site_ids=extract_result["site_ids"],  # type: ignore[arg-type]
                internal_site_ref_csv=self.settings.internal_site_ref_csv,
                internal_link_ref_csv=self.settings.internal_link_ref_csv,
                chunksize=DEFAULT_CHUNKSIZE,
                log=self.progress.emit,
            )

            metadata_path = Path(extract_result["metadata_path"])  # type: ignore[arg-type]
            if metadata_path.exists():
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                metadata["tables"] = db_result.get("table_filter_stats", {})
                metadata.setdefault("sqlite", {})
                metadata["sqlite"]["path"] = db_result.get("sqlite_path")
                metadata["sqlite"]["table_prefix"] = db_result.get("table_prefix")
                metadata["sqlite"]["rows_by_table"] = db_result.get("rows_by_table")
                metadata["sqlite"]["related_stats"] = db_result.get("related_stats")
                metadata["sqlite"]["ops_stats"] = db_result.get("ops_stats")
                metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            self.finished_ok.emit({"extract": extract_result, "db": db_result})
        except Exception as exc:
            self.failed.emit(f"{exc}\n\n{traceback.format_exc()}")


class ProcessTab(QtWidgets.QWidget):
    process_started = QT_SIGNAL()
    process_completed = QT_SIGNAL()
    process_finished = QT_SIGNAL()

    def __init__(
        self,
        *,
        defaults: Dict[str, object],
        on_log: Optional[Callable[[str], None]] = None,
    ):
        super().__init__()
        self._on_log = on_log
        self._worker: Optional[PipelineWorker] = None
        self._last_stats: Dict[str, int] = {}
        self._log_write_error_reported = False
        self._db_table_prefix = _validate_identifier(
            str(defaults.get("db_table_prefix", DEFAULT_TABLE_PREFIX)) or DEFAULT_TABLE_PREFIX,
            "db_table_prefix",
        )

        self.url_input = QtWidgets.QLineEdit(str(defaults.get("url", DEFAULT_URL)))
        self.zip_dir_input = QtWidgets.QLineEdit(str(defaults.get("zip_dir", "./acma_subset/raw")))
        self.zip_dir_browse = QtWidgets.QPushButton("Browse...")
        self.zip_dir_browse.clicked.connect(self._browse_zip_dir)
        self.zip_dir_row = QtWidgets.QWidget()
        self.zip_dir_row_layout = QtWidgets.QHBoxLayout(self.zip_dir_row)
        self.zip_dir_row_layout.setContentsMargins(0, 0, 0, 0)
        self.zip_dir_row_layout.addWidget(self.zip_dir_input, 1)
        self.zip_dir_row_layout.addWidget(self.zip_dir_browse)

        self.state_input = QtWidgets.QComboBox()
        self.state_input.addItems(AUS_STATE_TLAS)
        self.state_input.setCurrentText(DEFAULT_IMPORT_STATE)
        self.force_checkbox = QtWidgets.QCheckBox("Force download")
        self.force_checkbox.setChecked(bool(defaults.get("force_download", False)))

        self.sqlite_dir_input = QtWidgets.QLineEdit(str(defaults.get("sqlite_dir", "./acma_subset")))
        self.sqlite_dir_browse = QtWidgets.QPushButton("Browse...")
        self.sqlite_dir_browse.clicked.connect(self._browse_sqlite_dir)
        self.sqlite_dir_row = QtWidgets.QWidget()
        self.sqlite_dir_row_layout = QtWidgets.QHBoxLayout(self.sqlite_dir_row)
        self.sqlite_dir_row_layout.setContentsMargins(0, 0, 0, 0)
        self.sqlite_dir_row_layout.addWidget(self.sqlite_dir_input, 1)
        self.sqlite_dir_row_layout.addWidget(self.sqlite_dir_browse)

        self.internal_site_ref_input = QtWidgets.QLineEdit(str(defaults.get("internal_site_ref_csv", "")))
        self.internal_site_ref_browse = QtWidgets.QPushButton("Browse...")
        self.internal_site_ref_browse.clicked.connect(self._browse_internal_site_ref)
        self.internal_site_ref_row = QtWidgets.QWidget()
        self.internal_site_ref_row_layout = QtWidgets.QHBoxLayout(self.internal_site_ref_row)
        self.internal_site_ref_row_layout.setContentsMargins(0, 0, 0, 0)
        self.internal_site_ref_row_layout.addWidget(self.internal_site_ref_input, 1)
        self.internal_site_ref_row_layout.addWidget(self.internal_site_ref_browse)

        self.internal_link_ref_input = QtWidgets.QLineEdit(str(defaults.get("internal_link_ref_csv", "")))
        self.internal_link_ref_browse = QtWidgets.QPushButton("Browse...")
        self.internal_link_ref_browse.clicked.connect(self._browse_internal_link_ref)
        self.internal_link_ref_row = QtWidgets.QWidget()
        self.internal_link_ref_row_layout = QtWidgets.QHBoxLayout(self.internal_link_ref_row)
        self.internal_link_ref_row_layout.setContentsMargins(0, 0, 0, 0)
        self.internal_link_ref_row_layout.addWidget(self.internal_link_ref_input, 1)
        self.internal_link_ref_row_layout.addWidget(self.internal_link_ref_browse)

        self.run_button = QtWidgets.QPushButton("Run Download + Filter + Save to DB")
        self.run_button.clicked.connect(self._on_run_clicked)
        self.log_output = QtWidgets.QPlainTextEdit()
        self.log_output.setReadOnly(True)

        self.stats_sites_value = QtWidgets.QLabel("-")
        self.stats_licences_value = QtWidgets.QLabel("-")
        self.stats_clients_value = QtWidgets.QLabel("-")
        self.stats_site_clients_value = QtWidgets.QLabel("-")
        self.stats_tables_value = QtWidgets.QLabel("-")
        self.stats_rows_value = QtWidgets.QLabel("-")

        self.spectra_path_value = QtWidgets.QLabel("-")
        self.spectra_status_value = QtWidgets.QLabel("-")
        self.spectra_checked_value = QtWidgets.QLabel("-")
        self.spectra_generated_value = QtWidgets.QLabel("-")
        self.spectra_last_modified_value = QtWidgets.QLabel("-")
        self.spectra_etag_value = QtWidgets.QLabel("-")
        self.spectra_size_value = QtWidgets.QLabel("-")
        self.spectra_sha_value = QtWidgets.QLabel("-")
        spectra_group = QtWidgets.QGroupBox("Spectra File")
        spectra_grid = QtWidgets.QGridLayout(spectra_group)
        spectra_grid.addWidget(QtWidgets.QLabel("ZIP path"), 0, 0)
        spectra_grid.addWidget(self.spectra_path_value, 0, 1)
        spectra_grid.addWidget(QtWidgets.QLabel("Status"), 1, 0)
        spectra_grid.addWidget(self.spectra_status_value, 1, 1)
        spectra_grid.addWidget(QtWidgets.QLabel("Checked"), 2, 0)
        spectra_grid.addWidget(self.spectra_checked_value, 2, 1)
        spectra_grid.addWidget(QtWidgets.QLabel("Imported (generated)"), 3, 0)
        spectra_grid.addWidget(self.spectra_generated_value, 3, 1)
        spectra_grid.addWidget(QtWidgets.QLabel("Remote last-modified"), 4, 0)
        spectra_grid.addWidget(self.spectra_last_modified_value, 4, 1)
        spectra_grid.addWidget(QtWidgets.QLabel("Remote ETag"), 5, 0)
        spectra_grid.addWidget(self.spectra_etag_value, 5, 1)
        spectra_grid.addWidget(QtWidgets.QLabel("ZIP size"), 6, 0)
        spectra_grid.addWidget(self.spectra_size_value, 6, 1)
        spectra_grid.addWidget(QtWidgets.QLabel("ZIP sha256"), 7, 0)
        spectra_grid.addWidget(self.spectra_sha_value, 7, 1)

        stats_group = QtWidgets.QGroupBox("Import Stats")
        stats_grid = QtWidgets.QGridLayout(stats_group)
        stats_grid.addWidget(QtWidgets.QLabel("Sites imported"), 0, 0)
        stats_grid.addWidget(self.stats_sites_value, 0, 1)
        stats_grid.addWidget(QtWidgets.QLabel("Licences imported"), 1, 0)
        stats_grid.addWidget(self.stats_licences_value, 1, 1)
        stats_grid.addWidget(QtWidgets.QLabel("Clients imported"), 2, 0)
        stats_grid.addWidget(self.stats_clients_value, 2, 1)
        stats_grid.addWidget(QtWidgets.QLabel("Site-client links"), 3, 0)
        stats_grid.addWidget(self.stats_site_clients_value, 3, 1)
        stats_grid.addWidget(QtWidgets.QLabel("Tables imported"), 4, 0)
        stats_grid.addWidget(self.stats_tables_value, 4, 1)
        stats_grid.addWidget(QtWidgets.QLabel("Rows imported (total)"), 5, 0)
        stats_grid.addWidget(self.stats_rows_value, 5, 1)

        form = QtWidgets.QFormLayout()
        form.addRow("ACMA ZIP URL", self.url_input)
        form.addRow("ZIP directory", self.zip_dir_row)
        form.addRow("SQLite directory", self.sqlite_dir_row)
        form.addRow("Internal site refs CSV", self.internal_site_ref_row)
        form.addRow("Internal link refs CSV", self.internal_link_ref_row)
        form.addRow("State", self.state_input)
        form.addRow("", self.force_checkbox)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.run_button)
        layout.addWidget(spectra_group)
        layout.addWidget(stats_group)
        layout.addWidget(self.log_output, 1)
        self._set_stats_placeholders()
        self._set_spectra_placeholders()

    def _set_stats_placeholders(self) -> None:
        self.stats_sites_value.setText("-")
        self.stats_licences_value.setText("-")
        self.stats_clients_value.setText("-")
        self.stats_site_clients_value.setText("-")
        self.stats_tables_value.setText("-")
        self.stats_rows_value.setText("-")

    def _set_spectra_placeholders(self) -> None:
        self.spectra_path_value.setText("-")
        self.spectra_status_value.setText("-")
        self.spectra_checked_value.setText("-")
        self.spectra_generated_value.setText("-")
        self.spectra_last_modified_value.setText("-")
        self.spectra_etag_value.setText("-")
        self.spectra_size_value.setText("-")
        self.spectra_sha_value.setText("-")

    def _browse_zip_dir(self) -> None:
        selected = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Select ZIP Directory",
            self.zip_dir_input.text().strip() or ".",
        )
        if selected:
            self.zip_dir_input.setText(selected)

    def _browse_sqlite_dir(self) -> None:
        selected = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Select SQLite Directory",
            self.sqlite_dir_input.text().strip() or ".",
        )
        if selected:
            self.sqlite_dir_input.setText(selected)

    def _browse_internal_site_ref(self) -> None:
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Internal Site References CSV",
            self.internal_site_ref_input.text().strip() or ".",
            "CSV files (*.csv);;All files (*.*)",
        )
        if selected:
            self.internal_site_ref_input.setText(selected)

    def _browse_internal_link_ref(self) -> None:
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Internal Link References CSV",
            self.internal_link_ref_input.text().strip() or ".",
            "CSV files (*.csv);;All files (*.*)",
        )
        if selected:
            self.internal_link_ref_input.setText(selected)

    def _format_bytes(self, n: object) -> str:
        try:
            size = int(n)  # type: ignore[arg-type]
        except Exception:
            return "-"
        units = ["B", "KB", "MB", "GB"]
        idx = 0
        value = float(size)
        while value >= 1024 and idx < len(units) - 1:
            value /= 1024.0
            idx += 1
        return f"{value:.2f} {units[idx]}"

    def _update_spectra_details(self, extract: Dict[str, object]) -> None:
        dl = extract.get("download")
        freshness = extract.get("download_freshness", {})
        if not isinstance(freshness, dict):
            freshness = {}
        if dl is None:
            self._set_spectra_placeholders()
            return
        downloaded = bool(getattr(dl, "downloaded", False))
        freshness_reason = str(freshness.get("reason") or "")
        is_current = freshness.get("is_current")
        if downloaded:
            status = "Downloaded new ZIP"
        elif is_current is True:
            status = "Current (reused local ZIP)"
        elif freshness_reason == "remote_changed":
            status = "Remote changed (reused local ZIP)"
        elif freshness_reason == "remote_unreachable":
            status = "Could not verify remote (reused local ZIP)"
        else:
            status = "Reused local ZIP"

        self.spectra_path_value.setText(str(getattr(dl, "zip_path", "-")))
        self.spectra_status_value.setText(status)
        self.spectra_checked_value.setText(str(freshness.get("checked_at_utc") or "-"))
        self.spectra_generated_value.setText(str(extract.get("generated_at_utc") or "-"))
        self.spectra_last_modified_value.setText(str(freshness.get("remote_last_modified") or "-"))
        self.spectra_etag_value.setText(str(freshness.get("remote_etag") or "-"))
        self.spectra_size_value.setText(self._format_bytes(getattr(dl, "bytes", None)))
        self.spectra_sha_value.setText(str(getattr(dl, "sha256", "-")))

    def _safe_int(self, value: object) -> int:
        try:
            return int(value)  # type: ignore[arg-type]
        except Exception:
            return 0

    def _update_stats(self, extract: Dict[str, object], db: Dict[str, object], prefix: str) -> None:
        rows_by_table = db.get("rows_by_table", {})
        if not isinstance(rows_by_table, dict):
            rows_by_table = {}

        site_ids_obj = extract.get("site_ids", [])
        sites_matched = len(site_ids_obj) if hasattr(site_ids_obj, "__len__") else 0
        related_stats = db.get("related_stats", {})
        if not isinstance(related_stats, dict):
            related_stats = {}

        sites_count = self._safe_int(rows_by_table.get(f"{prefix}_site", sites_matched))
        licences_count = self._safe_int(rows_by_table.get(f"{prefix}_licence", related_stats.get("licences", 0)))
        clients_count = self._safe_int(rows_by_table.get(f"{prefix}_clients", related_stats.get("clients", 0)))
        site_clients_count = self._safe_int(rows_by_table.get(f"{prefix}_site_clients", related_stats.get("site_clients", 0)))
        tables_count = len(rows_by_table)
        total_rows = sum(self._safe_int(v) for v in rows_by_table.values())

        self._last_stats = {
            "sites": sites_count,
            "licences": licences_count,
            "clients": clients_count,
            "site_clients": site_clients_count,
            "tables": tables_count,
            "rows_total": total_rows,
        }
        self.stats_sites_value.setText(str(sites_count))
        self.stats_licences_value.setText(str(licences_count))
        self.stats_clients_value.setText(str(clients_count))
        self.stats_site_clients_value.setText(str(site_clients_count))
        self.stats_tables_value.setText(str(tables_count))
        self.stats_rows_value.setText(str(total_rows))

    def get_db_settings(self) -> Dict[str, str]:
        sqlite_dir = Path(self.sqlite_dir_input.text().strip() or "./acma_subset")
        sqlite_path = sqlite_dir / "acma.sqlite"
        return {
            "sqlite_path": str(sqlite_path),
            "db_table_prefix": self._db_table_prefix,
        }

    def _program_log_path(self) -> Path:
        sqlite_dir = Path(self.sqlite_dir_input.text().strip() or "./acma_subset")
        return sqlite_dir / "acma_program.log"

    def _timestamp(self) -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def append_log(self, message: str, *, level: str = "INFO", source: str = "APP") -> None:
        text = str(message)
        lines = text.splitlines() if "\n" in text else [text]
        if not lines:
            lines = [""]
        for line in lines:
            stamped = f"{self._timestamp()} [{level}] [{source}] {line}"
            self.log_output.appendPlainText(stamped)
            if self._on_log:
                self._on_log(stamped)
            try:
                log_path = self._program_log_path()
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as fh:
                    fh.write(stamped + "\n")
            except Exception as exc:
                if not self._log_write_error_reported:
                    self._log_write_error_reported = True
                    self.log_output.appendPlainText(
                        f"{self._timestamp()} [WARNING] [LOG] Failed to write program log file: {exc}"
                    )

    def log_event(self, message: str, *, level: str = "INFO", source: str = "APP") -> None:
        self.append_log(message, level=level, source=source)

    def _on_run_clicked(self) -> None:
        try:
            zip_dir = Path(self.zip_dir_input.text().strip() or "./acma_subset/raw")
            sqlite_dir = Path(self.sqlite_dir_input.text().strip() or "./acma_subset")
            settings = PipelineSettings(
                url=self.url_input.text().strip() or DEFAULT_URL,
                zip_dir=zip_dir,
                state=self.state_input.currentText().strip() or DEFAULT_IMPORT_STATE,
                force_download=self.force_checkbox.isChecked(),
                sqlite_path=sqlite_dir / "acma.sqlite",
                db_table_prefix=self._db_table_prefix,
                internal_site_ref_csv=(
                    Path(self.internal_site_ref_input.text().strip()).expanduser()
                    if self.internal_site_ref_input.text().strip()
                    else None
                ),
                internal_link_ref_csv=(
                    Path(self.internal_link_ref_input.text().strip()).expanduser()
                    if self.internal_link_ref_input.text().strip()
                    else None
                ),
            )
            if not str(settings.zip_dir).strip():
                raise ValueError("ZIP directory is required.")
            if not str(sqlite_dir).strip():
                raise ValueError("SQLite directory is required.")
            if settings.internal_site_ref_csv is not None and not settings.internal_site_ref_csv.exists():
                raise ValueError(f"Internal site refs CSV not found: {settings.internal_site_ref_csv}")
            if settings.internal_link_ref_csv is not None and not settings.internal_link_ref_csv.exists():
                raise ValueError(f"Internal link refs CSV not found: {settings.internal_link_ref_csv}")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Invalid Input", str(exc))
            return

        self.run_button.setEnabled(False)
        self.log_output.clear()
        self._set_stats_placeholders()
        self._set_spectra_placeholders()
        self.append_log("Starting manual pipeline...", source="PIPELINE")
        self.append_log(
            f"Program log file: {self._program_log_path()}",
            source="LOG",
        )
        self.process_started.emit()

        self._worker = PipelineWorker(settings)
        self._worker.progress.connect(self.append_log)
        self._worker.finished_ok.connect(self._on_worker_ok)
        self._worker.failed.connect(self._on_worker_failed)
        self._worker.start()

    def _on_worker_ok(self, payload: Dict[str, object]) -> None:
        self.run_button.setEnabled(True)
        extract = payload["extract"]  # type: ignore[index]
        db = payload["db"]  # type: ignore[index]
        prefix = self._db_table_prefix
        self._update_spectra_details(extract)
        self._update_stats(extract, db, prefix)
        self.append_log("Pipeline completed.", source="PIPELINE")
        self.append_log(f"SQLite DB: {db['sqlite_path']}", source="PIPELINE")  # type: ignore[index]
        self.append_log(f"Sites matched: {len(extract['site_ids'])}", source="PIPELINE")  # type: ignore[index]
        self.append_log(f"DB tables saved: {len(db['rows_by_table'])}", source="PIPELINE")  # type: ignore[index]
        ops_stats = db.get("ops_stats", {})
        if isinstance(ops_stats, dict) and ops_stats:
            self.append_log(
                "Ops enrichment: "
                + ", ".join(f"{k}={v}" for k, v in sorted(ops_stats.items())),
                source="PIPELINE",
            )
        self.append_log(f"Metadata: {extract['metadata_path']}", source="PIPELINE")  # type: ignore[index]
        self.process_completed.emit()
        self.process_finished.emit()

    def _on_worker_failed(self, details: str) -> None:
        self.run_button.setEnabled(True)
        self.append_log("Pipeline failed.", level="ERROR", source="PIPELINE")
        self.append_log(details, level="ERROR", source="PIPELINE")
        self.process_finished.emit()
        QtWidgets.QMessageBox.critical(self, "Pipeline Failed", details)
