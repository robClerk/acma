#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import requests
from shapely.geometry import LineString, box

try:
    import geopandas as gpd
except Exception as exc:  # pragma: no cover - runtime dependency
    raise SystemExit(
        "Missing geospatial deps. Install with: pip install -r requirements-geo.txt"
    ) from exc

try:
    from PySide6 import QtCore, QtGui
except Exception:
    try:
        from PyQt6 import QtCore, QtGui
    except Exception as exc:  # pragma: no cover - runtime dependency
        raise SystemExit(
            "Qt bindings missing. Install one of: PySide6 or PyQt6."
        ) from exc

Point = Tuple[float, float]

DEFAULT_BBOX = (113.0, -44.8, 154.0, -10.0)
BASE_LEVELS: List[Tuple[str, int, int, float, float, float]] = [
    ("low", 2048, 1536, 0.8, 0.55, 0.55),
    ("medium", 4096, 3072, 1.1, 0.75, 0.75),
    ("high", 8192, 6144, 1.4, 0.95, 0.95),
]
DEFAULT_RESOLUTION_SCALE = 2.0

SOURCES: Dict[str, str] = {
    "countries": "https://naciscdn.org/naturalearth/10m/cultural/ne_10m_admin_0_countries.zip",
    "states": "https://naciscdn.org/naturalearth/10m/cultural/ne_10m_admin_1_states_provinces.zip",
    "lakes": "https://naciscdn.org/naturalearth/10m/physical/ne_10m_lakes.zip",
    "lakes_historic": "https://naciscdn.org/naturalearth/10m/physical/ne_10m_lakes_historic.zip",
    "playas": "https://naciscdn.org/naturalearth/10m/physical/ne_10m_playas.zip",
    "rivers": "https://naciscdn.org/naturalearth/10m/physical/ne_10m_rivers_lake_centerlines.zip",
    "urban_areas": "https://naciscdn.org/naturalearth/10m/cultural/ne_10m_urban_areas.zip",
    "relief": "https://naciscdn.org/naturalearth/50m/raster/HYP_50M_SR_W.zip",
}

STATE_PALETTE = [
    "#d8c69b",
    "#c8d9a8",
    "#e0d4a1",
    "#c5d4bf",
    "#e2c7b0",
    "#c7dce0",
    "#dcc4db",
    "#d1d9b8",
]


def _empty_geodf() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs="EPSG:4326")


def _download(url: str, out_path: Path) -> None:
    response = requests.get(url, timeout=120)
    response.raise_for_status()
    out_path.write_bytes(response.content)


def _ensure_zip(path: Path, url: str) -> Path:
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    _download(url, path)
    return path


def _read_zip(path: Path) -> gpd.GeoDataFrame:
    return gpd.read_file(f"zip://{path}")


def _scaled_levels(scale: float) -> List[Tuple[str, int, int, float, float, float]]:
    out: List[Tuple[str, int, int, float, float, float]] = []
    factor = max(0.25, float(scale))
    for level, width, height, coast_w, river_w, state_edge_w in BASE_LEVELS:
        out.append(
            (
                level,
                max(256, int(round(width * factor))),
                max(256, int(round(height * factor))),
                coast_w,
                river_w,
                state_edge_w,
            )
        )
    return out


def _ensure_relief_image(source_dir: Path, url: str) -> Optional[Path]:
    zip_name = url.rstrip("/").split("/")[-1]
    zip_path = source_dir / zip_name
    try:
        _ensure_zip(zip_path, url)
    except Exception:
        return None

    relief_dir = source_dir / "relief"
    relief_dir.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            candidates = [n for n in zf.namelist() if n.lower().endswith((".tif", ".tiff", ".jpg", ".jpeg", ".png"))]
            if not candidates:
                return None
            member = sorted(candidates, key=lambda n: len(n))[0]
            out_path = relief_dir / Path(member).name
            if not out_path.exists():
                with zf.open(member) as src:
                    out_path.write_bytes(src.read())
            return out_path
    except Exception:
        return None


def _first_column(columns: List[str], candidates: List[str]) -> Optional[str]:
    lookup = {c.lower(): c for c in columns}
    for candidate in candidates:
        col = lookup.get(candidate.lower())
        if col is not None:
            return col
    return None


def _select_australia(countries: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    columns = list(countries.columns)
    key_col = _first_column(columns, ["ADM0_A3", "ISO_A3", "ADMIN", "SOVEREIGNT"])
    if key_col is None:
        raise RuntimeError("Countries layer missing identifier column for Australia selection.")
    series = countries[key_col].astype(str).str.upper()
    if key_col.lower() in {"admin", "sovereignt"}:
        mask = series.eq("AUSTRALIA")
    else:
        mask = series.eq("AUS")
    aus = countries.loc[mask].copy()
    if aus.empty:
        raise RuntimeError("Australia geometry not found in countries layer.")
    return aus


def _clip_to_bbox(gdf: gpd.GeoDataFrame, bounds: Tuple[float, float, float, float]) -> gpd.GeoDataFrame:
    if gdf.empty:
        return gdf
    min_lon, min_lat, max_lon, max_lat = bounds
    bbox_geom = box(min_lon, min_lat, max_lon, max_lat)
    mask = gdf.geometry.intersects(bbox_geom)
    if not bool(mask.any()):
        return gdf.iloc[0:0].copy()
    clipped = gdf.loc[mask].copy()
    clipped.geometry = clipped.geometry.intersection(bbox_geom)
    clipped = clipped[~clipped.geometry.is_empty]
    return clipped


def _filter_states_to_aus(states: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    if states.empty:
        return states
    key_col = _first_column(
        list(states.columns),
        ["adm0_a3", "sr_adm0_a3", "iso_a2", "adm0_name", "admin", "geonunit"],
    )
    if key_col is None:
        return states.iloc[0:0].copy()
    values = states[key_col].astype(str).str.upper()
    if key_col.lower() in {"adm0_name", "admin", "geonunit"}:
        mask = values.eq("AUSTRALIA")
    else:
        mask = values.isin({"AUS", "AU"})
    return states.loc[mask].copy()


def _state_fill_colors(states: gpd.GeoDataFrame) -> List[str]:
    if states.empty:
        return []
    key_col = _first_column(
        list(states.columns),
        ["postal", "abbr", "name_en", "name", "iso_3166_2", "adm1_code"],
    )
    if key_col is None:
        keys = [str(i) for i in states.index]
    else:
        keys = states[key_col].astype(str).tolist()
    unique_keys = sorted(set(keys))
    key_to_color = {key: STATE_PALETTE[idx % len(STATE_PALETTE)] for idx, key in enumerate(unique_keys)}
    return [key_to_color[k] for k in keys]


def _iter_polygons(geom) -> Iterable[object]:
    if geom is None or geom.is_empty:
        return
    geom_type = getattr(geom, "geom_type", "")
    if geom_type == "Polygon":
        yield geom
        return
    if geom_type == "MultiPolygon":
        for part in geom.geoms:
            yield part
        return
    for part in getattr(geom, "geoms", []):
        yield from _iter_polygons(part)


def _iter_lines(geom) -> Iterable[object]:
    if geom is None or geom.is_empty:
        return
    geom_type = getattr(geom, "geom_type", "")
    if geom_type == "LineString":
        yield geom
        return
    if geom_type == "LinearRing":
        yield LineString(geom)
        return
    if geom_type == "MultiLineString":
        for part in geom.geoms:
            yield part
        return
    if geom_type == "Polygon":
        yield LineString(geom.exterior)
        for interior in geom.interiors:
            yield LineString(interior)
        return
    if geom_type == "MultiPolygon":
        for part in geom.geoms:
            yield from _iter_lines(part)
        return
    for part in getattr(geom, "geoms", []):
        yield from _iter_lines(part)


def _collect_polygons(gdf: gpd.GeoDataFrame) -> List[List[Point]]:
    if gdf.empty:
        return []
    polygons: List[List[Point]] = []
    for geom in gdf.geometry:
        for poly in _iter_polygons(geom):
            coords = [(float(x), float(y)) for x, y in list(poly.exterior.coords)[:-1]]
            if len(coords) >= 3:
                polygons.append(coords)
    return polygons


def _collect_lines_from_geoms(geoms: Iterable[object]) -> List[List[Point]]:
    lines: List[List[Point]] = []
    for geom in geoms:
        for line in _iter_lines(geom):
            coords = [(float(x), float(y)) for x, y in line.coords]
            if len(coords) >= 2:
                lines.append(coords)
    return lines


def _collect_lines(gdf: gpd.GeoDataFrame) -> List[List[Point]]:
    if gdf.empty:
        return []
    return _collect_lines_from_geoms(gdf.geometry)


def _lon_lat_to_pixel(
    lon: float,
    lat: float,
    bounds: Tuple[float, float, float, float],
    width: int,
    height: int,
) -> QtCore.QPointF:
    min_lon, min_lat, max_lon, max_lat = bounds
    x = (float(lon) - min_lon) / max(max_lon - min_lon, 1e-9) * float(max(width - 1, 1))
    y = (max_lat - float(lat)) / max(max_lat - min_lat, 1e-9) * float(max(height - 1, 1))
    return QtCore.QPointF(x, y)


def _to_qpoly(points: List[Point], bounds: Tuple[float, float, float, float], width: int, height: int) -> QtGui.QPolygonF:
    return QtGui.QPolygonF([_lon_lat_to_pixel(lon, lat, bounds, width, height) for lon, lat in points])


def _draw_polygon_layer(
    painter: QtGui.QPainter,
    polygons: Iterable[List[Point]],
    bounds: Tuple[float, float, float, float],
    width: int,
    height: int,
    fill: str,
    edge: Optional[str],
    edge_width: float,
    alpha: float = 1.0,
) -> None:
    fill_color = QtGui.QColor(fill)
    fill_color.setAlphaF(max(0.0, min(1.0, alpha)))
    painter.setBrush(QtGui.QBrush(fill_color))
    if edge is None:
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
    else:
        pen = QtGui.QPen(QtGui.QColor(edge))
        pen.setWidthF(edge_width)
        painter.setPen(pen)
    for ring in polygons:
        if len(ring) < 3:
            continue
        painter.drawPolygon(_to_qpoly(ring, bounds, width, height))


def _draw_line_layer(
    painter: QtGui.QPainter,
    lines: Iterable[List[Point]],
    bounds: Tuple[float, float, float, float],
    width: int,
    height: int,
    color: str,
    line_width: float,
    alpha: float = 1.0,
) -> None:
    pen_color = QtGui.QColor(color)
    pen_color.setAlphaF(max(0.0, min(1.0, alpha)))
    pen = QtGui.QPen(pen_color)
    pen.setWidthF(line_width)
    pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    for line in lines:
        if len(line) < 2:
            continue
        painter.drawPolyline(_to_qpoly(line, bounds, width, height))


def _draw_relief_overlay(
    painter: QtGui.QPainter,
    bounds: Tuple[float, float, float, float],
    width: int,
    height: int,
    relief_image: QtGui.QImage,
    strength: float,
) -> None:
    if relief_image.isNull():
        return

    src_w = relief_image.width()
    src_h = relief_image.height()
    if src_w <= 0 or src_h <= 0:
        return

    min_lon, min_lat, max_lon, max_lat = bounds
    x0 = int(max(0, min(src_w - 1, round((min_lon + 180.0) / 360.0 * src_w))))
    x1 = int(max(0, min(src_w, round((max_lon + 180.0) / 360.0 * src_w))))
    y0 = int(max(0, min(src_h - 1, round((90.0 - max_lat) / 180.0 * src_h))))
    y1 = int(max(0, min(src_h, round((90.0 - min_lat) / 180.0 * src_h))))
    if x1 <= x0 or y1 <= y0:
        return

    cropped = relief_image.copy(x0, y0, x1 - x0, y1 - y0)
    if cropped.isNull():
        return

    scaled = cropped.scaled(
        width,
        height,
        QtCore.Qt.AspectRatioMode.IgnoreAspectRatio,
        QtCore.Qt.TransformationMode.SmoothTransformation,
    )
    painter.save()
    painter.setOpacity(max(0.0, min(1.0, float(strength))))
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Multiply)
    painter.drawImage(QtCore.QRect(0, 0, width, height), scaled)
    painter.restore()


def _render_level(
    out_file: Path,
    bounds: Tuple[float, float, float, float],
    width: int,
    height: int,
    coast_width: float,
    river_width: float,
    state_edge_width: float,
    aus_polygons: List[List[Point]],
    state_polygons_by_color: List[Tuple[str, List[Point]]],
    lake_polygons: List[List[Point]],
    seasonal_lake_polygons: List[List[Point]],
    playa_polygons: List[List[Point]],
    urban_polygons: List[List[Point]],
    river_lines: List[List[Point]],
    coast_lines: List[List[Point]],
    relief_image: Optional[QtGui.QImage],
    relief_strength: float,
) -> None:
    image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtGui.QColor("#cfe8f6"))
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)

    _draw_polygon_layer(
        painter,
        polygons=aus_polygons,
        bounds=bounds,
        width=width,
        height=height,
        fill="#d9dfc3",
        edge=None,
        edge_width=0.0,
    )

    if state_polygons_by_color:
        for color, ring in state_polygons_by_color:
            _draw_polygon_layer(
                painter,
                polygons=[ring],
                bounds=bounds,
                width=width,
                height=height,
                fill=color,
                edge="#8e9f7b",
                edge_width=state_edge_width,
                alpha=0.75,
            )

    if relief_image is not None:
        _draw_relief_overlay(
            painter=painter,
            bounds=bounds,
            width=width,
            height=height,
            relief_image=relief_image,
            strength=relief_strength,
        )

    _draw_polygon_layer(
        painter,
        polygons=lake_polygons,
        bounds=bounds,
        width=width,
        height=height,
        fill="#9fc9df",
        edge="#79adc9",
        edge_width=max(0.4, coast_width * 0.75),
        alpha=1.0,
    )

    _draw_polygon_layer(
        painter,
        polygons=seasonal_lake_polygons,
        bounds=bounds,
        width=width,
        height=height,
        fill="#b8d2df",
        edge="#8db3c5",
        edge_width=max(0.4, coast_width * 0.6),
        alpha=0.6,
    )

    _draw_polygon_layer(
        painter,
        polygons=playa_polygons,
        bounds=bounds,
        width=width,
        height=height,
        fill="#c7d8dc",
        edge="#9fb6bd",
        edge_width=max(0.3, coast_width * 0.4),
        alpha=0.55,
    )

    _draw_polygon_layer(
        painter,
        polygons=urban_polygons,
        bounds=bounds,
        width=width,
        height=height,
        fill="#a5a5a5",
        edge=None,
        edge_width=0.0,
        alpha=0.35,
    )

    _draw_line_layer(
        painter,
        lines=river_lines,
        bounds=bounds,
        width=width,
        height=height,
        color="#6eaad0",
        line_width=river_width,
        alpha=0.9,
    )

    _draw_line_layer(
        painter,
        lines=coast_lines,
        bounds=bounds,
        width=width,
        height=height,
        color="#5f6f52",
        line_width=coast_width,
        alpha=1.0,
    )

    painter.end()
    image.save(str(out_file), "PNG")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build local bitmap map backgrounds for low/medium/high zoom levels.")
    parser.add_argument("--out-dir", default="data/local_map_bitmap_lods", help="Output directory for PNGs + metadata.")
    parser.add_argument("--source-dir", default="data/source", help="Directory for Natural Earth source ZIPs.")
    parser.add_argument(
        "--resolution-scale",
        type=float,
        default=DEFAULT_RESOLUTION_SCALE,
        help="Scale factor applied to base output sizes. 2.0 means 4x pixel count.",
    )
    parser.add_argument(
        "--skip-optional-layers",
        action="store_true",
        help="Skip optional overlays and render land + coast only.",
    )
    parser.add_argument(
        "--enable-relief",
        action="store_true",
        help="Blend Natural Earth shaded relief as terrain/height gradient.",
    )
    parser.add_argument(
        "--relief-strength",
        type=float,
        default=0.32,
        help="Relief blend strength from 0.0 to 1.0 when --enable-relief is used.",
    )
    parser.add_argument(
        "--bbox",
        nargs=4,
        type=float,
        default=list(DEFAULT_BBOX),
        metavar=("MIN_LON", "MIN_LAT", "MAX_LON", "MAX_LAT"),
        help="Render bounds in EPSG:4326.",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir).expanduser().resolve()
    source_dir = Path(args.source_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    source_dir.mkdir(parents=True, exist_ok=True)
    bounds = (float(args.bbox[0]), float(args.bbox[1]), float(args.bbox[2]), float(args.bbox[3]))

    src_paths: Dict[str, str] = {}
    countries_url = SOURCES["countries"]
    countries_filename = countries_url.rstrip("/").split("/")[-1]
    countries_path = _ensure_zip(source_dir / countries_filename, countries_url)
    src_paths["countries"] = str(countries_path)
    countries = _read_zip(countries_path)

    aus = _select_australia(countries)
    aus = _clip_to_bbox(aus, bounds)

    optional_layers: Dict[str, gpd.GeoDataFrame] = {
        "states": _empty_geodf(),
        "lakes": _empty_geodf(),
        "lakes_historic": _empty_geodf(),
        "playas": _empty_geodf(),
        "rivers": _empty_geodf(),
        "urban_areas": _empty_geodf(),
    }
    optional_layer_names = ["states", "lakes", "lakes_historic", "playas", "rivers", "urban_areas"]
    if args.skip_optional_layers:
        for name in optional_layer_names:
            src_paths[name] = "skipped (--skip-optional-layers)"
    else:
        for name in optional_layer_names:
            url = SOURCES[name]
            filename = url.rstrip("/").split("/")[-1]
            path = source_dir / filename
            try:
                zip_path = _ensure_zip(path, url)
                layer_df = _read_zip(zip_path)
                src_paths[name] = str(zip_path)
                optional_layers[name] = layer_df
            except Exception as exc:
                src_paths[name] = f"unavailable ({exc})"
                print(f"Warning: {name} layer unavailable; continuing without it.")

    states = _filter_states_to_aus(optional_layers["states"])
    states = _clip_to_bbox(states, bounds)
    lakes = _clip_to_bbox(optional_layers["lakes"], bounds)
    rivers = _clip_to_bbox(optional_layers["rivers"], bounds)
    lakes_historic = _clip_to_bbox(optional_layers["lakes_historic"], bounds)
    playas = _clip_to_bbox(optional_layers["playas"], bounds)
    urban_areas = _clip_to_bbox(optional_layers["urban_areas"], bounds)

    aus_polygons = _collect_polygons(aus)
    state_colors = _state_fill_colors(states)
    state_polygons: List[List[Point]] = _collect_polygons(states)
    state_polygons_by_color: List[Tuple[str, List[Point]]] = []
    for idx, polygon in enumerate(state_polygons):
        state_color = state_colors[idx % len(state_colors)] if state_colors else "#d4d9bd"
        state_polygons_by_color.append((state_color, polygon))

    lake_polygons = _collect_polygons(lakes)
    seasonal_lake_polygons = _collect_polygons(lakes_historic)
    playa_polygons = _collect_polygons(playas)
    urban_polygons = _collect_polygons(urban_areas)
    river_lines = _collect_lines(rivers)
    coast_lines = _collect_lines_from_geoms(aus.boundary)

    relief_path: Optional[Path] = None
    relief_image: Optional[QtGui.QImage] = None
    if args.enable_relief:
        relief_path = _ensure_relief_image(source_dir, SOURCES["relief"])
        if relief_path is not None:
            img = QtGui.QImage(str(relief_path))
            if not img.isNull():
                relief_image = img
                src_paths["relief"] = str(relief_path)
            else:
                src_paths["relief"] = f"unavailable (failed to decode {relief_path.name})"
        else:
            src_paths["relief"] = "unavailable (download/extract failed)"
    else:
        src_paths["relief"] = "disabled"

    level_meta: Dict[str, Dict[str, object]] = {}
    levels = _scaled_levels(float(args.resolution_scale))
    for level, width, height, coast_w, river_w, state_edge_w in levels:
        out_file = out_dir / f"lod_{level}.png"
        _render_level(
            out_file=out_file,
            bounds=bounds,
            width=width,
            height=height,
            coast_width=coast_w,
            river_width=river_w,
            state_edge_width=state_edge_w,
            aus_polygons=aus_polygons,
            state_polygons_by_color=state_polygons_by_color,
            lake_polygons=lake_polygons,
            seasonal_lake_polygons=seasonal_lake_polygons,
            playa_polygons=playa_polygons,
            urban_polygons=urban_polygons,
            river_lines=river_lines,
            coast_lines=coast_lines,
            relief_image=relief_image,
            relief_strength=float(args.relief_strength),
        )
        level_meta[level] = {
            "filename": out_file.name,
            "width": width,
            "height": height,
        }
        print(f"Wrote {out_file}")

    metadata = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "resolution_scale": float(args.resolution_scale),
        "bbox": {
            "min_lon": bounds[0],
            "min_lat": bounds[1],
            "max_lon": bounds[2],
            "max_lat": bounds[3],
        },
        "levels": level_meta,
        "sources": src_paths,
        "styles": {
            "ocean": "#cfe8f6",
            "land_base": "#d9dfc3",
            "state_palette": "categorical",
            "lakes": "#9fc9df",
            "seasonal_lakes": "#b8d2df",
            "playas": "#c7d8dc",
            "rivers": "#6eaad0",
            "urban_areas": "#a5a5a5",
            "coast": "#5f6f52",
            "relief_enabled": bool(args.enable_relief and relief_image is not None),
            "relief_strength": float(args.relief_strength),
        },
    }
    metadata_path = out_dir / "metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(f"Wrote {metadata_path}")


if __name__ == "__main__":
    main()
