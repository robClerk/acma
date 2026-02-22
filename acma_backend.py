#!/usr/bin/env python3
from __future__ import annotations

import json
import math
import re
import sqlite3
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

import pandas as pd
import requests

from acma_constants import (
    APP_DATA_COMPAT_VERSION,
    APP_VERSION,
    DEFAULT_CHUNKSIZE,
    DEFAULT_TABLE_PREFIX,
    OPS_SITE_REF_TABLE,
    OPS_LINK_REF_TABLE,
    OPS_SITE_RECON_TABLE,
    OPS_LINK_INFERRED_TABLE,
    OPS_LICENCE_STATUS_TABLE,
    OPS_DEVICE_STATUS_TABLE,
    OPS_RADIO_CLASS_TABLE,
    OPS_LINK_FACT_TABLE,
    OPS_LINK_LICENCE_TABLE,
    OPS_SITE_INTEL_TABLE,
    OPS_UNRESOLVED_TABLE,
    OPS_APP_META_TABLE,
)
from acma_radio_classifier import (
    CLASSIFIER_SOURCE,
    CLASSIFIER_VERSION,
    classify_radio_usage,
    infer_mobile_technology_profile,
    normalize_bandwidth_mhz_details,
    normalize_frequency_mhz,
)

from main import (
    _browser_headers,
    CLIENT_NO_CANDIDATES,
    DEFAULT_BBOX,
    DEFAULT_URL,
    LICENCE_NO_CANDIDATES,
    SITE_ID_CANDIDATES,
    _find_csv_members,
    _find_member_by_filename,
    _pick_column,
    _read_csv_header,
    _site_ids_from_site_table,
    download_zip,
)

IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ISO_LIKE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T].*)?$")


@dataclass
class PipelineSettings:
    url: str
    zip_dir: Path
    state: str
    force_download: bool
    sqlite_path: Path
    db_table_prefix: str
    internal_site_ref_csv: Optional[Path] = None
    internal_link_ref_csv: Optional[Path] = None


def _emit(log: Optional[Callable[[str], None]], message: str) -> None:
    if log:
        log(message)


def _validate_identifier(value: str, label: str) -> str:
    if not IDENTIFIER_RE.fullmatch(value):
        raise ValueError(
            f"Invalid {label!r}: {value!r}. Use letters, numbers and underscore only, "
            "starting with a letter or underscore."
        )
    return value.lower()


def _normalize_table_suffix(raw_name: str) -> str:
    suffix = re.sub(r"[^A-Za-z0-9_]+", "_", raw_name.lower()).strip("_")
    if not suffix:
        suffix = "table"
    return suffix


def _zip_meta_path(zip_dir: Path) -> Path:
    return zip_dir / "spectra_rrl.meta.json"


def _read_zip_meta(path: Path) -> Dict[str, object]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        return {}
    return {}


def _head_remote_spectra(url: str) -> Dict[str, object]:
    try:
        r = requests.head(url, headers=_browser_headers(), timeout=30, allow_redirects=True)
        if r.status_code >= 400:
            return {"ok": False, "http_status": r.status_code, "etag": None, "last_modified": None}
        return {
            "ok": True,
            "http_status": r.status_code,
            "etag": r.headers.get("ETag"),
            "last_modified": r.headers.get("Last-Modified"),
        }
    except requests.RequestException as exc:
        return {"ok": False, "http_status": None, "etag": None, "last_modified": None, "error": str(exc)}


def _assess_download_need(
    *,
    url: str,
    zip_dir: Path,
    force_download: bool,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, object]:
    zip_path = zip_dir / "spectra_rrl.zip"
    probe = _head_remote_spectra(url)

    if force_download:
        return {"needs_download": True, "reason": "force_download", "is_current": None, "probe": probe}
    if not zip_path.exists():
        return {"needs_download": True, "reason": "zip_missing", "is_current": False, "probe": probe}

    if not probe.get("ok"):
        _emit(log, "Could not verify remote freshness; reusing local spectra ZIP.")
        return {"needs_download": False, "reason": "remote_unreachable", "is_current": None, "probe": probe}

    remote_etag = str(probe.get("etag") or "").strip()
    remote_last_modified = str(probe.get("last_modified") or "").strip()
    if not remote_etag and not remote_last_modified:
        _emit(log, "Remote freshness headers unavailable; reusing local spectra ZIP.")
        return {"needs_download": False, "reason": "no_remote_fingerprint", "is_current": None, "probe": probe}

    local_meta = _read_zip_meta(_zip_meta_path(zip_dir))
    local_etag = str(local_meta.get("etag") or "").strip()
    local_last_modified = str(local_meta.get("last_modified") or "").strip()
    has_local_fingerprint = bool(local_etag or local_last_modified)
    if not has_local_fingerprint:
        return {"needs_download": True, "reason": "missing_local_fingerprint", "is_current": None, "probe": probe}

    same_etag = bool(remote_etag and local_etag and remote_etag == local_etag)
    same_last_modified = bool(
        remote_last_modified and local_last_modified and remote_last_modified == local_last_modified
    )
    if same_etag or same_last_modified:
        return {"needs_download": False, "reason": "remote_current", "is_current": True, "probe": probe}
    return {"needs_download": True, "reason": "remote_changed", "is_current": False, "probe": probe}


def run_extract_pipeline(
    *,
    url: str,
    zip_dir: Path,
    state: str,
    force_download: bool,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, object]:
    zip_dir = zip_dir.resolve()
    zip_dir.mkdir(parents=True, exist_ok=True)

    _emit(log, "Checking spectra ZIP freshness...")
    freshness = _assess_download_need(url=url, zip_dir=zip_dir, force_download=force_download, log=log)
    needs_download = bool(freshness.get("needs_download"))

    _emit(log, "Downloading or reusing ACMA ZIP...")
    dl = download_zip(url, zip_dir, force=needs_download)

    probe = freshness.get("probe", {})
    if not isinstance(probe, dict):
        probe = {}
    final_etag = probe.get("etag") or dl.etag
    final_last_modified = probe.get("last_modified") or dl.last_modified
    zip_meta = {
        "url": url,
        "etag": final_etag,
        "last_modified": final_last_modified,
        "zip_path": str(dl.zip_path),
        "zip_sha256": dl.sha256,
        "zip_bytes": dl.bytes,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "freshness_reason": freshness.get("reason"),
        "downloaded": dl.downloaded,
    }
    _zip_meta_path(zip_dir).write_text(json.dumps(zip_meta, indent=2), encoding="utf-8")

    state_norm = state.strip().upper()
    tas_clip_bbox = DEFAULT_BBOX if state_norm == "TAS" else None
    _emit(log, "Filtering sites by state...")
    if tas_clip_bbox is not None:
        _emit(log, f"Applying TAS clip bbox (exclude far-south islands): {tas_clip_bbox}")
    with zipfile.ZipFile(dl.zip_path, "r") as z:
        csv_members = _find_csv_members(z)
        if not csv_members:
            raise RuntimeError("No CSV files found in the ZIP.")

        site_candidates = [
            m for m in csv_members if Path(m).name.upper().startswith("SITE") and m.lower().endswith(".csv")
        ]
        if not site_candidates:
            site_candidates = [m for m in csv_members if "SITE" in Path(m).name.upper()]
        if not site_candidates:
            raise RuntimeError("Could not locate SITE CSV in the ZIP.")
        site_member = sorted(site_candidates)[0]

        site_ids, site_stats = _site_ids_from_site_table(
            z=z,
            member=site_member,
            state=state,
            bbox=DEFAULT_BBOX,
            clip_bbox=tas_clip_bbox,
            chunksize=DEFAULT_CHUNKSIZE,
        )
        if not site_ids:
            raise RuntimeError(f"No sites matched state={state!r}.")

    generated_at = datetime.now(timezone.utc).isoformat()
    metadata = {
        "generated_at_utc": generated_at,
        "source": {
            "url": dl.url,
            "zip_path": str(dl.zip_path),
            "downloaded": dl.downloaded,
            "http_status": dl.http_status,
            "etag": dl.etag,
            "last_modified": dl.last_modified,
            "sha256": dl.sha256,
            "bytes": dl.bytes,
        },
        "subset": {
            "state": state_norm,
            "tas_clip_bbox": tas_clip_bbox,
            "site_stats": site_stats,
            "site_ids": len(site_ids),
            "site_member": site_stats.get("site_member"),
            "sample_sites_printed": 0,
        },
        "tables": {},
        "notes": [
            "GUI pipeline run.",
            "All CSV columns were read as strings (dtype=str), low_memory=False.",
            "No intermediate CSV subset files are written; filtered data is saved directly to SQLite.",
        ],
    }
    metadata_path = zip_dir / "metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    return {
        "download": dl,
        "zip_dir": zip_dir,
        "site_ids": site_ids,
        "site_stats": site_stats,
        "metadata_path": metadata_path,
        "generated_at_utc": generated_at,
        "download_freshness": {
            "reason": freshness.get("reason"),
            "is_current": freshness.get("is_current"),
            "needs_download": needs_download,
            "checked_at_utc": zip_meta.get("checked_at_utc"),
            "remote_http_status": probe.get("http_status"),
            "remote_etag": final_etag,
            "remote_last_modified": final_last_modified,
        },
    }


def _drop_existing_prefixed_tables(conn: sqlite3.Connection, prefix: str) -> None:
    pattern = f"{prefix}_*"
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name GLOB ?",
        (pattern,),
    ).fetchall()
    for (name,) in rows:
        conn.execute(f'DROP TABLE IF EXISTS "{name}"')


def _write_filtered_member_to_sqlite(
    z: zipfile.ZipFile,
    member: str,
    conn: sqlite3.Connection,
    table_name: str,
    site_ids: Set[str],
    chunksize: int,
) -> Dict[str, object]:
    header = _read_csv_header(z, member)
    if not header:
        return {"skipped": True, "reason": "empty_header", "rows_scanned": 0, "rows_written": 0}

    site_col = _pick_column(header, SITE_ID_CANDIDATES)
    if site_col is None:
        return {"skipped": True, "reason": "no_site_id_column", "rows_scanned": 0, "rows_written": 0}

    rows_scanned = 0
    rows_written = 0
    wrote_any = False

    with z.open(member, "r") as f:
        for chunk in pd.read_csv(f, chunksize=chunksize, dtype=str, low_memory=False):
            rows_scanned += len(chunk)
            col = chunk[site_col].fillna("").astype(str)
            sub = chunk[col.isin(site_ids)]
            if sub.empty:
                continue
            sub.to_sql(table_name, conn, if_exists="replace" if not wrote_any else "append", index=False)
            wrote_any = True
            rows_written += len(sub)

    if not wrote_any:
        with z.open(member, "r") as f:
            empty = pd.read_csv(f, dtype=str, low_memory=False, nrows=0)
        empty.to_sql(table_name, conn, if_exists="replace", index=False)

    return {
        "skipped": False,
        "site_id_col": site_col,
        "rows_scanned": rows_scanned,
        "rows_written": rows_written,
    }


def _write_df_to_db(df: pd.DataFrame, conn: sqlite3.Connection, table_name: str, chunksize: int) -> int:
    if df.empty:
        df.head(0).to_sql(table_name, conn, if_exists="replace", index=False)
        return 0
    df.to_sql(
        table_name,
        conn,
        if_exists="replace",
        index=False,
        chunksize=chunksize,
    )
    return len(df)


def _collect_related_owner_data(
    zip_path: Path,
    site_ids: Set[str],
    chunksize: int,
) -> Dict[str, object]:
    with zipfile.ZipFile(zip_path, "r") as z:
        csv_members = _find_csv_members(z)
        device_member = _find_member_by_filename(csv_members, "device_details.csv")
        licence_member = _find_member_by_filename(csv_members, "licence.csv")
        client_member = _find_member_by_filename(csv_members, "client.csv")
        if not device_member or not licence_member or not client_member:
            return {
                "licence_df": pd.DataFrame(),
                "client_df": pd.DataFrame(),
                "site_client_df": pd.DataFrame(columns=["SITE_ID", "LICENCE_NO", "CLIENT_NO"]),
                "stats": {"reason": "required tables missing"},
            }

        device_header = _read_csv_header(z, device_member)
        licence_header = _read_csv_header(z, licence_member)
        client_header = _read_csv_header(z, client_member)
        device_site_col = _pick_column(device_header, SITE_ID_CANDIDATES)
        device_licence_col = _pick_column(device_header, LICENCE_NO_CANDIDATES)
        licence_no_col = _pick_column(licence_header, LICENCE_NO_CANDIDATES)
        licence_client_col = _pick_column(licence_header, CLIENT_NO_CANDIDATES)
        client_no_col = _pick_column(client_header, CLIENT_NO_CANDIDATES)
        if not device_site_col or not device_licence_col or not licence_no_col or not licence_client_col or not client_no_col:
            raise RuntimeError("Unable to identify key columns for device/licence/client linking.")

        site_lic_chunks: List[pd.DataFrame] = []
        with z.open(device_member, "r") as f:
            for chunk in pd.read_csv(
                f,
                usecols=[device_site_col, device_licence_col],
                chunksize=chunksize,
                dtype=str,
                low_memory=False,
            ):
                site_vals = chunk[device_site_col].fillna("").astype(str).str.strip()
                licence_vals = chunk[device_licence_col].fillna("").astype(str).str.strip()
                ok = site_vals.isin(site_ids) & site_vals.ne("") & licence_vals.ne("")
                if not ok.any():
                    continue
                sub = pd.DataFrame({"SITE_ID": site_vals[ok], "LICENCE_NO": licence_vals[ok]})
                site_lic_chunks.append(sub)

        if site_lic_chunks:
            site_lic_df = pd.concat(site_lic_chunks, ignore_index=True).drop_duplicates()
        else:
            site_lic_df = pd.DataFrame(columns=["SITE_ID", "LICENCE_NO"])

        licence_nos = set(site_lic_df["LICENCE_NO"].astype(str).tolist())
        licence_frames: List[pd.DataFrame] = []
        client_nos: Set[str] = set()
        with z.open(licence_member, "r") as f:
            for chunk in pd.read_csv(f, chunksize=chunksize, dtype=str, low_memory=False):
                licence_vals = chunk[licence_no_col].fillna("").astype(str).str.strip()
                sub = chunk[licence_vals.isin(licence_nos)]
                if sub.empty:
                    continue
                sub = sub.copy()
                licence_frames.append(sub)
                sub_client_nos = sub[licence_client_col].fillna("").astype(str).str.strip()
                client_nos.update(sub_client_nos[sub_client_nos != ""].tolist())
        licence_df = pd.concat(licence_frames, ignore_index=True).drop_duplicates() if licence_frames else pd.DataFrame()

        client_frames: List[pd.DataFrame] = []
        with z.open(client_member, "r") as f:
            for chunk in pd.read_csv(f, chunksize=chunksize, dtype=str, low_memory=False):
                client_vals = chunk[client_no_col].fillna("").astype(str).str.strip()
                sub = chunk[client_vals.isin(client_nos)]
                if sub.empty:
                    continue
                client_frames.append(sub.copy())
        client_df = pd.concat(client_frames, ignore_index=True).drop_duplicates() if client_frames else pd.DataFrame()

        if site_lic_df.empty:
            site_client_df = pd.DataFrame(columns=["SITE_ID", "LICENCE_NO", "CLIENT_NO"])
        else:
            if licence_df.empty:
                site_client_df = site_lic_df.copy()
                site_client_df["CLIENT_NO"] = ""
            else:
                licence_link = licence_df[[licence_no_col, licence_client_col]].drop_duplicates()
                site_client_df = site_lic_df.merge(
                    licence_link,
                    left_on="LICENCE_NO",
                    right_on=licence_no_col,
                    how="left",
                )
                if licence_no_col != "LICENCE_NO":
                    site_client_df = site_client_df.drop(columns=[licence_no_col])
                site_client_df = site_client_df.rename(columns={licence_client_col: "CLIENT_NO"})
            site_client_df = site_client_df[["SITE_ID", "LICENCE_NO", "CLIENT_NO"]].drop_duplicates()

        return {
            "licence_df": licence_df,
            "client_df": client_df,
            "site_client_df": site_client_df,
            "stats": {
                "site_licence_links": len(site_lic_df),
                "licences": len(licence_df),
                "clients": len(client_df),
                "site_clients": len(site_client_df),
            },
        }


def _write_ops_app_meta(conn: sqlite3.Connection, *, prefix: str) -> None:
    now_utc = datetime.now(timezone.utc).isoformat()
    rows = [
        {"meta_key": "app_version", "meta_value": str(APP_VERSION)},
        {"meta_key": "data_compat_version", "meta_value": str(APP_DATA_COMPAT_VERSION)},
        {"meta_key": "classifier_version", "meta_value": str(CLASSIFIER_VERSION)},
        {"meta_key": "table_prefix", "meta_value": str(prefix)},
        {"meta_key": "updated_at_utc", "meta_value": now_utc},
    ]
    pd.DataFrame(rows, columns=["meta_key", "meta_value"]).to_sql(
        OPS_APP_META_TABLE,
        conn,
        if_exists="replace",
        index=False,
    )


def save_subset_to_sqlite(
    *,
    sqlite_path: Path,
    db_table_prefix: str,
    zip_path: Path,
    site_ids: Set[str],
    internal_site_ref_csv: Optional[Path],
    internal_link_ref_csv: Optional[Path],
    chunksize: int,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, object]:
    db_path = Path(sqlite_path).expanduser().resolve()
    if not db_path.parent.exists():
        db_path.parent.mkdir(parents=True, exist_ok=True)
    prefix = _validate_identifier(db_table_prefix.strip() or "acma", "db_table_prefix")
    _emit(log, f"Opening SQLite database: {db_path}")
    conn = sqlite3.connect(str(db_path))

    table_rows: Dict[str, int] = {}
    table_filter_stats: Dict[str, Dict[str, object]] = {}
    related = {"stats": {"reason": "not_computed"}}
    ops_stats: Dict[str, int] = {}
    try:
        _drop_existing_prefixed_tables(conn, prefix)

        with zipfile.ZipFile(zip_path, "r") as z:
            csv_members = _find_csv_members(z)
            for member in csv_members:
                csv_name = Path(member).name
                table_name = f"{prefix}_{_normalize_table_suffix(Path(member).stem)}"
                _emit(log, f"Filtering and saving {csv_name} -> {table_name}")
                stats = _write_filtered_member_to_sqlite(
                    z=z,
                    member=member,
                    conn=conn,
                    table_name=table_name,
                    site_ids=site_ids,
                    chunksize=chunksize,
                )
                table_filter_stats[csv_name] = stats
                if not stats.get("skipped"):
                    table_rows[table_name] = int(stats.get("rows_written", 0))

        _emit(log, "Building related licence/client tables...")
        related = _collect_related_owner_data(zip_path, site_ids, chunksize)
        licence_df = related["licence_df"]  # type: ignore[assignment]
        client_df = related["client_df"]  # type: ignore[assignment]
        site_client_df = related["site_client_df"]  # type: ignore[assignment]

        table_rows[f"{prefix}_licence"] = _write_df_to_db(licence_df, conn, f"{prefix}_licence", chunksize)
        table_rows[f"{prefix}_clients"] = _write_df_to_db(client_df, conn, f"{prefix}_clients", chunksize)
        table_rows[f"{prefix}_site_clients"] = _write_df_to_db(site_client_df, conn, f"{prefix}_site_clients", chunksize)

        _emit(log, "Building ops enrichment tables...")
        ops_stats = run_ops_enrichment(
            conn,
            prefix=prefix,
            site_ref_csv=internal_site_ref_csv,
            link_ref_csv=internal_link_ref_csv,
            log=log,
        )
        _write_ops_app_meta(conn, prefix=prefix)
        for table_name in [
            OPS_SITE_REF_TABLE,
            OPS_LINK_REF_TABLE,
            OPS_SITE_RECON_TABLE,
            OPS_LINK_INFERRED_TABLE,
            OPS_LICENCE_STATUS_TABLE,
            OPS_DEVICE_STATUS_TABLE,
            OPS_RADIO_CLASS_TABLE,
            OPS_LINK_FACT_TABLE,
            OPS_LINK_LICENCE_TABLE,
            OPS_SITE_INTEL_TABLE,
            OPS_UNRESOLVED_TABLE,
            OPS_APP_META_TABLE,
        ]:
            if _table_exists(conn, table_name):
                count = conn.execute(f'SELECT COUNT(1) FROM "{table_name}"').fetchone()
                table_rows[table_name] = int(count[0] if count else 0)
        conn.commit()
    finally:
        conn.close()

    return {
        "sqlite_path": str(db_path),
        "table_prefix": prefix,
        "rows_by_table": table_rows,
        "table_filter_stats": table_filter_stats,
        "related_stats": related["stats"],
        "ops_stats": ops_stats,
    }


def load_table_from_sqlite(sqlite_path: Path, table_name: str, limit: int) -> pd.DataFrame:
    db_path = Path(sqlite_path).expanduser().resolve()
    if not db_path.exists():
        raise ValueError(f"SQLite DB not found: {db_path}")
    table_name = _validate_identifier(table_name, "table_name")
    sql = f'SELECT * FROM "{table_name}"'
    if limit > 0:
        sql += f" LIMIT {int(limit)}"
    with sqlite3.connect(str(db_path)) as conn:
        df = pd.read_sql_query(sql, conn)
    return df


def list_sqlite_tables(sqlite_path: Path, prefix: Optional[str] = None) -> List[str]:
    db_path = Path(sqlite_path).expanduser().resolve()
    if not db_path.exists():
        return []
    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
    names = [str(r[0]) for r in rows if r and r[0] is not None]
    if prefix:
        return [n for n in names if n.startswith(f"{prefix}_")]
    return names


def check_sqlite_compatibility(sqlite_path: Path, prefix: str) -> Dict[str, object]:
    db_path = Path(sqlite_path).expanduser().resolve()
    out: Dict[str, object] = {
        "compatible": True,
        "errors": [],
        "warnings": [],
        "meta": {},
        "expected_data_compat_version": str(APP_DATA_COMPAT_VERSION),
        "expected_classifier_version": str(CLASSIFIER_VERSION),
        "expected_app_version": str(APP_VERSION),
    }
    if not db_path.exists():
        out["compatible"] = False
        out["errors"] = [f"SQLite file not found: {db_path}"]
        return out

    errors: List[str] = []
    warnings: List[str] = []
    meta: Dict[str, str] = {}
    expected_ops_tables = [
        OPS_SITE_REF_TABLE,
        OPS_LINK_REF_TABLE,
        OPS_SITE_RECON_TABLE,
        OPS_LINK_INFERRED_TABLE,
        OPS_LICENCE_STATUS_TABLE,
        OPS_DEVICE_STATUS_TABLE,
        OPS_RADIO_CLASS_TABLE,
        OPS_LINK_FACT_TABLE,
        OPS_LINK_LICENCE_TABLE,
        OPS_SITE_INTEL_TABLE,
        OPS_UNRESOLVED_TABLE,
        OPS_APP_META_TABLE,
    ]

    try:
        with sqlite3.connect(str(db_path)) as conn:
            table_rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            tables = set([str(r[0]) for r in table_rows if r and r[0] is not None])

            prefixed_required = [f"{prefix}_site", f"{prefix}_device_details", f"{prefix}_site_clients"]
            for table_name in prefixed_required:
                if table_name not in tables:
                    errors.append(f"Missing required table: {table_name}")
            for table_name in expected_ops_tables:
                if table_name not in tables:
                    errors.append(f"Missing required ops table: {table_name}")

            if OPS_APP_META_TABLE in tables:
                try:
                    meta_rows = conn.execute(
                        f'SELECT meta_key, meta_value FROM "{OPS_APP_META_TABLE}"'
                    ).fetchall()
                    meta = {
                        str(k): str(v)
                        for (k, v) in meta_rows
                        if k is not None and v is not None
                    }
                except Exception as exc:
                    errors.append(f"Failed reading {OPS_APP_META_TABLE}: {exc}")

            if meta:
                data_ver = str(meta.get("data_compat_version", "")).strip()
                class_ver = str(meta.get("classifier_version", "")).strip()
                table_prefix = str(meta.get("table_prefix", "")).strip().lower()
                if data_ver != str(APP_DATA_COMPAT_VERSION):
                    errors.append(
                        "Data compatibility version mismatch: "
                        f"db={data_ver or 'missing'} expected={APP_DATA_COMPAT_VERSION}"
                    )
                if class_ver != str(CLASSIFIER_VERSION):
                    errors.append(
                        "Classifier version mismatch: "
                        f"db={class_ver or 'missing'} expected={CLASSIFIER_VERSION}"
                    )
                if table_prefix and table_prefix != str(prefix).strip().lower():
                    warnings.append(
                        f"DB metadata table_prefix={table_prefix} differs from configured prefix={prefix}"
                    )
            else:
                errors.append(
                    f"Missing compatibility metadata table/rows ({OPS_APP_META_TABLE}); "
                    "re-run import/classification with current app version."
                )

    except Exception as exc:
        out["compatible"] = False
        out["errors"] = [str(exc)]
        out["warnings"] = warnings
        out["meta"] = meta
        return out

    out["compatible"] = len(errors) == 0
    out["errors"] = errors
    out["warnings"] = warnings
    out["meta"] = meta
    return out


def check_sqlite_integrity(sqlite_path: Path, prefix: str) -> Dict[str, object]:
    db_path = Path(sqlite_path).expanduser().resolve()
    result: Dict[str, object] = {
        "ok": True,
        "errors": [],
        "warnings": [],
        "tables": [],
    }
    if not db_path.exists():
        result["ok"] = False
        result["errors"] = [f"SQLite file not found: {db_path}"]
        return result

    errors: List[str] = []
    warnings: List[str] = []
    tables: List[str] = []

    try:
        with sqlite3.connect(str(db_path)) as conn:
            quick_rows = conn.execute("PRAGMA quick_check").fetchall()
            quick_vals = [str(r[0]) for r in quick_rows if r and r[0] is not None]
            if not quick_vals:
                errors.append("PRAGMA quick_check returned no result.")
            elif len(quick_vals) != 1 or quick_vals[0].lower() != "ok":
                integrity_rows = conn.execute("PRAGMA integrity_check").fetchall()
                integrity_vals = [str(r[0]) for r in integrity_rows if r and r[0] is not None]
                if not integrity_vals:
                    errors.append("PRAGMA integrity_check returned no result.")
                elif len(integrity_vals) != 1 or integrity_vals[0].lower() != "ok":
                    errors.extend([f"Integrity issue: {line}" for line in integrity_vals[:10]])

            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            tables = sorted(str(r[0]) for r in rows if r and r[0] is not None)
    except sqlite3.DatabaseError as exc:
        errors.append(f"SQLite database error: {exc}")
    except Exception as exc:
        errors.append(f"Unexpected error while checking DB: {exc}")

    prefixed_tables = [t for t in tables if t.startswith(f"{prefix}_")]
    expected_core = [f"{prefix}_site", f"{prefix}_clients", f"{prefix}_licence", f"{prefix}_site_clients"]
    missing_core = [t for t in expected_core if t not in tables]
    if not prefixed_tables:
        warnings.append(f"No ACMA tables found for prefix '{prefix}'.")
    elif missing_core:
        warnings.append(f"Missing expected ACMA tables: {', '.join(missing_core)}")

    result["ok"] = not errors and not warnings
    result["errors"] = errors
    result["warnings"] = warnings
    result["tables"] = tables
    return result


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
        (table_name,),
    ).fetchone()
    return bool(row)


def _pick_existing_column(columns: List[str], candidates: List[str]) -> Optional[str]:
    lookup = {str(c).strip().upper(): str(c) for c in columns}
    for cand in candidates:
        key = str(cand).strip().upper()
        if key in lookup:
            return lookup[key]
    return None


def _norm_text(value: object) -> str:
    s = str(value or "").strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


def _canonical_site_ref_df(df: pd.DataFrame) -> pd.DataFrame:
    out_cols = [
        "internal_site_id",
        "acma_site_id",
        "site_name",
        "site_alias",
        "state",
        "region",
        "owner",
        "notes",
    ]
    if df.empty:
        return pd.DataFrame(columns=out_cols)

    cols = list(df.columns)
    internal_col = _pick_existing_column(
        cols,
        ["INTERNAL_SITE_ID", "SITE_CODE", "SITE_CODE_ID", "SITE_UID", "SITE_INTERNAL_ID"],
    )
    acma_col = _pick_existing_column(cols, ["ACMA_SITE_ID", "SITE_ID", "SITEID", "SITE_NO"])
    name_col = _pick_existing_column(cols, ["SITE_NAME", "NAME", "LOCATION_NAME", "STATION_NAME"])
    alias_col = _pick_existing_column(cols, ["SITE_ALIAS", "ALIAS", "SHORT_NAME"])
    state_col = _pick_existing_column(cols, ["STATE", "STATE_TLA", "STATE_CODE"])
    region_col = _pick_existing_column(cols, ["REGION", "AREA", "ZONE"])
    owner_col = _pick_existing_column(cols, ["OWNER", "CLIENT", "BUSINESS_UNIT"])
    notes_col = _pick_existing_column(cols, ["NOTES", "COMMENT", "COMMENTS", "DESCRIPTION"])

    def _col_or_empty(col: Optional[str]) -> pd.Series:
        if col:
            return df[col].fillna("").astype(str).str.strip()
        return pd.Series([""] * len(df), index=df.index, dtype="object")

    out = pd.DataFrame(index=df.index.copy())
    out["internal_site_id"] = _col_or_empty(internal_col)
    out["acma_site_id"] = _col_or_empty(acma_col)
    out["site_name"] = _col_or_empty(name_col)
    out["site_alias"] = _col_or_empty(alias_col)
    out["state"] = _col_or_empty(state_col)
    out["region"] = _col_or_empty(region_col)
    out["owner"] = _col_or_empty(owner_col)
    out["notes"] = _col_or_empty(notes_col)

    for idx in out.index:
        if not str(out.at[idx, "internal_site_id"]).strip():
            out.at[idx, "internal_site_id"] = f"SITE_{idx + 1}"
    out = out[out["internal_site_id"].astype(str).str.strip() != ""]
    out = out.drop_duplicates(subset=["internal_site_id"], keep="first").reset_index(drop=True)
    return out[out_cols]


def _canonical_link_ref_df(df: pd.DataFrame) -> pd.DataFrame:
    out_cols = [
        "internal_link_id",
        "site_a_internal_id",
        "site_b_internal_id",
        "site_a_acma_id",
        "site_b_acma_id",
        "licence_no",
        "band",
        "capacity",
        "protection",
        "vendor",
        "model",
        "notes",
    ]
    if df.empty:
        return pd.DataFrame(columns=out_cols)

    cols = list(df.columns)
    link_col = _pick_existing_column(cols, ["INTERNAL_LINK_ID", "LINK_ID", "LINK_CODE", "ID"])
    a_internal_col = _pick_existing_column(cols, ["SITE_A_INTERNAL_ID", "ENDPOINT_A_INTERNAL_ID", "A_SITE_INTERNAL_ID"])
    b_internal_col = _pick_existing_column(cols, ["SITE_B_INTERNAL_ID", "ENDPOINT_B_INTERNAL_ID", "B_SITE_INTERNAL_ID"])
    a_acma_col = _pick_existing_column(cols, ["SITE_A_ACMA_ID", "ENDPOINT_A_ACMA_ID", "A_SITE_ID"])
    b_acma_col = _pick_existing_column(cols, ["SITE_B_ACMA_ID", "ENDPOINT_B_ACMA_ID", "B_SITE_ID"])
    licence_col = _pick_existing_column(cols, ["LICENCE_NO", "LICENSE_NO", "ACMA_LICENCE_NO"])
    band_col = _pick_existing_column(cols, ["BAND", "FREQUENCY_BAND"])
    capacity_col = _pick_existing_column(cols, ["CAPACITY", "CAPACITY_MBPS"])
    protection_col = _pick_existing_column(cols, ["PROTECTION", "PROTECTION_TYPE"])
    vendor_col = _pick_existing_column(cols, ["VENDOR", "OEM"])
    model_col = _pick_existing_column(cols, ["MODEL", "DEVICE_MODEL"])
    notes_col = _pick_existing_column(cols, ["NOTES", "COMMENT", "COMMENTS", "DESCRIPTION"])

    def _col_or_empty(col: Optional[str]) -> pd.Series:
        if col:
            return df[col].fillna("").astype(str).str.strip()
        return pd.Series([""] * len(df), index=df.index, dtype="object")

    out = pd.DataFrame(index=df.index.copy())
    out["internal_link_id"] = _col_or_empty(link_col)
    out["site_a_internal_id"] = _col_or_empty(a_internal_col)
    out["site_b_internal_id"] = _col_or_empty(b_internal_col)
    out["site_a_acma_id"] = _col_or_empty(a_acma_col)
    out["site_b_acma_id"] = _col_or_empty(b_acma_col)
    out["licence_no"] = _col_or_empty(licence_col)
    out["band"] = _col_or_empty(band_col)
    out["capacity"] = _col_or_empty(capacity_col)
    out["protection"] = _col_or_empty(protection_col)
    out["vendor"] = _col_or_empty(vendor_col)
    out["model"] = _col_or_empty(model_col)
    out["notes"] = _col_or_empty(notes_col)

    for idx in out.index:
        if not str(out.at[idx, "internal_link_id"]).strip():
            out.at[idx, "internal_link_id"] = f"LINK_{idx + 1}"
    out = out[out["internal_link_id"].astype(str).str.strip() != ""]
    out = out.drop_duplicates(subset=["internal_link_id"], keep="first").reset_index(drop=True)
    return out[out_cols]


def _read_optional_csv(path: Optional[Path]) -> pd.DataFrame:
    if path is None:
        return pd.DataFrame()
    p = Path(path).expanduser().resolve()
    if not p.exists():
        return pd.DataFrame()
    return pd.read_csv(p, dtype=str, low_memory=False)


def _import_internal_reference_tables(
    conn: sqlite3.Connection,
    *,
    site_ref_csv: Optional[Path],
    link_ref_csv: Optional[Path],
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, int]:
    site_raw = _read_optional_csv(site_ref_csv)
    link_raw = _read_optional_csv(link_ref_csv)
    site_df = _canonical_site_ref_df(site_raw)
    link_df = _canonical_link_ref_df(link_raw)

    _emit(log, f"Internal site references imported: {len(site_df)}")
    _emit(log, f"Internal link references imported: {len(link_df)}")

    site_df.to_sql(OPS_SITE_REF_TABLE, conn, if_exists="replace", index=False)
    link_df.to_sql(OPS_LINK_REF_TABLE, conn, if_exists="replace", index=False)
    return {"site_refs": len(site_df), "link_refs": len(link_df)}


def _build_site_reconcile_table(conn: sqlite3.Connection, *, prefix: str) -> Tuple[pd.DataFrame, pd.DataFrame]:
    if not _table_exists(conn, f"{prefix}_site"):
        reconcile_cols = [
            "internal_site_id",
            "requested_acma_site_id",
            "matched_acma_site_id",
            "confidence",
            "method",
            "status",
            "message",
        ]
        unresolved_cols = ["entity_type", "entity_key", "issue_code", "severity", "detail"]
        return pd.DataFrame(columns=reconcile_cols), pd.DataFrame(columns=unresolved_cols)

    acma_site_df = pd.read_sql_query(f'SELECT * FROM "{prefix}_site"', conn)
    acma_cols = list(acma_site_df.columns)
    acma_site_id_col = _pick_existing_column(acma_cols, SITE_ID_CANDIDATES)
    acma_name_col = _pick_existing_column(acma_cols, ["NAME", "SITE_NAME", "LOCATION_NAME", "STATION_NAME"])
    if not acma_site_id_col:
        raise RuntimeError("Unable to reconcile sites: ACMA site table has no SITE_ID column.")

    acma = pd.DataFrame()
    acma["acma_site_id"] = acma_site_df[acma_site_id_col].fillna("").astype(str).str.strip()
    acma["acma_name"] = acma_site_df[acma_name_col].fillna("").astype(str).str.strip() if acma_name_col else ""
    acma["name_norm"] = acma["acma_name"].map(_norm_text)
    acma = acma[acma["acma_site_id"] != ""].drop_duplicates(subset=["acma_site_id"], keep="first")

    if _table_exists(conn, OPS_SITE_REF_TABLE):
        site_ref_df = pd.read_sql_query(f'SELECT * FROM "{OPS_SITE_REF_TABLE}"', conn)
    else:
        site_ref_df = pd.DataFrame(columns=_canonical_site_ref_df(pd.DataFrame()).columns)
    if site_ref_df.empty:
        site_ref_df = _canonical_site_ref_df(pd.DataFrame())

    by_name: Dict[str, List[str]] = {}
    for _, row in acma.iterrows():
        nm = _norm_text(row.get("acma_name", ""))
        sid = str(row.get("acma_site_id", "")).strip()
        if not nm or not sid:
            continue
        by_name.setdefault(nm, []).append(sid)

    reconcile_rows: List[Dict[str, str]] = []
    unresolved_rows: List[Dict[str, str]] = []
    mapped_acma_ids: Set[str] = set()

    for _, row in site_ref_df.iterrows():
        internal_site_id = str(row.get("internal_site_id", "")).strip()
        requested_id = str(row.get("acma_site_id", "")).strip()
        site_name = str(row.get("site_name", "")).strip()
        site_alias = str(row.get("site_alias", "")).strip()

        matched = ""
        confidence = "low"
        method = "none"
        status = "unresolved"
        message = "No match found."

        if requested_id:
            if (acma["acma_site_id"] == requested_id).any():
                matched = requested_id
                confidence = "high"
                method = "acma_site_id"
                status = "mapped"
                message = "Matched by provided ACMA site ID."
            else:
                message = "Provided ACMA site ID not found."
        else:
            name_key = _norm_text(site_name)
            alias_key = _norm_text(site_alias)
            candidates = by_name.get(name_key, []) if name_key else []
            if len(candidates) == 1:
                matched = candidates[0]
                confidence = "medium"
                method = "site_name_exact"
                status = "mapped"
                message = "Matched by site name."
            elif len(candidates) > 1:
                status = "ambiguous"
                method = "site_name_exact"
                message = "Multiple ACMA sites match site name."
            elif alias_key:
                alias_candidates = by_name.get(alias_key, [])
                if len(alias_candidates) == 1:
                    matched = alias_candidates[0]
                    confidence = "medium"
                    method = "site_alias_exact"
                    status = "mapped"
                    message = "Matched by site alias."
                elif len(alias_candidates) > 1:
                    status = "ambiguous"
                    method = "site_alias_exact"
                    message = "Multiple ACMA sites match site alias."

        if matched:
            mapped_acma_ids.add(matched)

        reconcile_rows.append(
            {
                "internal_site_id": internal_site_id,
                "requested_acma_site_id": requested_id,
                "matched_acma_site_id": matched,
                "confidence": confidence,
                "method": method,
                "status": status,
                "message": message,
            }
        )

        if status != "mapped":
            unresolved_rows.append(
                {
                    "entity_type": "site_ref",
                    "entity_key": internal_site_id or requested_id or site_name or "unknown",
                    "issue_code": f"site_{status}",
                    "severity": "medium" if status == "ambiguous" else "high",
                    "detail": message,
                }
            )

    for acma_id in sorted(set(acma["acma_site_id"].astype(str).tolist()) - mapped_acma_ids):
        unresolved_rows.append(
            {
                "entity_type": "acma_site",
                "entity_key": acma_id,
                "issue_code": "acma_site_unmapped",
                "severity": "low",
                "detail": "ACMA site not mapped to any internal site reference.",
            }
        )

    reconcile_df = pd.DataFrame(
        reconcile_rows,
        columns=[
            "internal_site_id",
            "requested_acma_site_id",
            "matched_acma_site_id",
            "confidence",
            "method",
            "status",
            "message",
        ],
    )
    unresolved_df = pd.DataFrame(
        unresolved_rows,
        columns=["entity_type", "entity_key", "issue_code", "severity", "detail"],
    )
    return reconcile_df, unresolved_df


def _build_client_lookup(conn: sqlite3.Connection, *, prefix: str) -> Dict[str, str]:
    table_name = f"{prefix}_clients"
    if not _table_exists(conn, table_name):
        return {}
    client_df = pd.read_sql_query(f'SELECT * FROM "{table_name}"', conn)
    cols = list(client_df.columns)
    client_no_col = _pick_existing_column(cols, CLIENT_NO_CANDIDATES + ["CLIENT_NO"])
    if not client_no_col:
        return {}

    licencee_col = _pick_existing_column(cols, ["LICENCEE", "LICENSEE", "CLIENT_NAME", "NAME"])
    trading_col = _pick_existing_column(cols, ["TRADING_NAME", "BUSINESS_NAME", "TRADING"])
    lookup: Dict[str, str] = {}
    for _, row in client_df.iterrows():
        client_no = str(row.get(client_no_col, "")).strip()
        if not client_no:
            continue
        licencee = str(row.get(licencee_col, "")).strip() if licencee_col else ""
        trading = str(row.get(trading_col, "")).strip() if trading_col else ""
        display = licencee or trading or client_no
        lookup[client_no] = display
    return lookup


def _infer_clients_from_site_clients(
    site_clients: pd.DataFrame,
    *,
    licence_col: str,
    client_col: str,
) -> Dict[str, str]:
    lic_client_map: Dict[str, str] = {}
    if site_clients.empty:
        return lic_client_map
    grouped = (
        site_clients.assign(
            _lic=site_clients[licence_col].fillna("").astype(str).str.strip(),
            _client=site_clients[client_col].fillna("").astype(str).str.strip(),
        )
        .query("_lic != ''")
        .groupby("_lic")["_client"]
        .apply(lambda s: sorted(set([x for x in s.tolist() if str(x).strip()])))
    )
    for lic_no, clients in grouped.items():
        lic_client_map[str(lic_no)] = ",".join(clients)
    return lic_client_map


def _map_client_names(client_nos_csv: str, client_lookup: Dict[str, str]) -> str:
    parts = [p.strip() for p in str(client_nos_csv or "").split(",") if p.strip()]
    names: List[str] = []
    for p in parts:
        names.append(client_lookup.get(p, p))
    return ",".join(sorted(set(names)))


def _parse_expiry_timestamp(raw_value: str) -> pd.Timestamp | pd.NaT:
    text = str(raw_value or "").strip()
    if not text:
        return pd.NaT
    # ACMA commonly uses ISO dates (YYYY-MM-DD); parse those without dayfirst
    # to avoid pandas warnings and keep parsing deterministic.
    if ISO_LIKE_DATE_RE.fullmatch(text):
        return pd.to_datetime(text, errors="coerce", utc=True)
    # Non-ISO legacy values may be day-first.
    return pd.to_datetime(text, errors="coerce", utc=True, dayfirst=True)


def _safe_float(value: object) -> Optional[float]:
    try:
        v = float(str(value).strip())
    except Exception:
        return None
    if pd.isna(v):
        return None
    return float(v)


def _join_unique(values: List[object]) -> str:
    out: List[str] = []
    for raw in values:
        text = str(raw or "").strip()
        if text:
            out.append(text)
    return ",".join(sorted(set(out)))


def _frequency_band_label(freq_mhz: float) -> str:
    if freq_mhz <= 0:
        return ""
    ghz = freq_mhz / 1000.0
    if ghz < 1.0:
        return f"{freq_mhz:.0f}MHz"
    if abs(ghz - round(ghz)) < 0.05:
        return f"{int(round(ghz))}GHz"
    return f"{ghz:.1f}GHz"


def _parse_power_dbm(value: object, unit: object) -> Optional[float]:
    val = _safe_float(value)
    if val is None:
        return None
    unit_key = str(unit or "").strip().lower()
    if unit_key in {"dbm", "dbm.", "db m"} or unit_key == "":
        return val
    if unit_key in {"w", "watt", "watts"}:
        if val <= 0:
            return None
        return 10.0 * math.log10(val * 1000.0)
    if unit_key in {"mw", "milliwatt", "milliwatts"}:
        if val <= 0:
            return None
        return 10.0 * math.log10(val)
    if unit_key in {"kw", "kilowatt", "kilowatts"}:
        if val <= 0:
            return None
        return 10.0 * math.log10(val * 1_000_000.0)
    return val


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_km = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(1.0 - a, 0.0)))
    return float(r_km * c)


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    y = math.sin(dlon) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlon)
    bearing = math.degrees(math.atan2(y, x))
    return float((bearing + 360.0) % 360.0)


def _renewal_risk_from_days(days: Optional[int]) -> str:
    if days is None:
        return "unknown"
    if days < 0:
        return "expired"
    if days <= 30:
        return "high"
    if days <= 90:
        return "medium"
    if days <= 180:
        return "watch"
    return "low"


def _mapping_confidence_score(confidence: str, mapping_status: str) -> float:
    confidence_score = {
        "high": 1.0,
        "medium": 0.7,
        "low": 0.4,
    }.get(str(confidence or "").strip().lower(), 0.35)
    mapping_mult = {
        "mapped": 1.0,
        "inferred_only": 0.8,
        "ambiguous": 0.65,
        "unmapped": 0.4,
    }.get(str(mapping_status or "").strip().lower(), 0.5)
    return 100.0 * confidence_score * mapping_mult


def _aggregate_mapping_status(statuses: List[str]) -> str:
    norm = sorted(set([str(s or "").strip().lower() for s in statuses if str(s or "").strip()]))
    if not norm:
        return "unknown"
    if len(norm) == 1:
        return norm[0]
    if "ambiguous" in norm:
        return "ambiguous"
    if "unmapped" in norm and "mapped" in norm:
        return "partial"
    if "unmapped" in norm:
        return "unmapped"
    if "mapped" in norm:
        return "mapped"
    return ",".join(norm)


def _classify_microwave_band(
    freq_low_mhz: Optional[float],
    freq_high_mhz: Optional[float],
) -> Dict[str, object]:
    if not isinstance(freq_low_mhz, float) or not isinstance(freq_high_mhz, float):
        return {
            "mw_above_5ghz": 0,
            "mw_band_nominal_ghz": "",
            "mw_band_class": "",
            "mw_band_profile": "unknown",
            "mw_classification_confidence": 0.0,
        }
    if freq_low_mhz <= 0 or freq_high_mhz <= 0:
        return {
            "mw_above_5ghz": 0,
            "mw_band_nominal_ghz": "",
            "mw_band_class": "",
            "mw_band_profile": "unknown",
            "mw_classification_confidence": 0.0,
        }

    above_5 = 1 if freq_high_mhz >= 5000.0 else 0
    center_ghz = ((freq_low_mhz + freq_high_mhz) / 2.0) / 1000.0
    span_mhz = max(freq_high_mhz - freq_low_mhz, 0.0)
    nominals = [6.0, 7.5, 8.0, 11.0, 13.0, 15.0, 18.0, 23.0, 26.0, 32.0, 38.0, 80.0]
    nominal = min(nominals, key=lambda x: abs(x - center_ghz))
    nominal_label = f"{nominal:g}"

    if above_5 == 0:
        band_class = "sub_5ghz_or_mixed"
        profile = "not_microwave"
        conf = 0.2
    elif center_ghz < 8.5:
        band_class = "6_8ghz_long_haul"
        profile = "lower_shf_fixed_link"
        conf = 0.86
    elif center_ghz < 15.5:
        band_class = "10_15ghz_mid_band"
        profile = "mid_shf_fixed_link"
        conf = 0.9
    elif center_ghz < 24.5:
        band_class = "18_23ghz_high_capacity"
        profile = "upper_shf_fixed_link"
        conf = 0.92
    elif center_ghz < 31.0:
        band_class = "26ghz_dense_capacity"
        profile = "k_ka_transition"
        conf = 0.88
    elif center_ghz < 45.0:
        band_class = "32_38ghz_short_haul"
        profile = "ka_band_fixed_link"
        conf = 0.9
    elif center_ghz >= 71.0:
        band_class = "70_80ghz_eband"
        profile = "ehf_eband_extreme_capacity"
        conf = 0.95
    else:
        band_class = "other_above_5ghz"
        profile = "other_microwave"
        conf = 0.72

    if span_mhz > 2500.0:
        conf = max(0.45, conf - 0.2)
    elif span_mhz > 1000.0:
        conf = max(0.55, conf - 0.1)

    return {
        "mw_above_5ghz": above_5,
        "mw_band_nominal_ghz": nominal_label if above_5 else "",
        "mw_band_class": band_class,
        "mw_band_profile": profile,
        "mw_classification_confidence": round(float(conf), 3),
    }


def _build_site_lookup(conn: sqlite3.Connection, *, prefix: str) -> Dict[str, Dict[str, Optional[float]]]:
    site_table = f"{prefix}_site"
    if not _table_exists(conn, site_table):
        return {}
    site_df = pd.read_sql_query(f'SELECT * FROM "{site_table}"', conn)
    if site_df.empty:
        return {}
    cols = list(site_df.columns)
    site_col = _pick_existing_column(cols, SITE_ID_CANDIDATES + ["SITE_ID"])
    lat_col = _pick_existing_column(cols, ["LATITUDE", "LAT", "SITE_LAT", "SITE_LATITUDE"])
    lon_col = _pick_existing_column(cols, ["LONGITUDE", "LON", "SITE_LON", "SITE_LONGITUDE"])
    elev_col = _pick_existing_column(cols, ["ELEVATION", "SITE_ELEVATION", "HEIGHT_AMSL"])
    if not site_col:
        return {}
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for _, row in site_df.iterrows():
        site_id = str(row.get(site_col, "")).strip()
        if not site_id:
            continue
        out[site_id] = {
            "lat": _safe_float(row.get(lat_col, "")) if lat_col else None,
            "lon": _safe_float(row.get(lon_col, "")) if lon_col else None,
            "elev_m": _safe_float(row.get(elev_col, "")) if elev_col else None,
        }
    return out


def _build_device_metrics(device_df: pd.DataFrame) -> Dict[str, object]:
    if device_df.empty:
        return {
            "tx_count": 0,
            "rx_count": 0,
            "channel_count": 0,
            "freq_low_mhz": None,
            "freq_high_mhz": None,
            "band_set": "",
            "bandwidth_set_mhz": "",
            "polarisation_set": "",
            "eirp_max_dbm": None,
            "tx_power_max_dbm": None,
            "rx_threshold_min_dbm": None,
        }

    cols = list(device_df.columns)
    dev_type_col = _pick_existing_column(cols, ["DEVICE_TYPE", "ROLE", "TX_RX"])
    device_id_col = _pick_existing_column(cols, ["DEVICE_ID", "SDD_ID", "DEVICE_REGISTRATION_IDENTIFIER"])
    freq_col = _pick_existing_column(
        cols,
        ["frequency_mhz_norm", "FREQUENCY_MHZ_NORM", "FREQUENCY", "CARRIER_FREQ", "CENTER_FREQUENCY", "RF_FREQUENCY"],
    )
    bandwidth_col = _pick_existing_column(
        cols,
        ["bandwidth_mhz_norm", "BANDWIDTH_MHZ_NORM", "BANDWIDTH", "CHANNEL_BANDWIDTH", "BW_MHZ", "BW"],
    )
    pol_col = _pick_existing_column(cols, ["POLARISATION", "POLARIZATION", "POL"])
    eirp_col = _pick_existing_column(cols, ["EIRP"])
    eirp_unit_col = _pick_existing_column(cols, ["EIRP_UNIT"])
    tx_power_col = _pick_existing_column(cols, ["TRANSMITTER_POWER", "TX_POWER"])
    tx_power_unit_col = _pick_existing_column(cols, ["TRANSMITTER_POWER_UNIT", "TX_POWER_UNIT"])
    rx_thr_col = _pick_existing_column(cols, ["RECEIVER_THRESHOLD", "RX_THRESHOLD"])

    tx_count = 0
    rx_count = 0
    if dev_type_col:
        types = device_df[dev_type_col].fillna("").astype(str).str.strip().str.upper()
        tx_count = int(types.str.startswith("T").sum())
        rx_count = int(types.str.startswith("R").sum())

    freq_vals: List[float] = []
    if freq_col:
        for raw in device_df[freq_col].tolist():
            v = _safe_float(raw)
            if v is not None and v > 0:
                freq_vals.append(v)
    bw_vals: List[float] = []
    if bandwidth_col:
        for raw in device_df[bandwidth_col].tolist():
            v = _safe_float(raw)
            if v is not None and v > 0:
                bw_vals.append(v)

    channel_keys: Set[str] = set()
    if freq_col:
        for _, row in device_df.iterrows():
            freq = _safe_float(row.get(freq_col, ""))
            if freq is None or freq <= 0:
                continue
            bw = _safe_float(row.get(bandwidth_col, "")) if bandwidth_col else None
            pol = str(row.get(pol_col, "")).strip().upper() if pol_col else ""
            channel_keys.add(
                "|".join(
                    [
                        f"{freq:.6f}",
                        "" if bw is None else f"{bw:.6f}",
                        pol,
                    ]
                )
            )
    elif device_id_col:
        ids = device_df[device_id_col].fillna("").astype(str).str.strip()
        channel_keys = set([x for x in ids.tolist() if x])
    channel_count = len(channel_keys)

    band_set = ""
    if freq_vals:
        bands = [_frequency_band_label(x) for x in freq_vals]
        band_set = _join_unique([b for b in bands if b])
    bandwidth_set_mhz = ""
    if bw_vals:
        bandwidth_set_mhz = _join_unique([f"{x:.3f}".rstrip("0").rstrip(".") for x in sorted(set(bw_vals))])

    polarisation_set = ""
    if pol_col:
        polarisation_set = _join_unique(device_df[pol_col].fillna("").astype(str).str.strip().str.upper().tolist())

    eirp_max_dbm: Optional[float] = None
    if eirp_col:
        vals: List[float] = []
        for _, row in device_df.iterrows():
            p = _parse_power_dbm(row.get(eirp_col, ""), row.get(eirp_unit_col, "") if eirp_unit_col else "")
            if p is not None:
                vals.append(p)
        if vals:
            eirp_max_dbm = max(vals)

    tx_power_max_dbm: Optional[float] = None
    if tx_power_col:
        vals = []
        for _, row in device_df.iterrows():
            p = _parse_power_dbm(
                row.get(tx_power_col, ""),
                row.get(tx_power_unit_col, "") if tx_power_unit_col else "",
            )
            if p is not None:
                vals.append(p)
        if vals:
            tx_power_max_dbm = max(vals)

    rx_threshold_min_dbm: Optional[float] = None
    if rx_thr_col:
        vals = []
        for raw in device_df[rx_thr_col].tolist():
            v = _safe_float(raw)
            if v is not None:
                vals.append(v)
        if vals:
            rx_threshold_min_dbm = min(vals)

    return {
        "tx_count": tx_count,
        "rx_count": rx_count,
        "channel_count": channel_count,
        "freq_low_mhz": min(freq_vals) if freq_vals else None,
        "freq_high_mhz": max(freq_vals) if freq_vals else None,
        "band_set": band_set,
        "bandwidth_set_mhz": bandwidth_set_mhz,
        "polarisation_set": polarisation_set,
        "eirp_max_dbm": eirp_max_dbm,
        "tx_power_max_dbm": tx_power_max_dbm,
        "rx_threshold_min_dbm": rx_threshold_min_dbm,
    }


def _build_link_fact_tables(
    conn: sqlite3.Connection,
    *,
    prefix: str,
    inferred_link_df: pd.DataFrame,
    licence_status_df: pd.DataFrame,
    device_status_df: pd.DataFrame,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    link_cols = [
        "link_fact_id",
        "path_key",
        "site_a_id",
        "site_b_id",
        "licence_count",
        "path_km",
        "bearing_ab_deg",
        "bearing_ba_deg",
        "midpoint_lat",
        "midpoint_lon",
        "site_a_elev_m",
        "site_b_elev_m",
        "height_delta_m",
        "tx_count",
        "rx_count",
        "channel_count",
        "freq_low_mhz",
        "freq_high_mhz",
        "band_set",
        "bandwidth_set_mhz",
        "polarisation_set",
        "eirp_max_dbm",
        "tx_power_max_dbm",
        "rx_threshold_min_dbm",
        "est_fspl_db",
        "est_margin_db",
        "margin_flag",
        "mw_above_5ghz",
        "mw_band_nominal_ghz",
        "mw_band_class",
        "mw_band_profile",
        "mw_classification_confidence",
        "licence_expiry_min_days",
        "renewal_risk",
        "mapping_confidence_score",
        "mapping_status",
        "inferred_client_no",
        "inferred_client_name",
    ]
    lic_cols = [
        "link_fact_id",
        "licence_no",
        "mapping_status",
        "confidence",
        "mapping_confidence_score",
        "inferred_client_no",
        "inferred_client_name",
        "expiry_date",
        "days_to_expiry",
        "expiry_bucket",
        "renewal_risk",
        "channel_count",
        "freq_low_mhz",
        "freq_high_mhz",
        "bandwidth_set_mhz",
        "polarisation_set",
        "mw_above_5ghz",
        "mw_band_nominal_ghz",
        "mw_band_class",
        "mw_band_profile",
        "mw_classification_confidence",
    ]
    if inferred_link_df.empty:
        return pd.DataFrame(columns=link_cols), pd.DataFrame(columns=lic_cols)

    required = {"site_a_id", "site_b_id", "licence_no"}
    if not required.issubset(set(inferred_link_df.columns)):
        return pd.DataFrame(columns=link_cols), pd.DataFrame(columns=lic_cols)

    site_lookup = _build_site_lookup(conn, prefix=prefix)
    link_df = inferred_link_df.copy()
    link_df["site_a_id"] = link_df["site_a_id"].fillna("").astype(str).str.strip()
    link_df["site_b_id"] = link_df["site_b_id"].fillna("").astype(str).str.strip()
    link_df["licence_no"] = link_df["licence_no"].fillna("").astype(str).str.strip()
    link_df = link_df[
        link_df["site_a_id"].ne("")
        & link_df["site_b_id"].ne("")
        & link_df["licence_no"].ne("")
        & link_df["site_a_id"].ne(link_df["site_b_id"])
    ].copy()
    if link_df.empty:
        return pd.DataFrame(columns=link_cols), pd.DataFrame(columns=lic_cols)
    if "site_count" in link_df.columns:
        link_df = link_df[pd.to_numeric(link_df["site_count"], errors="coerce").eq(2)].copy()
    if link_df.empty:
        return pd.DataFrame(columns=link_cols), pd.DataFrame(columns=lic_cols)

    link_df["path_key"] = link_df.apply(
        lambda r: "|".join(sorted([str(r["site_a_id"]), str(r["site_b_id"])])),
        axis=1,
    )

    lic_status_lookup: Dict[str, Dict[str, object]] = {}
    if not licence_status_df.empty and "licence_no" in licence_status_df.columns:
        for _, row in licence_status_df.iterrows():
            lic_no = str(row.get("licence_no", "")).strip()
            if not lic_no:
                continue
            days_raw = row.get("days_to_expiry", "")
            days_int: Optional[int] = None
            try:
                days_int = int(days_raw) if str(days_raw).strip() != "" else None
            except Exception:
                days_int = None
            lic_status_lookup[lic_no] = {
                "expiry_date": str(row.get("expiry_date", "")).strip(),
                "days_to_expiry": days_int,
                "expiry_bucket": str(row.get("expiry_bucket", "")).strip(),
            }

    dev_df = device_status_df.copy() if not device_status_df.empty else pd.DataFrame()
    dev_site_col = _pick_existing_column(list(dev_df.columns), SITE_ID_CANDIDATES + ["SITE_ID"]) if not dev_df.empty else None
    dev_lic_col = _pick_existing_column(list(dev_df.columns), LICENCE_NO_CANDIDATES + ["LICENCE_NO"]) if not dev_df.empty else None
    if dev_site_col:
        dev_df[dev_site_col] = dev_df[dev_site_col].fillna("").astype(str).str.strip()
    if dev_lic_col:
        dev_df[dev_lic_col] = dev_df[dev_lic_col].fillna("").astype(str).str.strip()

    link_rows: List[Dict[str, object]] = []
    licence_rows: List[Dict[str, object]] = []
    link_idx = 1
    for path_key, sub in link_df.groupby("path_key"):
        sites = path_key.split("|")
        if len(sites) != 2:
            continue
        site_a_id, site_b_id = sites[0], sites[1]
        licences = sorted(set([x for x in sub["licence_no"].tolist() if str(x).strip()]))
        if not licences:
            continue

        site_a_meta = site_lookup.get(site_a_id, {})
        site_b_meta = site_lookup.get(site_b_id, {})
        lat_a = site_a_meta.get("lat")
        lon_a = site_a_meta.get("lon")
        lat_b = site_b_meta.get("lat")
        lon_b = site_b_meta.get("lon")
        elev_a = site_a_meta.get("elev_m")
        elev_b = site_b_meta.get("elev_m")

        path_km: Optional[float] = None
        bearing_ab_deg: Optional[float] = None
        bearing_ba_deg: Optional[float] = None
        midpoint_lat: Optional[float] = None
        midpoint_lon: Optional[float] = None
        if lat_a is not None and lon_a is not None and lat_b is not None and lon_b is not None:
            path_km = _haversine_km(lat_a, lon_a, lat_b, lon_b)
            bearing_ab_deg = _bearing_deg(lat_a, lon_a, lat_b, lon_b)
            bearing_ba_deg = _bearing_deg(lat_b, lon_b, lat_a, lon_a)
            midpoint_lat = (lat_a + lat_b) / 2.0
            midpoint_lon = (lon_a + lon_b) / 2.0

        height_delta_m: Optional[float] = None
        if elev_a is not None and elev_b is not None:
            height_delta_m = float(elev_b - elev_a)

        if not dev_df.empty and dev_site_col and dev_lic_col:
            in_sites = dev_df[dev_site_col].isin({site_a_id, site_b_id})
            in_lic = dev_df[dev_lic_col].isin(set(licences))
            path_devices = dev_df[in_sites & in_lic].copy()
        else:
            path_devices = pd.DataFrame()
        metrics = _build_device_metrics(path_devices)

        confidence_scores = [
            _mapping_confidence_score(
                str(row.get("confidence", "")),
                str(row.get("mapping_status", "")),
            )
            for _, row in sub.iterrows()
        ]
        mapping_confidence_score = round(
            float(sum(confidence_scores) / len(confidence_scores)),
            2,
        ) if confidence_scores else 0.0
        mapping_status = _aggregate_mapping_status(sub["mapping_status"].fillna("").astype(str).tolist())

        expiry_days: List[int] = []
        for lic_no in licences:
            info = lic_status_lookup.get(lic_no, {})
            days_val = info.get("days_to_expiry")
            if isinstance(days_val, int):
                expiry_days.append(days_val)
        licence_expiry_min_days = min(expiry_days) if expiry_days else None
        renewal_risk = _renewal_risk_from_days(licence_expiry_min_days)

        freq_low_mhz = metrics.get("freq_low_mhz")
        freq_high_mhz = metrics.get("freq_high_mhz")
        mw_class = _classify_microwave_band(
            freq_low_mhz if isinstance(freq_low_mhz, float) else None,
            freq_high_mhz if isinstance(freq_high_mhz, float) else None,
        )
        fspl_db: Optional[float] = None
        est_margin_db: Optional[float] = None
        margin_flag = "unknown"
        if (
            isinstance(path_km, float)
            and path_km > 0
            and isinstance(freq_low_mhz, float)
            and isinstance(freq_high_mhz, float)
            and freq_low_mhz > 0
            and freq_high_mhz > 0
        ):
            freq_center_ghz = ((freq_low_mhz + freq_high_mhz) / 2.0) / 1000.0
            fspl_db = 92.45 + 20.0 * math.log10(path_km) + 20.0 * math.log10(freq_center_ghz)
            eirp_dbm = metrics.get("eirp_max_dbm")
            rx_threshold = metrics.get("rx_threshold_min_dbm")
            if isinstance(eirp_dbm, float) and isinstance(rx_threshold, float):
                est_margin_db = (eirp_dbm - fspl_db) - rx_threshold
        if isinstance(est_margin_db, float):
            if est_margin_db < 0:
                margin_flag = "critical"
            elif est_margin_db < 10:
                margin_flag = "low"
            else:
                margin_flag = "ok"

        link_fact_id = f"LF_{link_idx:06d}"
        link_idx += 1

        link_rows.append(
            {
                "link_fact_id": link_fact_id,
                "path_key": path_key,
                "site_a_id": site_a_id,
                "site_b_id": site_b_id,
                "licence_count": len(licences),
                "path_km": path_km,
                "bearing_ab_deg": bearing_ab_deg,
                "bearing_ba_deg": bearing_ba_deg,
                "midpoint_lat": midpoint_lat,
                "midpoint_lon": midpoint_lon,
                "site_a_elev_m": elev_a,
                "site_b_elev_m": elev_b,
                "height_delta_m": height_delta_m,
                "tx_count": metrics.get("tx_count", 0),
                "rx_count": metrics.get("rx_count", 0),
                "channel_count": metrics.get("channel_count", 0),
                "freq_low_mhz": freq_low_mhz,
                "freq_high_mhz": freq_high_mhz,
                "band_set": metrics.get("band_set", ""),
                "bandwidth_set_mhz": metrics.get("bandwidth_set_mhz", ""),
                "polarisation_set": metrics.get("polarisation_set", ""),
                "eirp_max_dbm": metrics.get("eirp_max_dbm"),
                "tx_power_max_dbm": metrics.get("tx_power_max_dbm"),
                "rx_threshold_min_dbm": metrics.get("rx_threshold_min_dbm"),
                "est_fspl_db": fspl_db,
                "est_margin_db": est_margin_db,
                "margin_flag": margin_flag,
                "mw_above_5ghz": mw_class.get("mw_above_5ghz", 0),
                "mw_band_nominal_ghz": mw_class.get("mw_band_nominal_ghz", ""),
                "mw_band_class": mw_class.get("mw_band_class", ""),
                "mw_band_profile": mw_class.get("mw_band_profile", ""),
                "mw_classification_confidence": mw_class.get("mw_classification_confidence", 0.0),
                "licence_expiry_min_days": licence_expiry_min_days,
                "renewal_risk": renewal_risk,
                "mapping_confidence_score": mapping_confidence_score,
                "mapping_status": mapping_status,
                "inferred_client_no": _join_unique(sub["inferred_client_no"].fillna("").astype(str).tolist())
                if "inferred_client_no" in sub.columns
                else "",
                "inferred_client_name": _join_unique(sub["inferred_client_name"].fillna("").astype(str).tolist())
                if "inferred_client_name" in sub.columns
                else "",
            }
        )

        for lic_no in licences:
            lic_sub = sub[sub["licence_no"].eq(lic_no)]
            lic_mapping_status = _aggregate_mapping_status(lic_sub["mapping_status"].fillna("").astype(str).tolist())
            lic_conf_values = lic_sub["confidence"].fillna("").astype(str).tolist() if "confidence" in lic_sub.columns else []
            lic_conf = _join_unique(lic_conf_values)
            lic_score = round(
                float(
                    sum(
                        _mapping_confidence_score(
                            str(row.get("confidence", "")),
                            str(row.get("mapping_status", "")),
                        )
                        for _, row in lic_sub.iterrows()
                    ) / max(len(lic_sub), 1)
                ),
                2,
            )
            if not dev_df.empty and dev_site_col and dev_lic_col:
                lic_devices = dev_df[
                    dev_df[dev_lic_col].eq(lic_no)
                    & dev_df[dev_site_col].isin({site_a_id, site_b_id})
                ].copy()
            else:
                lic_devices = pd.DataFrame()
            lic_metrics = _build_device_metrics(lic_devices)
            lic_mw_class = _classify_microwave_band(
                lic_metrics.get("freq_low_mhz") if isinstance(lic_metrics.get("freq_low_mhz"), float) else None,
                lic_metrics.get("freq_high_mhz") if isinstance(lic_metrics.get("freq_high_mhz"), float) else None,
            )
            lic_info = lic_status_lookup.get(lic_no, {})
            lic_days = lic_info.get("days_to_expiry")
            renewal_risk_lic = _renewal_risk_from_days(lic_days if isinstance(lic_days, int) else None)
            licence_rows.append(
                {
                    "link_fact_id": link_fact_id,
                    "licence_no": lic_no,
                    "mapping_status": lic_mapping_status,
                    "confidence": lic_conf,
                    "mapping_confidence_score": lic_score,
                    "inferred_client_no": _join_unique(lic_sub["inferred_client_no"].fillna("").astype(str).tolist())
                    if "inferred_client_no" in lic_sub.columns
                    else "",
                    "inferred_client_name": _join_unique(lic_sub["inferred_client_name"].fillna("").astype(str).tolist())
                    if "inferred_client_name" in lic_sub.columns
                    else "",
                    "expiry_date": str(lic_info.get("expiry_date", "")),
                    "days_to_expiry": lic_days if isinstance(lic_days, int) else "",
                    "expiry_bucket": str(lic_info.get("expiry_bucket", "")),
                    "renewal_risk": renewal_risk_lic,
                    "channel_count": lic_metrics.get("channel_count", 0),
                    "freq_low_mhz": lic_metrics.get("freq_low_mhz"),
                    "freq_high_mhz": lic_metrics.get("freq_high_mhz"),
                    "bandwidth_set_mhz": lic_metrics.get("bandwidth_set_mhz", ""),
                    "polarisation_set": lic_metrics.get("polarisation_set", ""),
                    "mw_above_5ghz": lic_mw_class.get("mw_above_5ghz", 0),
                    "mw_band_nominal_ghz": lic_mw_class.get("mw_band_nominal_ghz", ""),
                    "mw_band_class": lic_mw_class.get("mw_band_class", ""),
                    "mw_band_profile": lic_mw_class.get("mw_band_profile", ""),
                    "mw_classification_confidence": lic_mw_class.get("mw_classification_confidence", 0.0),
                }
            )

    return pd.DataFrame(link_rows, columns=link_cols), pd.DataFrame(licence_rows, columns=lic_cols)


def _build_site_intel_table(
    conn: sqlite3.Connection,
    *,
    prefix: str,
    link_fact_df: pd.DataFrame,
    device_status_df: pd.DataFrame,
) -> pd.DataFrame:
    out_cols = [
        "site_id",
        "antenna_count",
        "unique_azimuth_count",
        "azimuth_spread_deg",
        "dominant_bands",
        "polarisation_mix",
        "avg_height_m",
        "max_height_m",
        "active_link_degree",
        "hub_score",
        "single_point_of_failure_flag",
        "co_channel_density",
        "congestion_risk",
        "inferred_client_no",
        "inferred_client_name",
    ]
    site_lookup = _build_site_lookup(conn, prefix=prefix)
    all_sites = set(site_lookup.keys())
    dev_df = device_status_df.copy() if not device_status_df.empty else pd.DataFrame()
    if not dev_df.empty:
        dev_site_col = _pick_existing_column(list(dev_df.columns), SITE_ID_CANDIDATES + ["SITE_ID"])
        if dev_site_col:
            dev_df[dev_site_col] = dev_df[dev_site_col].fillna("").astype(str).str.strip()
            all_sites.update([x for x in dev_df[dev_site_col].tolist() if x])
    else:
        dev_site_col = None

    degree_by_site: Dict[str, int] = {}
    if not link_fact_df.empty and {"site_a_id", "site_b_id"}.issubset(set(link_fact_df.columns)):
        for _, row in link_fact_df.iterrows():
            site_a = str(row.get("site_a_id", "")).strip()
            site_b = str(row.get("site_b_id", "")).strip()
            if site_a:
                degree_by_site[site_a] = degree_by_site.get(site_a, 0) + 1
            if site_b:
                degree_by_site[site_b] = degree_by_site.get(site_b, 0) + 1

    max_degree = max(degree_by_site.values()) if degree_by_site else 0
    rows: List[Dict[str, object]] = []

    ant_col = _pick_existing_column(list(dev_df.columns), ["ANTENNA_ID"]) if not dev_df.empty else None
    az_col = _pick_existing_column(list(dev_df.columns), ["AZIMUTH", "BEARING"]) if not dev_df.empty else None
    height_col = _pick_existing_column(list(dev_df.columns), ["HEIGHT", "ANTENNA_HEIGHT"]) if not dev_df.empty else None
    freq_col = _pick_existing_column(
        list(dev_df.columns),
        ["frequency_mhz_norm", "FREQUENCY_MHZ_NORM", "FREQUENCY", "CARRIER_FREQ", "CENTER_FREQUENCY"],
    ) if not dev_df.empty else None
    pol_col = _pick_existing_column(list(dev_df.columns), ["POLARISATION", "POLARIZATION", "POL"]) if not dev_df.empty else None
    client_no_col = _pick_existing_column(list(dev_df.columns), ["inferred_client_no"]) if not dev_df.empty else None
    client_name_col = _pick_existing_column(list(dev_df.columns), ["inferred_client_name"]) if not dev_df.empty else None

    for site_id in sorted(all_sites):
        sub = dev_df[dev_df[dev_site_col].eq(site_id)].copy() if (not dev_df.empty and dev_site_col) else pd.DataFrame()

        antenna_count = 0
        if not sub.empty and ant_col:
            vals = sub[ant_col].fillna("").astype(str).str.strip()
            antenna_count = len(set([x for x in vals.tolist() if x]))

        azimuth_vals: List[float] = []
        if not sub.empty and az_col:
            for raw in sub[az_col].tolist():
                v = _safe_float(raw)
                if v is not None:
                    azimuth_vals.append(v % 360.0)
        unique_azimuth_count = len(set([round(x, 1) for x in azimuth_vals]))
        azimuth_spread_deg: Optional[float] = None
        if azimuth_vals:
            uniq = sorted(set([float(round(x, 4)) for x in azimuth_vals]))
            if len(uniq) == 1:
                azimuth_spread_deg = 0.0
            else:
                extended = uniq + [uniq[0] + 360.0]
                gaps = [extended[i + 1] - extended[i] for i in range(len(uniq))]
                max_gap = max(gaps) if gaps else 360.0
                azimuth_spread_deg = max(0.0, 360.0 - max_gap)

        height_vals: List[float] = []
        if not sub.empty and height_col:
            for raw in sub[height_col].tolist():
                v = _safe_float(raw)
                if v is not None:
                    height_vals.append(v)
        avg_height_m = round(float(sum(height_vals) / len(height_vals)), 2) if height_vals else None
        max_height_m = max(height_vals) if height_vals else None

        freq_vals: List[float] = []
        if not sub.empty and freq_col:
            for raw in sub[freq_col].tolist():
                v = _safe_float(raw)
                if v is not None and v > 0:
                    freq_vals.append(v)
        dominant_bands = ""
        if freq_vals:
            band_count: Dict[str, int] = {}
            for f in freq_vals:
                b = _frequency_band_label(f)
                if b:
                    band_count[b] = band_count.get(b, 0) + 1
            dominant_bands = ",".join(
                [k for k, _ in sorted(band_count.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
            )

        polarisation_mix = ""
        if not sub.empty and pol_col:
            pol_count: Dict[str, int] = {}
            for raw in sub[pol_col].fillna("").astype(str).str.strip().str.upper().tolist():
                if not raw:
                    continue
                pol_count[raw] = pol_count.get(raw, 0) + 1
            polarisation_mix = ",".join(
                [f"{k}:{v}" for k, v in sorted(pol_count.items(), key=lambda kv: (-kv[1], kv[0]))]
            )

        active_link_degree = int(degree_by_site.get(site_id, 0))
        hub_score = round((100.0 * active_link_degree / max_degree), 2) if max_degree > 0 else 0.0
        single_point_of_failure_flag = 1 if active_link_degree <= 1 and active_link_degree > 0 else 0

        co_channel_density = 0.0
        if freq_vals:
            freq_bucket_count: Dict[float, int] = {}
            for f in freq_vals:
                key = round(f, 3)
                freq_bucket_count[key] = freq_bucket_count.get(key, 0) + 1
            duplicate_channels = sum(max(c - 1, 0) for c in freq_bucket_count.values())
            co_channel_density = round(float(duplicate_channels / max(len(freq_vals), 1)), 4)
        if co_channel_density >= 0.35:
            congestion_risk = "high"
        elif co_channel_density >= 0.15:
            congestion_risk = "medium"
        else:
            congestion_risk = "low"

        inferred_client_no = ""
        if not sub.empty and client_no_col:
            inferred_client_no = _join_unique(sub[client_no_col].fillna("").astype(str).tolist())
        inferred_client_name = ""
        if not sub.empty and client_name_col:
            inferred_client_name = _join_unique(sub[client_name_col].fillna("").astype(str).tolist())

        rows.append(
            {
                "site_id": site_id,
                "antenna_count": antenna_count,
                "unique_azimuth_count": unique_azimuth_count,
                "azimuth_spread_deg": azimuth_spread_deg,
                "dominant_bands": dominant_bands,
                "polarisation_mix": polarisation_mix,
                "avg_height_m": avg_height_m,
                "max_height_m": max_height_m,
                "active_link_degree": active_link_degree,
                "hub_score": hub_score,
                "single_point_of_failure_flag": single_point_of_failure_flag,
                "co_channel_density": co_channel_density,
                "congestion_risk": congestion_risk,
                "inferred_client_no": inferred_client_no,
                "inferred_client_name": inferred_client_name,
            }
        )
    return pd.DataFrame(rows, columns=out_cols)


def _build_inferred_links_table(
    conn: sqlite3.Connection,
    *,
    prefix: str,
    site_reconcile_df: pd.DataFrame,
    client_lookup: Dict[str, str],
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    out_cols = [
        "inferred_link_id",
        "licence_no",
        "inferred_client_no",
        "inferred_client_name",
        "site_a_id",
        "site_b_id",
        "site_count",
        "confidence",
        "inference_method",
        "internal_link_id",
        "mapping_status",
        "mapping_note",
    ]
    unresolved_cols = ["entity_type", "entity_key", "issue_code", "severity", "detail"]
    if not _table_exists(conn, f"{prefix}_site_clients"):
        return pd.DataFrame(columns=out_cols), pd.DataFrame(columns=unresolved_cols)

    site_clients = pd.read_sql_query(f'SELECT * FROM "{prefix}_site_clients"', conn)
    sc_cols = list(site_clients.columns)
    site_col = _pick_existing_column(sc_cols, SITE_ID_CANDIDATES) or _pick_existing_column(sc_cols, ["SITE_ID"])
    licence_col = _pick_existing_column(sc_cols, LICENCE_NO_CANDIDATES) or _pick_existing_column(sc_cols, ["LICENCE_NO"])
    client_col = _pick_existing_column(sc_cols, CLIENT_NO_CANDIDATES + ["CLIENT_NO"])
    if not site_col or not licence_col:
        return pd.DataFrame(columns=out_cols), pd.DataFrame(columns=unresolved_cols)

    if _table_exists(conn, OPS_LINK_REF_TABLE):
        link_ref_df = pd.read_sql_query(f'SELECT * FROM "{OPS_LINK_REF_TABLE}"', conn)
    else:
        link_ref_df = _canonical_link_ref_df(pd.DataFrame())
    if link_ref_df.empty:
        link_ref_df = _canonical_link_ref_df(pd.DataFrame())

    internal_to_acma: Dict[str, str] = {}
    if not site_reconcile_df.empty:
        for _, row in site_reconcile_df.iterrows():
            if str(row.get("status", "")) != "mapped":
                continue
            internal_id = str(row.get("internal_site_id", "")).strip()
            matched_id = str(row.get("matched_acma_site_id", "")).strip()
            if internal_id and matched_id:
                internal_to_acma[internal_id] = matched_id

    grouped = (
        site_clients.assign(
            _site=site_clients[site_col].fillna("").astype(str).str.strip(),
            _lic=site_clients[licence_col].fillna("").astype(str).str.strip(),
        )
        .query("_site != '' and _lic != ''")
        .groupby("_lic")["_site"]
        .apply(lambda s: sorted(set(s.tolist())))
    )
    lic_client_map = _infer_clients_from_site_clients(
        site_clients,
        licence_col=licence_col,
        client_col=client_col or "CLIENT_NO",
    ) if client_col else {}

    rows: List[Dict[str, object]] = []
    unresolved: List[Dict[str, str]] = []
    inferred_idx = 1
    mapped_internal_link_ids: Set[str] = set()

    for licence_no, sites in grouped.items():
        licence_key = str(licence_no)
        site_count = len(sites)
        site_a = sites[0] if site_count >= 1 else ""
        site_b = sites[1] if site_count >= 2 else ""
        inferred_client_no = lic_client_map.get(licence_key, "")
        inferred_client_name = _map_client_names(inferred_client_no, client_lookup)

        confidence = "low"
        inference_method = "licence_site_grouping"
        internal_link_id = ""
        mapping_status = "unmapped"
        mapping_note = ""

        if site_count == 2:
            confidence = "medium"
            exact_lic_matches = link_ref_df[
                link_ref_df["licence_no"].fillna("").astype(str).str.strip() == str(licence_no)
            ]
            if len(exact_lic_matches) == 1:
                internal_link_id = str(exact_lic_matches.iloc[0]["internal_link_id"])
                mapping_status = "mapped"
                mapping_note = "Matched internal link by licence number."
                confidence = "high"
            elif len(exact_lic_matches) > 1:
                mapping_status = "ambiguous"
                mapping_note = "Multiple internal links share this licence number."
                confidence = "low"
            else:
                endpoint_acma_matches = link_ref_df[
                    (
                        (link_ref_df["site_a_acma_id"].astype(str).str.strip() == site_a)
                        & (link_ref_df["site_b_acma_id"].astype(str).str.strip() == site_b)
                    )
                    | (
                        (link_ref_df["site_a_acma_id"].astype(str).str.strip() == site_b)
                        & (link_ref_df["site_b_acma_id"].astype(str).str.strip() == site_a)
                    )
                ]
                if len(endpoint_acma_matches) == 1:
                    internal_link_id = str(endpoint_acma_matches.iloc[0]["internal_link_id"])
                    mapping_status = "mapped"
                    mapping_note = "Matched internal link by ACMA endpoints."
                    confidence = "high"
                elif len(endpoint_acma_matches) > 1:
                    mapping_status = "ambiguous"
                    mapping_note = "Multiple internal links match ACMA endpoints."
                    confidence = "low"
                else:
                    endpoint_internal_matches: List[str] = []
                    for _, ref_row in link_ref_df.iterrows():
                        a_internal = str(ref_row.get("site_a_internal_id", "")).strip()
                        b_internal = str(ref_row.get("site_b_internal_id", "")).strip()
                        a_mapped = internal_to_acma.get(a_internal, "")
                        b_mapped = internal_to_acma.get(b_internal, "")
                        if {a_mapped, b_mapped} == {site_a, site_b} and a_mapped and b_mapped:
                            endpoint_internal_matches.append(str(ref_row.get("internal_link_id", "")).strip())
                    endpoint_internal_matches = [x for x in endpoint_internal_matches if x]
                    if len(endpoint_internal_matches) == 1:
                        internal_link_id = endpoint_internal_matches[0]
                        mapping_status = "mapped"
                        mapping_note = "Matched internal link by internal endpoint mapping."
                    elif len(endpoint_internal_matches) > 1:
                        mapping_status = "ambiguous"
                        mapping_note = "Multiple internal links match via internal endpoints."
                    else:
                        mapping_note = "No matching internal link reference."
        elif site_count < 2:
            mapping_status = "ambiguous"
            mapping_note = "Licence has fewer than two unique sites."
        else:
            mapping_status = "ambiguous"
            mapping_note = "Licence spans more than two sites."

        if internal_link_id:
            mapped_internal_link_ids.add(internal_link_id)

        rows.append(
            {
                "inferred_link_id": f"LNK_{inferred_idx:06d}",
                "licence_no": licence_key,
                "inferred_client_no": inferred_client_no,
                "inferred_client_name": inferred_client_name,
                "site_a_id": site_a if site_count >= 1 else "",
                "site_b_id": site_b if site_count >= 2 else "",
                "site_count": site_count,
                "confidence": confidence,
                "inference_method": inference_method,
                "internal_link_id": internal_link_id,
                "mapping_status": mapping_status,
                "mapping_note": mapping_note,
            }
        )
        inferred_idx += 1

        if mapping_status != "mapped":
            unresolved.append(
                {
                    "entity_type": "inferred_link",
                    "entity_key": str(licence_no),
                    "issue_code": f"link_{mapping_status}",
                    "severity": "medium",
                    "detail": mapping_note,
                }
            )

    for _, row in link_ref_df.iterrows():
        internal_link_id = str(row.get("internal_link_id", "")).strip()
        if not internal_link_id:
            continue
        if internal_link_id not in mapped_internal_link_ids:
            unresolved.append(
                {
                    "entity_type": "link_ref",
                    "entity_key": internal_link_id,
                    "issue_code": "internal_link_unmapped",
                    "severity": "medium",
                    "detail": "Internal link reference not matched to inferred ACMA link.",
                }
            )

    return pd.DataFrame(rows, columns=out_cols), pd.DataFrame(unresolved, columns=unresolved_cols)


def _build_licence_status_table(
    conn: sqlite3.Connection,
    *,
    prefix: str,
    inferred_link_df: pd.DataFrame,
    client_lookup: Dict[str, str],
) -> pd.DataFrame:
    out_cols = [
        "licence_no",
        "inferred_client_no",
        "inferred_client_name",
        "expiry_raw",
        "expiry_date",
        "days_to_expiry",
        "expiry_bucket",
        "mapping_status",
        "inferred_links",
        "mapped_links",
        "internal_link_ids",
    ]
    if not _table_exists(conn, f"{prefix}_licence"):
        return pd.DataFrame(columns=out_cols)

    lic_df = pd.read_sql_query(f'SELECT * FROM "{prefix}_licence"', conn)
    lic_cols = list(lic_df.columns)
    licence_col = _pick_existing_column(lic_cols, LICENCE_NO_CANDIDATES + ["LICENCE_NO"])
    if not licence_col:
        return pd.DataFrame(columns=out_cols)
    lic_client_col = _pick_existing_column(lic_cols, CLIENT_NO_CANDIDATES + ["CLIENT_NO"])

    expiry_col = _pick_existing_column(
        lic_cols,
        [
            "DATE_OF_EXPIRY",
            "DATE_EXPIRY",
            "EXPIRY_DATE",
            "EXPIRY",
            "EXP_DATE",
            "END_DATE",
            "LICENCE_END_DATE",
            "EXPIRY_DT",
        ],
    )
    now = pd.Timestamp.now(tz="UTC").normalize()
    data = []

    link_group = (
        inferred_link_df.groupby("licence_no")
        if not inferred_link_df.empty and "licence_no" in inferred_link_df.columns
        else None
    )

    unique_lic = lic_df[[licence_col]].drop_duplicates().copy()
    unique_lic[licence_col] = unique_lic[licence_col].fillna("").astype(str).str.strip()
    unique_lic = unique_lic[unique_lic[licence_col] != ""]

    expiry_map: Dict[str, str] = {}
    if expiry_col:
        temp = lic_df[[licence_col, expiry_col]].copy()
        temp[licence_col] = temp[licence_col].fillna("").astype(str).str.strip()
        temp[expiry_col] = temp[expiry_col].fillna("").astype(str).str.strip()
        for _, row in temp.iterrows():
            lic_no = str(row[licence_col]).strip()
            if lic_no and lic_no not in expiry_map and str(row[expiry_col]).strip():
                expiry_map[lic_no] = str(row[expiry_col]).strip()

    for _, row in unique_lic.iterrows():
        licence_no = str(row[licence_col]).strip()
        expiry_raw = expiry_map.get(licence_no, "")
        expiry_ts = _parse_expiry_timestamp(expiry_raw)
        days = None
        expiry_date = ""
        if pd.notna(expiry_ts):
            expiry_date = str(expiry_ts.date())
            try:
                days = int((expiry_ts.normalize() - now).days)
            except Exception:
                days = None

        if days is None:
            bucket = "unknown"
        elif days < 0:
            bucket = "expired"
        elif days <= 30:
            bucket = "0-30d"
        elif days <= 90:
            bucket = "31-90d"
        elif days <= 180:
            bucket = "91-180d"
        else:
            bucket = ">180d"

        inferred_links = 0
        mapped_links = 0
        internal_link_ids = ""
        inferred_client_no = ""
        inferred_client_name = ""
        if link_group is not None and licence_no in link_group.groups:
            sub = link_group.get_group(licence_no)
            inferred_links = len(sub)
            mapped_sub = sub[sub["mapping_status"].astype(str).str.lower().eq("mapped")]
            mapped_links = len(mapped_sub)
            ids = [str(x).strip() for x in mapped_sub["internal_link_id"].tolist() if str(x).strip()]
            internal_link_ids = ",".join(sorted(set(ids)))
            client_parts = (
                sub["inferred_client_no"].fillna("").astype(str).str.strip().tolist()
                if "inferred_client_no" in sub.columns
                else []
            )
            flat_clients: List[str] = []
            for part in client_parts:
                for item in str(part).split(","):
                    item = item.strip()
                    if item:
                        flat_clients.append(item)
            if flat_clients:
                inferred_client_no = ",".join(sorted(set(flat_clients)))
                inferred_client_name = _map_client_names(inferred_client_no, client_lookup)
        if not inferred_client_no and lic_client_col:
            candidates = (
                lic_df.loc[
                    lic_df[licence_col].fillna("").astype(str).str.strip().eq(licence_no),
                    lic_client_col,
                ]
                .fillna("")
                .astype(str)
                .str.strip()
            )
            values = sorted(set([x for x in candidates.tolist() if x]))
            if values:
                inferred_client_no = ",".join(values)
                inferred_client_name = _map_client_names(inferred_client_no, client_lookup)

        if mapped_links > 0:
            mapping_status = "mapped"
        elif inferred_links > 0:
            mapping_status = "inferred_only"
        else:
            mapping_status = "unmapped"

        data.append(
            {
                "licence_no": licence_no,
                "inferred_client_no": inferred_client_no,
                "inferred_client_name": inferred_client_name,
                "expiry_raw": expiry_raw,
                "expiry_date": expiry_date,
                "days_to_expiry": "" if days is None else days,
                "expiry_bucket": bucket,
                "mapping_status": mapping_status,
                "inferred_links": inferred_links,
                "mapped_links": mapped_links,
                "internal_link_ids": internal_link_ids,
            }
        )
    return pd.DataFrame(data, columns=out_cols)


def _choose_device_table_name(conn: sqlite3.Connection, *, prefix: str) -> Optional[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name GLOB ? ORDER BY name",
        (f"{prefix}_*",),
    ).fetchall()
    names = [str(r[0]) for r in rows if r and r[0] is not None]
    preferred = [f"{prefix}_device_details", f"{prefix}_device"]
    for p in preferred:
        if p in names:
            return p
    for n in names:
        if "device" in n.lower():
            return n
    return None


def _build_licence_context_lookup(conn: sqlite3.Connection, *, prefix: str) -> Dict[str, Dict[str, str]]:
    table_name = f"{prefix}_licence"
    if not _table_exists(conn, table_name):
        return {}
    lic_df = pd.read_sql_query(f'SELECT * FROM "{table_name}"', conn)
    if lic_df.empty:
        return {}
    cols = list(lic_df.columns)
    lic_no_col = _pick_existing_column(cols, LICENCE_NO_CANDIDATES + ["LICENCE_NO"])
    if not lic_no_col:
        return {}
    lic_type_col = _pick_existing_column(
        cols,
        [
            "LICENCE_TYPE_NAME",
            "LICENCE_TYPE",
            "LICENCE_CLASS",
            "TYPE",
        ],
    )
    lic_cat_col = _pick_existing_column(
        cols,
        [
            "LICENCE_CATEGORY_NAME",
            "LICENCE_CATEGORY",
            "CATEGORY",
            "CATEGORY_NAME",
        ],
    )
    service_col = _pick_existing_column(cols, ["SV_ID", "SERVICE_ID"])
    subservice_col = _pick_existing_column(cols, ["SS_ID", "SUBSERVICE_ID"])
    out: Dict[str, Dict[str, str]] = {}
    for _, row in lic_df.iterrows():
        lic_no = str(row.get(lic_no_col, "")).strip()
        if not lic_no:
            continue
        if lic_no not in out:
            out[lic_no] = {
                "licence_type_name": "",
                "licence_category_name": "",
                "service_id": "",
                "subservice_id": "",
            }
        if lic_type_col and not out[lic_no]["licence_type_name"]:
            out[lic_no]["licence_type_name"] = str(row.get(lic_type_col, "")).strip()
        if lic_cat_col and not out[lic_no]["licence_category_name"]:
            out[lic_no]["licence_category_name"] = str(row.get(lic_cat_col, "")).strip()
        if service_col and not out[lic_no]["service_id"]:
            out[lic_no]["service_id"] = str(row.get(service_col, "")).strip()
        if subservice_col and not out[lic_no]["subservice_id"]:
            out[lic_no]["subservice_id"] = str(row.get(subservice_col, "")).strip()
    return out


def _classify_device_status_rows(
    conn: sqlite3.Connection,
    *,
    prefix: str,
    device_df: pd.DataFrame,
) -> pd.DataFrame:
    def _drop_case_variant_columns(df: pd.DataFrame, canonical_name: str) -> pd.DataFrame:
        canonical_upper = str(canonical_name).strip().upper()
        drop_cols = [
            c
            for c in list(df.columns)
            if str(c).strip().upper() == canonical_upper and str(c) != canonical_name
        ]
        if drop_cols:
            return df.drop(columns=drop_cols)
        return df

    out = device_df.copy()
    derived_cols = [
        "frequency_mhz_norm",
        "bandwidth_mhz_norm",
        "bandwidth_norm_source",
        "emission_bandwidth_mhz",
        "bandwidth_emission_relative_error",
        "service_id_context",
        "subservice_id_context",
        "nature_of_service_id",
        "licence_type_name",
        "licence_category_name",
        "radio_usage_class",
        "radio_usage_family",
        "radio_usage_subclass",
        "radio_usage_confidence",
        "radio_usage_rationale",
        "radio_usage_rule_hits",
        "mobile_operator_guess",
        "mobile_band_label",
        "mobile_generation_guess",
        "mobile_layer_profile",
        "mobile_duplex_mode",
        "mobile_tech_confidence",
        "mobile_tech_rationale",
        "radio_usage_classifier_source",
        "radio_usage_classifier_version",
    ]
    for col_name in derived_cols:
        out = _drop_case_variant_columns(out, col_name)

    if out.empty:
        for col in derived_cols:
            out[col] = []
        return out

    cols = list(out.columns)
    lic_col = _pick_existing_column(cols, LICENCE_NO_CANDIDATES + ["LICENCE_NO"])
    freq_col = _pick_existing_column(cols, ["FREQUENCY", "CARRIER_FREQ", "CENTER_FREQUENCY", "RF_FREQUENCY"])
    bw_col = _pick_existing_column(cols, ["BANDWIDTH", "CHANNEL_BANDWIDTH", "BW_MHZ", "BW"])
    class_col = _pick_existing_column(cols, ["CLASS_OF_STATION_CODE", "STATION_CLASS_CODE", "CLASS_CODE"])
    dev_type_col = _pick_existing_column(cols, ["DEVICE_TYPE", "ROLE", "TX_RX"])
    equip_col = _pick_existing_column(cols, ["EQUIPMENT_BAND", "BAND", "BAND_NAME", "SYSTEM_TYPE"])
    emission_col = _pick_existing_column(cols, ["EMISSION"])
    sv_col = _pick_existing_column(cols, ["SV_ID", "SERVICE_ID"])
    ss_col = _pick_existing_column(cols, ["SS_ID", "SUBSERVICE_ID"])
    nature_col = _pick_existing_column(cols, ["NATURE_OF_SERVICE_ID", "NATURE_OF_SERVICE", "NOS_ID"])
    sa_col = _pick_existing_column(cols, ["SA_ID", "SATELLITE_ID"])
    client_name_col = _pick_existing_column(cols, ["inferred_client_name"])

    lic_context = _build_licence_context_lookup(conn, prefix=prefix)

    freq_norms: List[object] = []
    bw_norms: List[object] = []
    bw_norm_sources: List[str] = []
    emission_bw_norms: List[object] = []
    bw_emission_errs: List[object] = []
    service_ids: List[str] = []
    subservice_ids: List[str] = []
    nature_ids: List[str] = []
    lic_types: List[str] = []
    lic_cats: List[str] = []
    usage_classes: List[str] = []
    usage_family: List[str] = []
    usage_subclass: List[str] = []
    usage_conf: List[float] = []
    usage_rationale: List[str] = []
    usage_rule_hits: List[str] = []
    mobile_operator: List[str] = []
    mobile_band: List[str] = []
    mobile_generation: List[str] = []
    mobile_layer: List[str] = []
    mobile_duplex: List[str] = []
    mobile_conf: List[float] = []
    mobile_rationale: List[str] = []
    usage_sources: List[str] = []
    usage_versions: List[str] = []

    for _, row in out.iterrows():
        lic_no = str(row.get(lic_col, "")).strip() if lic_col else ""
        ctx = lic_context.get(lic_no, {})
        lic_type = str(ctx.get("licence_type_name", "")).strip()
        lic_cat = str(ctx.get("licence_category_name", "")).strip()
        service_id = (
            str(row.get(sv_col, "")).strip()
            if sv_col and str(row.get(sv_col, "")).strip()
            else str(ctx.get("service_id", "")).strip()
        )
        subservice_id = (
            str(row.get(ss_col, "")).strip()
            if ss_col and str(row.get(ss_col, "")).strip()
            else str(ctx.get("subservice_id", "")).strip()
        )
        nature_id = str(row.get(nature_col, "")).strip() if nature_col else ""
        sat_id = str(row.get(sa_col, "")).strip() if sa_col else ""
        freq_norm = normalize_frequency_mhz(row.get(freq_col, "")) if freq_col else None
        emission = str(row.get(emission_col, "")).strip() if emission_col else ""
        bw_norm_detail = normalize_bandwidth_mhz_details(
            row.get(bw_col, "") if bw_col else "",
            emission=emission,
        )
        bw_norm = bw_norm_detail.bandwidth_mhz

        classified = classify_radio_usage(
            frequency_mhz=freq_norm,
            bandwidth_mhz=bw_norm,
            emission=emission,
            service_id=service_id,
            subservice_id=subservice_id,
            nature_of_service_id=nature_id,
            has_satellite_id=bool(sat_id),
            licence_type_name=lic_type,
            licence_category_name=lic_cat,
            class_of_station_code=str(row.get(class_col, "")).strip() if class_col else "",
            inferred_client_name=str(row.get(client_name_col, "")).strip() if client_name_col else "",
            device_type=str(row.get(dev_type_col, "")).strip() if dev_type_col else "",
            equipment_band=str(row.get(equip_col, "")).strip() if equip_col else "",
        )
        mobile_profile = infer_mobile_technology_profile(
            frequency_mhz=freq_norm,
            bandwidth_mhz=bw_norm,
            usage_class=classified.usage_class,
            class_of_station_code=str(row.get(class_col, "")).strip() if class_col else "",
            inferred_client_name=str(row.get(client_name_col, "")).strip() if client_name_col else "",
            equipment_band=str(row.get(equip_col, "")).strip() if equip_col else "",
            licence_type_name=lic_type,
            licence_category_name=lic_cat,
        )
        freq_norms.append("" if freq_norm is None else round(freq_norm, 6))
        bw_norms.append("" if bw_norm is None else round(bw_norm, 6))
        bw_norm_sources.append(bw_norm_detail.source)
        emission_bw_norms.append(
            "" if bw_norm_detail.emission_bandwidth_mhz is None else round(bw_norm_detail.emission_bandwidth_mhz, 6)
        )
        bw_emission_errs.append(
            "" if bw_norm_detail.relative_error is None else round(bw_norm_detail.relative_error, 6)
        )
        service_ids.append(service_id)
        subservice_ids.append(subservice_id)
        nature_ids.append(nature_id)
        lic_types.append(lic_type)
        lic_cats.append(lic_cat)
        usage_classes.append(classified.usage_class)
        usage_family.append(classified.usage_family)
        usage_subclass.append(classified.usage_subclass)
        usage_conf.append(classified.confidence)
        usage_rationale.append(classified.rationale)
        usage_rule_hits.append(classified.rule_hits)
        mobile_operator.append(mobile_profile.operator_group)
        mobile_band.append(mobile_profile.band_label)
        mobile_generation.append(mobile_profile.generation_guess)
        mobile_layer.append(mobile_profile.layer_profile)
        mobile_duplex.append(mobile_profile.duplex_mode)
        mobile_conf.append(mobile_profile.tech_confidence)
        mobile_rationale.append(mobile_profile.rationale)
        usage_sources.append(CLASSIFIER_SOURCE)
        usage_versions.append(CLASSIFIER_VERSION)

    out["frequency_mhz_norm"] = freq_norms
    out["bandwidth_mhz_norm"] = bw_norms
    out["bandwidth_norm_source"] = bw_norm_sources
    out["emission_bandwidth_mhz"] = emission_bw_norms
    out["bandwidth_emission_relative_error"] = bw_emission_errs
    out["service_id_context"] = service_ids
    out["subservice_id_context"] = subservice_ids
    out["nature_of_service_id"] = nature_ids
    out["licence_type_name"] = lic_types
    out["licence_category_name"] = lic_cats
    out["radio_usage_class"] = usage_classes
    out["radio_usage_family"] = usage_family
    out["radio_usage_subclass"] = usage_subclass
    out["radio_usage_confidence"] = usage_conf
    out["radio_usage_rationale"] = usage_rationale
    out["radio_usage_rule_hits"] = usage_rule_hits
    out["mobile_operator_guess"] = mobile_operator
    out["mobile_band_label"] = mobile_band
    out["mobile_generation_guess"] = mobile_generation
    out["mobile_layer_profile"] = mobile_layer
    out["mobile_duplex_mode"] = mobile_duplex
    out["mobile_tech_confidence"] = mobile_conf
    out["mobile_tech_rationale"] = mobile_rationale
    out["radio_usage_classifier_source"] = usage_sources
    out["radio_usage_classifier_version"] = usage_versions
    return out


def _build_radio_classification_table(device_status_df: pd.DataFrame) -> pd.DataFrame:
    out_cols = [
        "device_key",
        "device_id",
        "licence_no",
        "site_id",
        "inferred_client_no",
        "inferred_client_name",
        "class_of_station_code",
        "frequency_mhz_norm",
        "bandwidth_mhz_norm",
        "bandwidth_norm_source",
        "emission_bandwidth_mhz",
        "bandwidth_emission_relative_error",
        "service_id_context",
        "subservice_id_context",
        "nature_of_service_id",
        "licence_type_name",
        "licence_category_name",
        "radio_usage_class",
        "radio_usage_family",
        "radio_usage_subclass",
        "radio_usage_confidence",
        "radio_usage_rationale",
        "radio_usage_rule_hits",
        "mobile_operator_guess",
        "mobile_band_label",
        "mobile_generation_guess",
        "mobile_layer_profile",
        "mobile_duplex_mode",
        "mobile_tech_confidence",
        "mobile_tech_rationale",
        "classifier_source",
        "classifier_version",
    ]
    if device_status_df.empty:
        return pd.DataFrame(columns=out_cols)

    df = device_status_df.copy()
    cols = list(df.columns)
    dev_id_col = _pick_existing_column(cols, ["DEVICE_ID", "SDD_ID", "DEVICE_REGISTRATION_IDENTIFIER"])
    lic_col = _pick_existing_column(cols, LICENCE_NO_CANDIDATES + ["LICENCE_NO"])
    site_col = _pick_existing_column(cols, SITE_ID_CANDIDATES + ["SITE_ID"])
    class_col = _pick_existing_column(cols, ["CLASS_OF_STATION_CODE", "STATION_CLASS_CODE", "CLASS_CODE"])

    rows: List[Dict[str, object]] = []
    for idx, row in df.iterrows():
        device_id = str(row.get(dev_id_col, "")).strip() if dev_id_col else ""
        licence_no = str(row.get(lic_col, "")).strip() if lic_col else ""
        site_id = str(row.get(site_col, "")).strip() if site_col else ""
        key_parts = [p for p in [device_id, licence_no, site_id] if p]
        device_key = "|".join(key_parts) if key_parts else f"row_{idx + 1}"
        rows.append(
            {
                "device_key": device_key,
                "device_id": device_id,
                "licence_no": licence_no,
                "site_id": site_id,
                "inferred_client_no": str(row.get("inferred_client_no", "")).strip(),
                "inferred_client_name": str(row.get("inferred_client_name", "")).strip(),
                "class_of_station_code": str(row.get(class_col, "")).strip() if class_col else "",
                "frequency_mhz_norm": row.get("frequency_mhz_norm", ""),
                "bandwidth_mhz_norm": row.get("bandwidth_mhz_norm", ""),
                "bandwidth_norm_source": str(row.get("bandwidth_norm_source", "")).strip(),
                "emission_bandwidth_mhz": row.get("emission_bandwidth_mhz", ""),
                "bandwidth_emission_relative_error": row.get("bandwidth_emission_relative_error", ""),
                "service_id_context": str(row.get("service_id_context", "")).strip(),
                "subservice_id_context": str(row.get("subservice_id_context", "")).strip(),
                "nature_of_service_id": str(row.get("nature_of_service_id", "")).strip(),
                "licence_type_name": str(row.get("licence_type_name", "")).strip(),
                "licence_category_name": str(row.get("licence_category_name", "")).strip(),
                "radio_usage_class": str(row.get("radio_usage_class", "")).strip(),
                "radio_usage_family": str(row.get("radio_usage_family", "")).strip(),
                "radio_usage_subclass": str(row.get("radio_usage_subclass", "")).strip(),
                "radio_usage_confidence": row.get("radio_usage_confidence", ""),
                "radio_usage_rationale": str(row.get("radio_usage_rationale", "")).strip(),
                "radio_usage_rule_hits": str(row.get("radio_usage_rule_hits", "")).strip(),
                "mobile_operator_guess": str(row.get("mobile_operator_guess", "")).strip(),
                "mobile_band_label": str(row.get("mobile_band_label", "")).strip(),
                "mobile_generation_guess": str(row.get("mobile_generation_guess", "")).strip(),
                "mobile_layer_profile": str(row.get("mobile_layer_profile", "")).strip(),
                "mobile_duplex_mode": str(row.get("mobile_duplex_mode", "")).strip(),
                "mobile_tech_confidence": row.get("mobile_tech_confidence", ""),
                "mobile_tech_rationale": str(row.get("mobile_tech_rationale", "")).strip(),
                "classifier_source": str(row.get("radio_usage_classifier_source", "")).strip(),
                "classifier_version": str(row.get("radio_usage_classifier_version", "")).strip(),
            }
        )
    return pd.DataFrame(rows, columns=out_cols)


def _build_device_status_table(
    conn: sqlite3.Connection,
    *,
    prefix: str,
    client_lookup: Dict[str, str],
) -> pd.DataFrame:
    device_table = _choose_device_table_name(conn, prefix=prefix)
    if not device_table:
        return pd.DataFrame(columns=["inferred_client_no", "inferred_client_name"])
    device_df = pd.read_sql_query(f'SELECT * FROM "{device_table}"', conn)
    if device_df.empty:
        out = device_df.copy()
        out["inferred_client_no"] = ""
        out["inferred_client_name"] = ""
        return out

    cols = list(device_df.columns)
    dev_lic_col = _pick_existing_column(cols, LICENCE_NO_CANDIDATES + ["LICENCE_NO"])
    dev_site_col = _pick_existing_column(cols, SITE_ID_CANDIDATES + ["SITE_ID"])

    lic_client_map: Dict[str, str] = {}
    if _table_exists(conn, OPS_LICENCE_STATUS_TABLE):
        lic_status = pd.read_sql_query(
            f'SELECT licence_no, inferred_client_no FROM "{OPS_LICENCE_STATUS_TABLE}"',
            conn,
        )
        for _, row in lic_status.iterrows():
            lic_no = str(row.get("licence_no", "")).strip()
            client_no = str(row.get("inferred_client_no", "")).strip()
            if lic_no and client_no:
                lic_client_map[lic_no] = client_no

    site_client_map: Dict[str, str] = {}
    if _table_exists(conn, f"{prefix}_site_clients"):
        site_clients = pd.read_sql_query(f'SELECT * FROM "{prefix}_site_clients"', conn)
        sc_cols = list(site_clients.columns)
        sc_site_col = _pick_existing_column(sc_cols, SITE_ID_CANDIDATES + ["SITE_ID"])
        sc_client_col = _pick_existing_column(sc_cols, CLIENT_NO_CANDIDATES + ["CLIENT_NO"])
        if sc_site_col and sc_client_col:
            grouped = (
                site_clients.assign(
                    _site=site_clients[sc_site_col].fillna("").astype(str).str.strip(),
                    _client=site_clients[sc_client_col].fillna("").astype(str).str.strip(),
                )
                .query("_site != ''")
                .groupby("_site")["_client"]
                .apply(lambda s: ",".join(sorted(set([x for x in s.tolist() if x]))))
            )
            for site_id, client_nos in grouped.items():
                site_client_map[str(site_id)] = str(client_nos)

    out = device_df.copy()
    inferred_nos: List[str] = []
    inferred_names: List[str] = []
    for _, row in out.iterrows():
        client_no = ""
        if dev_lic_col:
            lic_no = str(row.get(dev_lic_col, "")).strip()
            if lic_no:
                client_no = lic_client_map.get(lic_no, "")
        if not client_no and dev_site_col:
            site_id = str(row.get(dev_site_col, "")).strip()
            if site_id:
                client_no = site_client_map.get(site_id, "")
        inferred_nos.append(client_no)
        inferred_names.append(_map_client_names(client_no, client_lookup))
    out["inferred_client_no"] = inferred_nos
    out["inferred_client_name"] = inferred_names
    out = _classify_device_status_rows(conn, prefix=prefix, device_df=out)
    return out


def run_ops_enrichment(
    conn: sqlite3.Connection,
    *,
    prefix: str,
    site_ref_csv: Optional[Path],
    link_ref_csv: Optional[Path],
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, int]:
    _emit(log, "Importing internal reference files...")
    ref_stats = _import_internal_reference_tables(
        conn,
        site_ref_csv=site_ref_csv,
        link_ref_csv=link_ref_csv,
        log=log,
    )
    client_lookup = _build_client_lookup(conn, prefix=prefix)

    _emit(log, "Reconciling internal sites with ACMA sites...")
    site_reconcile_df, unresolved_sites_df = _build_site_reconcile_table(conn, prefix=prefix)
    site_reconcile_df.to_sql(OPS_SITE_RECON_TABLE, conn, if_exists="replace", index=False)

    _emit(log, "Inferring links and mapping to internal link references...")
    inferred_link_df, unresolved_links_df = _build_inferred_links_table(
        conn,
        prefix=prefix,
        site_reconcile_df=site_reconcile_df,
        client_lookup=client_lookup,
    )
    inferred_link_df.to_sql(OPS_LINK_INFERRED_TABLE, conn, if_exists="replace", index=False)

    _emit(log, "Building licence mapping/expiry status table...")
    licence_status_df = _build_licence_status_table(
        conn,
        prefix=prefix,
        inferred_link_df=inferred_link_df,
        client_lookup=client_lookup,
    )
    licence_status_df.to_sql(OPS_LICENCE_STATUS_TABLE, conn, if_exists="replace", index=False)

    _emit(log, "Building device status table...")
    device_status_df = _build_device_status_table(
        conn,
        prefix=prefix,
        client_lookup=client_lookup,
    )
    device_status_df.to_sql(OPS_DEVICE_STATUS_TABLE, conn, if_exists="replace", index=False)

    _emit(log, "Classifying radio usage for device elements...")
    radio_class_df = _build_radio_classification_table(device_status_df)
    radio_class_df.to_sql(OPS_RADIO_CLASS_TABLE, conn, if_exists="replace", index=False)

    _emit(log, "Building canonical link fact and link-licence tables...")
    link_fact_df, link_licence_df = _build_link_fact_tables(
        conn,
        prefix=prefix,
        inferred_link_df=inferred_link_df,
        licence_status_df=licence_status_df,
        device_status_df=device_status_df,
    )
    link_fact_df.to_sql(OPS_LINK_FACT_TABLE, conn, if_exists="replace", index=False)
    link_licence_df.to_sql(OPS_LINK_LICENCE_TABLE, conn, if_exists="replace", index=False)

    _emit(log, "Building site intelligence table...")
    site_intel_df = _build_site_intel_table(
        conn,
        prefix=prefix,
        link_fact_df=link_fact_df,
        device_status_df=device_status_df,
    )
    site_intel_df.to_sql(OPS_SITE_INTEL_TABLE, conn, if_exists="replace", index=False)

    unresolved_cols = ["entity_type", "entity_key", "issue_code", "severity", "detail"]
    unresolved_df = pd.concat(
        [
            unresolved_sites_df if not unresolved_sites_df.empty else pd.DataFrame(columns=unresolved_cols),
            unresolved_links_df if not unresolved_links_df.empty else pd.DataFrame(columns=unresolved_cols),
        ],
        ignore_index=True,
    )
    if unresolved_df.empty:
        unresolved_df = pd.DataFrame(columns=unresolved_cols)
    unresolved_df = unresolved_df.copy()
    unresolved_df["created_at_utc"] = datetime.now(timezone.utc).isoformat()
    unresolved_df.to_sql(OPS_UNRESOLVED_TABLE, conn, if_exists="replace", index=False)

    return {
        "ops_site_refs": int(ref_stats.get("site_refs", 0)),
        "ops_link_refs": int(ref_stats.get("link_refs", 0)),
        "ops_site_reconcile": len(site_reconcile_df),
        "ops_links_inferred": len(inferred_link_df),
        "ops_licence_status": len(licence_status_df),
        "ops_device_status": len(device_status_df),
        "ops_radio_classification": len(radio_class_df),
        "ops_link_fact": len(link_fact_df),
        "ops_link_licence": len(link_licence_df),
        "ops_site_intel": len(site_intel_df),
        "ops_unresolved": len(unresolved_df),
    }


