#!/usr/bin/env python3
"""
ACMA RRL daily extract downloader + state-based subset exporter (Tasmania by default).

Option B implemented:
- Read ALL CSV columns as strings (dtype=str)
- Use low_memory=False to avoid dtype inference warnings

Added:
- Print details of the first N matching sites (default 20) from the SITE table.
- Qt GUI with manual "download + filter + save to local SQLite" flow.

Usage:
  python main.py

Dependencies:
  pip install pandas requests PySide6
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import pandas as pd
import requests

DEFAULT_URL = "https://web.acma.gov.au/rrl-updates/spectra_rrl.zip"

# Tasmania bbox fallback (lon_min, lat_min, lon_max, lat_max) including islands
DEFAULT_BBOX = (143.7, -44.25, 148.65, -39.0)

# Common SITE id column names (plus fuzzy matches)
SITE_ID_CANDIDATES = [
    "SITE_ID",
    "SITEID",
    "SITE_NO",
    "SITE_NO_",
    "SITE_NUMBER",
    "SITE",
    "PSITE_ID",
    "pSITE_ID",
]

# Common state column names
STATE_CANDIDATES = ["STATE", "STATE_ABBR", "STATE_CODE", "STATE_NAME", "SITE_STATE"]

# Common lat/lon names (for bbox fallback)
LAT_CANDIDATES = ["LATITUDE", "LAT", "SITE_LAT", "SITE_LATITUDE", "PSITE_LATITUDE", "pLATITUDE"]
LON_CANDIDATES = ["LONGITUDE", "LON", "SITE_LON", "SITE_LONGITUDE", "PSITE_LONGITUDE", "pLONGITUDE"]

# Optional "nice to show" columns for sample printing (best-effort)
NAME_CANDIDATES = ["SITE_NAME", "NAME", "LOCATION_NAME", "STATION_NAME"]
SUBURB_CANDIDATES = ["SUBURB", "TOWN", "LOCALITY"]
POSTCODE_CANDIDATES = ["POSTCODE", "POST_CODE", "ZIP"]
ADDRESS_CANDIDATES = ["ADDRESS", "STREET_ADDRESS", "SITE_ADDRESS", "ADDRESS_LINE_1"]
CLIENT_NO_CANDIDATES = ["CLIENT_NO", "CLIENTID", "CLIENT_ID"]
LICENCE_NO_CANDIDATES = ["LICENCE_NO", "LICENSE_NO", "LICENCE", "LICENSE"]
LICENCEE_CANDIDATES = ["LICENCEE", "LICENSEE", "CLIENT_NAME", "NAME"]
TRADING_NAME_CANDIDATES = ["TRADING_NAME", "BUSINESS_NAME", "TRADING"]


@dataclass
class DownloadInfo:
    url: str
    zip_path: Path
    downloaded: bool
    http_status: int
    etag: Optional[str]
    last_modified: Optional[str]
    sha256: Optional[str]
    bytes: Optional[int]


def _browser_headers(referer: str = "https://www.acma.gov.au/radiocomms-licence-data") -> Dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "en-AU,en;q=0.9",
        "Referer": referer,
        "Connection": "keep-alive",
    }


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def download_zip(url: str, out_dir: Path, force: bool = False) -> DownloadInfo:
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / "spectra_rrl.zip"

    if zip_path.exists() and not force:
        return DownloadInfo(
            url=url,
            zip_path=zip_path,
            downloaded=False,
            http_status=200,
            etag=None,
            last_modified=None,
            sha256=_sha256(zip_path),
            bytes=zip_path.stat().st_size,
        )

    headers = _browser_headers()
    etag = None
    last_modified = None

    # Best-effort HEAD
    try:
        h = requests.head(url, headers=headers, timeout=30, allow_redirects=True)
        if h.status_code < 400:
            etag = h.headers.get("ETag")
            last_modified = h.headers.get("Last-Modified")
    except requests.RequestException:
        pass

    tmp_path = zip_path.with_suffix(".zip.part")
    if tmp_path.exists():
        tmp_path.unlink()

    with requests.get(url, headers=headers, stream=True, timeout=60, allow_redirects=True) as r:
        status = r.status_code
        if status >= 400:
            raise SystemExit(
                f"Download failed HTTP {status}.\n"
                f"If this endpoint blocks automated clients, download the ZIP in a browser and place it at:\n"
                f"  {zip_path}\n"
                f"Then run again without --force-download.\n"
                f"URL: {url}\n"
            )
        etag = etag or r.headers.get("ETag")
        last_modified = last_modified or r.headers.get("Last-Modified")

        with open(tmp_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)

    tmp_path.replace(zip_path)
    return DownloadInfo(
        url=url,
        zip_path=zip_path,
        downloaded=True,
        http_status=status,
        etag=etag,
        last_modified=last_modified,
        sha256=_sha256(zip_path),
        bytes=zip_path.stat().st_size,
    )


def _find_csv_members(z: zipfile.ZipFile) -> List[str]:
    return [n for n in z.namelist() if n.lower().endswith(".csv") and not n.endswith("/")]


def _read_csv_header(z: zipfile.ZipFile, member: str) -> List[str]:
    with z.open(member, "r") as f:
        for raw in f:
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                return next(csv.reader([line]))
    return []


def _pick_column(columns: List[str], candidates: List[str]) -> Optional[str]:
    cols_upper = {c.upper(): c for c in columns}
    for cand in candidates:
        if cand.upper() in cols_upper:
            return cols_upper[cand.upper()]

    def norm(s: str) -> str:
        return re.sub(r"[^A-Z0-9]", "", s.upper())

    norm_map = {norm(c): c for c in columns}
    for cand in candidates:
        nc = norm(cand)
        if nc in norm_map:
            return norm_map[nc]

    # heuristic
    for c in columns:
        cu = c.upper()
        if "SITE" in cu and ("ID" in cu or "NO" in cu):
            return c
    return None


def _pick_lat_lon(columns: List[str]) -> Tuple[Optional[str], Optional[str]]:
    lat = _pick_column(columns, LAT_CANDIDATES)
    lon = _pick_column(columns, LON_CANDIDATES)

    if lat is None:
        for c in columns:
            if "LAT" in c.upper():
                lat = c
                break
    if lon is None:
        for c in columns:
            cu = c.upper()
            if "LON" in cu or "LONG" in cu:
                lon = c
                break
    return lat, lon


def _find_member_by_filename(csv_members: List[str], filename: str) -> Optional[str]:
    target = filename.lower()
    for member in csv_members:
        if Path(member).name.lower() == target:
            return member
    return None


def _normalize_owner_filters(raw_filters: List[str]) -> List[str]:
    normalized: List[str] = []
    seen: Set[str] = set()
    for raw in raw_filters:
        for token in str(raw).split(","):
            value = token.strip().lower()
            if value and value not in seen:
                normalized.append(value)
                seen.add(value)
    return normalized


def _exclude_site_ids_by_owner(
    z: zipfile.ZipFile,
    csv_members: List[str],
    site_member: str,
    site_ids: Set[str],
    owner_filters: List[str],
    chunksize: int = 200_000,
) -> Tuple[Set[str], Dict[str, object]]:
    if not owner_filters:
        return set(site_ids), {
            "enabled": False,
            "owner_filters": [],
            "excluded_site_ids": 0,
            "remaining_site_ids": len(site_ids),
        }

    client_member = _find_member_by_filename(csv_members, "client.csv")
    licence_member = _find_member_by_filename(csv_members, "licence.csv")
    device_member = _find_member_by_filename(csv_members, "device_details.csv")

    missing = [
        filename
        for filename, member in [
            ("client.csv", client_member),
            ("licence.csv", licence_member),
            ("device_details.csv", device_member),
        ]
        if member is None
    ]
    if missing:
        raise SystemExit(
            "Cannot apply --exclude-site-owner because required table(s) are missing: "
            + ", ".join(missing)
        )

    client_header = _read_csv_header(z, client_member)
    licence_header = _read_csv_header(z, licence_member)
    device_header = _read_csv_header(z, device_member)
    site_header = _read_csv_header(z, site_member)

    client_no_col = _pick_column(client_header, CLIENT_NO_CANDIDATES)
    licence_no_col = _pick_column(licence_header, LICENCE_NO_CANDIDATES)
    licence_client_no_col = _pick_column(licence_header, CLIENT_NO_CANDIDATES)
    device_licence_no_col = _pick_column(device_header, LICENCE_NO_CANDIDATES)
    device_site_id_col = _pick_column(device_header, SITE_ID_CANDIDATES)
    site_id_col = _pick_column(site_header, SITE_ID_CANDIDATES)
    site_name_col = _pick_column(site_header, NAME_CANDIDATES)
    owner_cols = [
        c
        for c in [
            _pick_column(client_header, LICENCEE_CANDIDATES),
            _pick_column(client_header, TRADING_NAME_CANDIDATES),
        ]
        if c
    ]

    if client_no_col is None or not owner_cols:
        raise SystemExit(
            "Cannot apply --exclude-site-owner: client.csv is missing owner columns "
            "(expected CLIENT_NO plus LICENCEE and/or TRADING_NAME)."
        )
    if licence_no_col is None or licence_client_no_col is None:
        raise SystemExit(
            "Cannot apply --exclude-site-owner: licence.csv is missing LICENCE_NO and/or CLIENT_NO."
        )
    if device_licence_no_col is None or device_site_id_col is None:
        raise SystemExit(
            "Cannot apply --exclude-site-owner: device_details.csv is missing LICENCE_NO and/or SITE_ID."
        )
    if site_id_col is None:
        raise SystemExit("Cannot apply --exclude-site-owner: SITE table is missing SITE_ID.")

    client_rows_scanned = 0
    client_rows_matched = 0
    licence_rows_scanned = 0
    licence_rows_matched = 0
    device_rows_scanned = 0
    device_rows_matched = 0
    site_rows_scanned = 0
    site_rows_matched = 0

    matched_client_nos: Set[str] = set()
    with z.open(client_member, "r") as f:
        for chunk in pd.read_csv(
            f,
            usecols=list(dict.fromkeys([client_no_col] + owner_cols)),
            chunksize=chunksize,
            dtype=str,
            low_memory=False,
        ):
            client_rows_scanned += len(chunk)

            owner_text = pd.Series("", index=chunk.index, dtype="object")
            for col in owner_cols:
                owner_text = owner_text + " " + chunk[col].fillna("").astype(str)
            owner_text = owner_text.str.lower()

            owner_match = pd.Series(False, index=chunk.index)
            for token in owner_filters:
                owner_match = owner_match | owner_text.str.contains(token, regex=False)

            client_nos = chunk[client_no_col].fillna("").astype(str).str.strip()
            owner_match = owner_match & client_nos.ne("")
            client_rows_matched += int(owner_match.sum())
            matched_client_nos.update(client_nos[owner_match].tolist())

    matched_licence_nos: Set[str] = set()
    if matched_client_nos:
        with z.open(licence_member, "r") as f:
            for chunk in pd.read_csv(
                f,
                usecols=[licence_no_col, licence_client_no_col],
                chunksize=chunksize,
                dtype=str,
                low_memory=False,
            ):
                licence_rows_scanned += len(chunk)

                licence_client_nos = chunk[licence_client_no_col].fillna("").astype(str).str.strip()
                is_owner_client = licence_client_nos.isin(matched_client_nos)
                if not is_owner_client.any():
                    continue

                licence_nos = chunk.loc[is_owner_client, licence_no_col].fillna("").astype(str).str.strip()
                licence_nos = licence_nos[licence_nos != ""]
                licence_rows_matched += len(licence_nos)
                matched_licence_nos.update(licence_nos.tolist())

    excluded_site_ids: Set[str] = set()
    device_site_matches: Set[str] = set()
    if matched_licence_nos:
        with z.open(device_member, "r") as f:
            for chunk in pd.read_csv(
                f,
                usecols=[device_site_id_col, device_licence_no_col],
                chunksize=chunksize,
                dtype=str,
                low_memory=False,
            ):
                device_rows_scanned += len(chunk)

                licence_nos = chunk[device_licence_no_col].fillna("").astype(str).str.strip()
                is_owner_licence = licence_nos.isin(matched_licence_nos)
                if not is_owner_licence.any():
                    continue

                ids = chunk.loc[is_owner_licence, device_site_id_col].fillna("").astype(str).str.strip()
                ids = ids[(ids != "") & (ids.isin(site_ids))]
                device_rows_matched += len(ids)
                matched_ids = set(ids.tolist())
                device_site_matches.update(matched_ids)
                excluded_site_ids.update(matched_ids)

    site_name_matches: Set[str] = set()
    if site_name_col is not None:
        with z.open(site_member, "r") as f:
            for chunk in pd.read_csv(
                f,
                usecols=[site_id_col, site_name_col],
                chunksize=chunksize,
                dtype=str,
                low_memory=False,
            ):
                site_rows_scanned += len(chunk)

                ids = chunk[site_id_col].fillna("").astype(str).str.strip()
                names = chunk[site_name_col].fillna("").astype(str).str.lower()
                in_scope = ids.isin(site_ids) & ids.ne("")
                if not in_scope.any():
                    continue

                name_match = pd.Series(False, index=chunk.index)
                for token in owner_filters:
                    name_match = name_match | names.str.contains(token, regex=False)

                matched = in_scope & name_match
                if not matched.any():
                    continue

                matched_ids = ids[matched]
                site_rows_matched += len(matched_ids)
                site_name_matches.update(matched_ids.tolist())

    excluded_site_ids.update(site_name_matches)

    filtered_site_ids = set(site_ids) - excluded_site_ids
    return filtered_site_ids, {
        "enabled": True,
        "owner_filters": owner_filters,
        "client_member": client_member,
        "licence_member": licence_member,
        "device_member": device_member,
        "site_member": site_member,
        "client_no_col": client_no_col,
        "owner_columns": owner_cols,
        "licence_no_col": licence_no_col,
        "licence_client_no_col": licence_client_no_col,
        "device_licence_no_col": device_licence_no_col,
        "device_site_id_col": device_site_id_col,
        "site_id_col": site_id_col,
        "site_name_col": site_name_col,
        "client_rows_scanned": client_rows_scanned,
        "client_rows_matched": client_rows_matched,
        "licence_rows_scanned": licence_rows_scanned,
        "licence_rows_matched": licence_rows_matched,
        "device_rows_scanned": device_rows_scanned,
        "device_rows_matched": device_rows_matched,
        "site_rows_scanned": site_rows_scanned,
        "site_rows_matched": site_rows_matched,
        "matched_clients": len(matched_client_nos),
        "matched_licences": len(matched_licence_nos),
        "matched_devices": len(device_site_matches),
        "site_name_fallback_matches": len(site_name_matches),
        "excluded_site_ids": len(excluded_site_ids),
        "remaining_site_ids": len(filtered_site_ids),
    }


def _site_ids_from_site_table(
    z: zipfile.ZipFile,
    member: str,
    state: str,
    bbox: Tuple[float, float, float, float],
    clip_bbox: Optional[Tuple[float, float, float, float]] = None,
    chunksize: int = 200_000,
) -> Tuple[Set[str], Dict[str, object]]:
    """
    Prefer state-column filtering if present; otherwise fallback to bbox.
    Returns (site_ids, stats dict).

    Option B: all data read as strings (dtype=str), low_memory=False.
    """
    header = _read_csv_header(z, member)
    if not header:
        raise SystemExit(f"Could not read header for {member}")

    site_id_col = _pick_column(header, SITE_ID_CANDIDATES)
    state_col = _pick_column(header, STATE_CANDIDATES)
    lat_col, lon_col = _pick_lat_lon(header)

    if site_id_col is None:
        raise SystemExit(f"Could not identify a SITE id column in {member}")

    state_norm = state.strip().upper()

    # 1) Preferred: state column
    if state_col is not None:
        apply_state_clip_bbox = bool(clip_bbox is not None and lat_col is not None and lon_col is not None)
        usecols = [site_id_col, state_col]
        if apply_state_clip_bbox and lat_col is not None and lon_col is not None:
            usecols.extend([lat_col, lon_col])
        usecols = list(dict.fromkeys(usecols))

        site_ids: Set[str] = set()
        scanned = 0
        matched = 0
        state_matched = 0
        bbox_excluded = 0

        with z.open(member, "r") as f:
            for chunk in pd.read_csv(
                f,
                usecols=usecols,
                chunksize=chunksize,
                dtype=str,
                low_memory=False,
            ):
                scanned += len(chunk)

                st = chunk[state_col].fillna("").astype(str).str.upper().str.strip()
                if state_norm == "TAS":
                    ok = st.isin({"TAS", "TAS.", "TASMANIA"})
                else:
                    ok = st.eq(state_norm)

                state_rows = chunk.loc[ok].copy()
                sub = state_rows[site_id_col].fillna("").astype(str)
                sub = sub[sub != ""]
                state_matched += len(sub)

                if apply_state_clip_bbox and clip_bbox is not None and lat_col is not None and lon_col is not None:
                    lon_min, lat_min, lon_max, lat_max = clip_bbox
                    lat_vals = pd.to_numeric(state_rows[lat_col], errors="coerce")
                    lon_vals = pd.to_numeric(state_rows[lon_col], errors="coerce")
                    in_bbox = (
                        (lat_vals >= lat_min) & (lat_vals <= lat_max) &
                        (lon_vals >= lon_min) & (lon_vals <= lon_max)
                    )
                    sub = state_rows.loc[in_bbox, site_id_col].fillna("").astype(str)
                    sub = sub[sub != ""]
                    bbox_excluded += max(0, len(state_rows) - len(sub))

                matched += len(sub)
                site_ids.update(sub.tolist())

        stats: Dict[str, object] = {
            "filter_method": "state_column",
            "site_member": member,
            "site_id_col": site_id_col,
            "state_col": state_col,
            "state_value": state_norm,
            "site_rows_scanned": scanned,
            "site_rows_matched": matched,
            "site_rows_state_matched": state_matched,
            "site_ids": len(site_ids),
        }
        if apply_state_clip_bbox and clip_bbox is not None:
            stats["filter_method"] = "state_column_with_clip_bbox"
            stats["clip_bbox"] = clip_bbox
            stats["clip_bbox_excluded_rows"] = bbox_excluded
        return site_ids, stats

    # 2) Fallback: bbox
    if lat_col is None or lon_col is None:
        raise SystemExit(
            f"No state column found and could not identify latitude/longitude columns in {member}.\n"
            f"Header columns (first 40): {header[:40]}"
        )

    lon_min, lat_min, lon_max, lat_max = bbox
    usecols = [site_id_col, lat_col, lon_col]
    site_ids: Set[str] = set()
    scanned = 0
    matched = 0

    with z.open(member, "r") as f:
        for chunk in pd.read_csv(
            f,
            usecols=usecols,
            chunksize=chunksize,
            dtype=str,
            low_memory=False,
        ):
            scanned += len(chunk)

            lat_vals = pd.to_numeric(chunk[lat_col], errors="coerce")
            lon_vals = pd.to_numeric(chunk[lon_col], errors="coerce")
            ok = (
                (lat_vals >= lat_min) & (lat_vals <= lat_max) &
                (lon_vals >= lon_min) & (lon_vals <= lon_max)
            )

            sub = chunk.loc[ok, site_id_col].fillna("").astype(str)
            sub = sub[sub != ""]
            matched += len(sub)
            site_ids.update(sub.tolist())

    return site_ids, {
        "filter_method": "bbox_fallback",
        "site_member": member,
        "site_id_col": site_id_col,
        "lat_col": lat_col,
        "lon_col": lon_col,
        "bbox": bbox,
        "site_rows_scanned": scanned,
        "site_rows_matched": matched,
        "site_ids": len(site_ids),
    }


def _choose_sample_columns(header: List[str]) -> List[str]:
    """
    Choose a nice set of columns to print for sample sites.
    Falls back to the first 10 columns if we can't find anything meaningful.
    """
    cols: List[str] = []

    site_id = _pick_column(header, SITE_ID_CANDIDATES)
    state = _pick_column(header, STATE_CANDIDATES)
    lat, lon = _pick_lat_lon(header)
    name = _pick_column(header, NAME_CANDIDATES)
    suburb = _pick_column(header, SUBURB_CANDIDATES)
    postcode = _pick_column(header, POSTCODE_CANDIDATES)
    address = _pick_column(header, ADDRESS_CANDIDATES)

    for c in [site_id, name, address, suburb, postcode, state, lat, lon]:
        if c and c not in cols:
            cols.append(c)

    # If we found very little, include a few more columns from the start
    if len(cols) < 4:
        for c in header[:10]:
            if c not in cols:
                cols.append(c)

    # keep it readable
    return cols[:12]


def _print_first_sites(
    z: zipfile.ZipFile,
    site_member: str,
    site_ids: Set[str],
    n: int,
    chunksize: int,
) -> None:
    """
    Prints details for the first n sites (as they appear in SITE table) that match site_ids.
    """
    if n <= 0:
        return

    header = _read_csv_header(z, site_member)
    if not header:
        print("\nSample sites: (could not read SITE header)\n")
        return

    site_id_col = _pick_column(header, SITE_ID_CANDIDATES)
    if site_id_col is None:
        print("\nSample sites: (could not identify SITE id column)\n")
        return

    sample_cols = _choose_sample_columns(header)
    # ensure SITE id is included
    if site_id_col not in sample_cols:
        sample_cols = [site_id_col] + sample_cols
        sample_cols = sample_cols[:12]

    samples: List[Dict[str, str]] = []
    remaining = n

    with z.open(site_member, "r") as f:
        for chunk in pd.read_csv(
            f,
            usecols=list(dict.fromkeys(sample_cols)),  # unique while preserving order
            chunksize=chunksize,
            dtype=str,
            low_memory=False,
        ):
            # membership filter
            ids = chunk[site_id_col].fillna("").astype(str)
            sub = chunk[ids.isin(site_ids)]
            if sub.empty:
                continue

            for _, row in sub.iterrows():
                samples.append({c: ("" if pd.isna(row.get(c)) else str(row.get(c))) for c in sample_cols})
                remaining -= 1
                if remaining <= 0:
                    break

            if remaining <= 0:
                break

    print("\n=== Sample sites (first {} matching rows) ===".format(min(n, len(samples))))
    if not samples:
        print("(No sample rows found.)\n")
        return

    df = pd.DataFrame(samples)
    # avoid super-wide printing
    with pd.option_context(
        "display.max_columns", None,
        "display.width", 200,
        "display.max_colwidth", 40,
    ):
        print(df.to_string(index=False))
    print("")


def _filter_table_by_site_ids(
    z: zipfile.ZipFile,
    member: str,
    out_path: Path,
    site_ids: Set[str],
    chunksize: int = 200_000,
) -> Dict[str, object]:
    """
    Filters a CSV in the ZIP to the provided site_ids if it contains a SITE id column.
    Writes the filtered CSV to out_path.
    Returns stats; may mark the table skipped if no site id column exists.

    Option B: all data read as strings (dtype=str), low_memory=False.
    """
    header = _read_csv_header(z, member)
    if not header:
        return {"rows_scanned": 0, "rows_written": 0, "skipped": True, "reason": "empty_header"}

    site_col = _pick_column(header, SITE_ID_CANDIDATES)
    if site_col is None:
        return {"skipped": True, "reason": "no_site_id_column"}

    out_path.parent.mkdir(parents=True, exist_ok=True)

    rows_scanned = 0
    rows_written = 0
    wrote_header = False

    with z.open(member, "r") as f, open(out_path, "w", newline="", encoding="utf-8") as out_f:
        writer = None
        for chunk in pd.read_csv(
            f,
            chunksize=chunksize,
            dtype=str,
            low_memory=False,
        ):
            rows_scanned += len(chunk)
            col = chunk[site_col].fillna("").astype(str)
            sub = chunk[col.isin(site_ids)]

            if not sub.empty:
                if not wrote_header:
                    writer = csv.writer(out_f)
                    writer.writerow(list(sub.columns))
                    wrote_header = True
                writer.writerows(sub.itertuples(index=False, name=None))
                rows_written += len(sub)

    if out_path.exists() and out_path.stat().st_size == 0:
        out_path.unlink(missing_ok=True)

    return {
        "skipped": False,
        "site_id_col": site_col,
        "rows_scanned": rows_scanned,
        "rows_written": rows_written,
    }


def main() -> None:
    from acma_gui import launch_gui

    launch_gui()


if __name__ == "__main__":
    main()
