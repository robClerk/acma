#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict, List, Tuple

import requests
from shapely.geometry import box

try:
    import geopandas as gpd
except Exception as exc:  # pragma: no cover - runtime dependency
    raise SystemExit(
        "Missing geospatial deps. Install with: pip install -r requirements-geo.txt"
    ) from exc

Point = Tuple[float, float]

DEFAULT_URL = "https://naciscdn.org/naturalearth/10m/cultural/ne_10m_admin_0_countries.zip"


def _download(url: str, out_path: Path) -> None:
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    out_path.write_bytes(r.content)


def _geometry_to_polygons(geom) -> List[List[Point]]:
    if geom is None or geom.is_empty:
        return []
    geoms = []
    if geom.geom_type == "Polygon":
        geoms = [geom]
    elif geom.geom_type == "MultiPolygon":
        geoms = list(geom.geoms)
    else:
        geoms = [g for g in getattr(geom, "geoms", []) if getattr(g, "geom_type", "") in ("Polygon", "MultiPolygon")]
        if not geoms:
            return []
    out: List[List[Point]] = []
    for g in geoms:
        if g.geom_type == "MultiPolygon":
            for gg in g.geoms:
                coords = [(float(x), float(y)) for x, y in list(gg.exterior.coords)[:-1]]
                if len(coords) >= 4:
                    out.append(coords)
        else:
            coords = [(float(x), float(y)) for x, y in list(g.exterior.coords)[:-1]]
            if len(coords) >= 4:
                out.append(coords)
    return out


def _ring_length(points: List[Point]) -> float:
    if len(points) < 2:
        return 0.0
    total = 0.0
    ring = points + [points[0]]
    for i in range(len(points)):
        dx = ring[i + 1][0] - ring[i][0]
        dy = ring[i + 1][1] - ring[i][1]
        total += (dx * dx + dy * dy) ** 0.5
    return total


def _resample_ring(points: List[Point], target: int) -> List[Point]:
    if not points:
        return []
    target = max(int(target), 4)
    ring = points + [points[0]]
    seg_lengths: List[float] = []
    total = 0.0
    for i in range(len(points)):
        dx = ring[i + 1][0] - ring[i][0]
        dy = ring[i + 1][1] - ring[i][1]
        d = (dx * dx + dy * dy) ** 0.5
        seg_lengths.append(d)
        total += d
    if total <= 0.0:
        return points[:target]
    step = total / float(target)
    out: List[Point] = []
    seg_idx = 0
    seg_start = 0.0
    seg_end = seg_lengths[0]
    for i in range(target):
        dist = step * i
        while dist > seg_end and seg_idx < len(seg_lengths) - 1:
            seg_idx += 1
            seg_start = seg_end
            seg_end += seg_lengths[seg_idx]
        seg_len = max(seg_lengths[seg_idx], 1e-12)
        t = (dist - seg_start) / seg_len
        p0 = ring[seg_idx]
        p1 = ring[seg_idx + 1]
        out.append((p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t))
    return out


def _redistribute(polygons: List[List[Point]], target_total: int) -> List[List[Point]]:
    target_total = max(int(target_total), 1000)
    lengths = [_ring_length(p) for p in polygons]
    total_len = sum(lengths)
    if total_len <= 0.0:
        return polygons
    out: List[List[Point]] = []
    assigned = 0
    for idx, poly in enumerate(polygons):
        if idx == len(polygons) - 1:
            target = max(4, target_total - assigned)
        else:
            target = max(4, int(round(target_total * (lengths[idx] / total_len))))
            assigned += target
        out.append(_resample_ring(poly, target))
    return out


def _load_australia_geometry(source_zip: Path, source_url: str) -> object:
    if source_zip.exists():
        zip_path = source_zip
    else:
        source_zip.parent.mkdir(parents=True, exist_ok=True)
        _download(source_url, source_zip)
        zip_path = source_zip

    gdf = gpd.read_file(f"zip://{zip_path}")
    cols = {c.upper(): c for c in gdf.columns}
    if "ADM0_A3" in cols:
        aus = gdf[gdf[cols["ADM0_A3"]].astype(str).str.upper().eq("AUS")]
    elif "ISO_A3" in cols:
        aus = gdf[gdf[cols["ISO_A3"]].astype(str).str.upper().eq("AUS")]
    elif "ADMIN" in cols:
        aus = gdf[gdf[cols["ADMIN"]].astype(str).str.upper().eq("AUSTRALIA")]
    else:
        raise RuntimeError("Could not find a country identifier column (ADM0_A3/ISO_A3/ADMIN).")
    if aus.empty:
        raise RuntimeError("Australia geometry not found in source dataset.")
    # geopandas 1.1 deprecates unary_union in favor of union_all().
    if hasattr(aus, "union_all"):
        return aus.union_all()
    return aus.unary_union


def build_lods(
    source_zip: Path,
    source_url: str,
    low_tol_m: float,
    med_tol_m: float,
    high_tol_m: float,
    high_target_points: int,
) -> Dict[str, List[List[Point]]]:
    geom_wgs84 = _load_australia_geometry(source_zip, source_url)
    # Clip to mainland/TAS extents to avoid far-flung external territories
    # that degrade local map readability.
    geom_wgs84 = geom_wgs84.intersection(box(112.0, -45.5, 154.5, -10.0))
    geom_m = gpd.GeoSeries([geom_wgs84], crs="EPSG:4326").to_crs("EPSG:3577").iloc[0]

    low_m = geom_m.simplify(low_tol_m, preserve_topology=True)
    med_m = geom_m.simplify(med_tol_m, preserve_topology=True)
    high_m = geom_m.simplify(high_tol_m, preserve_topology=True)

    low = gpd.GeoSeries([low_m], crs="EPSG:3577").to_crs("EPSG:4326").iloc[0]
    med = gpd.GeoSeries([med_m], crs="EPSG:3577").to_crs("EPSG:4326").iloc[0]
    high = gpd.GeoSeries([high_m], crs="EPSG:3577").to_crs("EPSG:4326").iloc[0]

    low_polys = _geometry_to_polygons(low)
    med_polys = _geometry_to_polygons(med)
    high_polys = _geometry_to_polygons(high)
    high_polys = _redistribute(high_polys, target_total=high_target_points)
    return {"low": low_polys, "medium": med_polys, "high": high_polys}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Australia outline LOD JSON for local map rendering.")
    parser.add_argument("--out", default="data/australia_outline_lods.json", help="Output JSON path.")
    parser.add_argument(
        "--source-zip",
        default="data/source/ne_10m_admin_0_countries.zip",
        help="Natural Earth countries zip path (downloaded if missing).",
    )
    parser.add_argument("--source-url", default=DEFAULT_URL, help="Natural Earth countries ZIP URL.")
    parser.add_argument("--low-tol-m", type=float, default=20000.0, help="Low LOD simplify tolerance (meters).")
    parser.add_argument("--med-tol-m", type=float, default=5000.0, help="Medium LOD simplify tolerance (meters).")
    parser.add_argument("--high-tol-m", type=float, default=1000.0, help="High LOD simplify tolerance (meters).")
    parser.add_argument("--high-target-points", type=int, default=320000, help="Approx total points for high LOD.")
    args = parser.parse_args()

    out_path = Path(args.out).expanduser().resolve()
    source_zip = Path(args.source_zip).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    source_zip.parent.mkdir(parents=True, exist_ok=True)

    lods = build_lods(
        source_zip=source_zip,
        source_url=str(args.source_url),
        low_tol_m=float(args.low_tol_m),
        med_tol_m=float(args.med_tol_m),
        high_tol_m=float(args.high_tol_m),
        high_target_points=int(args.high_target_points),
    )
    point_counts = {k: int(sum(len(poly) for poly in v)) for k, v in lods.items()}
    payload = {
        "meta": {
            "source_zip": str(source_zip),
            "source_url": str(args.source_url),
            "low_tol_m": float(args.low_tol_m),
            "med_tol_m": float(args.med_tol_m),
            "high_tol_m": float(args.high_tol_m),
            "high_target_points": int(args.high_target_points),
            "point_counts": point_counts,
        },
        "crs": "EPSG:4326",
        "lods": lods,
    }
    out_path.write_text(json.dumps(payload), encoding="utf-8")
    print(f"Wrote {out_path}")
    print(f"Point counts: {point_counts}")


if __name__ == "__main__":
    main()
