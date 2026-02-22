from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Tuple

Point = Tuple[float, float]  # (lon, lat)


MAINLAND_CONTROL_POINTS: List[Point] = [
    (113.0, -22.0),
    (113.3, -20.0),
    (113.5, -18.0),
    (114.2, -16.5),
    (115.0, -15.0),
    (116.5, -14.0),
    (118.0, -13.0),
    (120.0, -12.5),
    (122.0, -12.2),
    (124.0, -12.3),
    (126.0, -12.6),
    (128.0, -12.9),
    (130.0, -12.8),
    (132.0, -12.5),
    (134.0, -12.7),
    (136.0, -13.2),
    (137.5, -13.9),
    (138.8, -15.2),
    (139.5, -16.5),
    (140.5, -17.2),
    (141.8, -17.0),
    (143.0, -16.6),
    (144.3, -16.8),
    (145.5, -17.5),
    (146.6, -18.4),
    (147.3, -19.6),
    (148.2, -20.8),
    (149.0, -22.3),
    (149.8, -23.8),
    (150.5, -25.0),
    (151.2, -26.4),
    (152.0, -27.6),
    (152.8, -29.0),
    (153.1, -30.3),
    (153.0, -31.5),
    (152.5, -32.7),
    (151.9, -33.5),
    (151.3, -34.2),
    (150.5, -35.0),
    (149.8, -35.8),
    (148.9, -36.6),
    (147.8, -37.3),
    (146.8, -38.0),
    (145.8, -38.5),
    (144.5, -38.9),
    (143.0, -38.9),
    (141.5, -38.6),
    (140.0, -38.0),
    (138.7, -37.1),
    (137.2, -36.1),
    (135.5, -35.0),
    (133.9, -34.2),
    (132.0, -33.7),
    (130.2, -33.3),
    (128.0, -33.1),
    (126.0, -33.1),
    (124.0, -33.4),
    (122.0, -34.0),
    (120.3, -34.8),
    (118.8, -35.2),
    (117.3, -35.0),
    (116.2, -34.0),
    (115.3, -32.7),
    (114.7, -31.2),
    (114.2, -29.5),
    (113.8, -27.8),
    (113.4, -26.0),
    (113.0, -24.0),
    (113.0, -22.0),
]

TASMANIA_CONTROL_POINTS: List[Point] = [
    (144.0, -40.8),
    (144.6, -40.6),
    (145.4, -40.6),
    (146.2, -40.7),
    (147.0, -40.9),
    (147.7, -41.3),
    (148.2, -41.9),
    (148.5, -42.5),
    (148.4, -43.0),
    (148.1, -43.5),
    (147.6, -43.8),
    (146.9, -44.0),
    (146.1, -44.1),
    (145.3, -44.0),
    (144.8, -43.8),
    (144.3, -43.3),
    (144.1, -42.8),
    (144.0, -42.2),
    (143.9, -41.5),
    (144.0, -40.8),
]


def _catmull_rom_point(p0: Point, p1: Point, p2: Point, p3: Point, t: float) -> Point:
    t2 = t * t
    t3 = t2 * t
    x = 0.5 * (
        (2.0 * p1[0])
        + (-p0[0] + p2[0]) * t
        + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
        + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
    )
    y = 0.5 * (
        (2.0 * p1[1])
        + (-p0[1] + p2[1]) * t
        + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
        + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
    )
    return (x, y)


def _catmull_rom_closed(points: List[Point], *, samples_per_segment: int) -> List[Point]:
    if len(points) < 4:
        return points[:]
    out: List[Point] = []
    n = len(points)
    for i in range(n):
        p0 = points[(i - 1) % n]
        p1 = points[i % n]
        p2 = points[(i + 1) % n]
        p3 = points[(i + 2) % n]
        for s in range(samples_per_segment):
            t = float(s) / float(samples_per_segment)
            out.append(_catmull_rom_point(p0, p1, p2, p3, t))
    return out


def _resample_closed(points: List[Point], *, target_points: int) -> List[Point]:
    if not points:
        return []
    if target_points <= 1:
        return [points[0]]

    ring = points + [points[0]]
    seg_lengths: List[float] = []
    total = 0.0
    for i in range(len(points)):
        dx = ring[i + 1][0] - ring[i][0]
        dy = ring[i + 1][1] - ring[i][1]
        dist = (dx * dx + dy * dy) ** 0.5
        seg_lengths.append(dist)
        total += dist
    if total <= 0.0:
        return [points[0]] * target_points

    out: List[Point] = []
    step = total / float(target_points)
    seg_idx = 0
    seg_start = 0.0
    seg_end = seg_lengths[0]
    for i in range(target_points):
        d = step * i
        while d > seg_end and seg_idx < len(seg_lengths) - 1:
            seg_idx += 1
            seg_start = seg_end
            seg_end += seg_lengths[seg_idx]
        local_len = max(seg_lengths[seg_idx], 1e-12)
        t = (d - seg_start) / local_len
        p0 = ring[seg_idx]
        p1 = ring[seg_idx + 1]
        out.append((p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t))
    return out


def _decimate_closed(points: List[Point], *, every: int) -> List[Point]:
    if not points:
        return []
    every = max(int(every), 1)
    if every == 1:
        return points[:]
    out = points[::every]
    if len(out) < 12:
        out = points[:12]
    return out


def build_highres_outlines(total_points: int = 5200) -> List[List[Point]]:
    total_points = max(int(total_points), 1000)
    mainland_target = int(total_points * 0.9)
    tas_target = total_points - mainland_target
    mainland_dense = _catmull_rom_closed(MAINLAND_CONTROL_POINTS, samples_per_segment=20)
    tas_dense = _catmull_rom_closed(TASMANIA_CONTROL_POINTS, samples_per_segment=20)
    mainland = _resample_closed(mainland_dense, target_points=max(4000, mainland_target))
    tas = _resample_closed(tas_dense, target_points=max(300, tas_target))
    return [mainland, tas]


def _normalize_lod(raw_lod: object) -> List[List[Point]]:
    out: List[List[Point]] = []
    if not isinstance(raw_lod, list):
        return out
    for poly in raw_lod:
        if not isinstance(poly, list):
            continue
        pts: List[Point] = []
        for pt in poly:
            if not isinstance(pt, (list, tuple)) or len(pt) < 2:
                continue
            try:
                lon = float(pt[0])
                lat = float(pt[1])
            except Exception:
                continue
            pts.append((lon, lat))
        if len(pts) >= 4:
            out.append(pts)
    return out


def _build_default_outline_lods() -> Dict[str, List[List[Point]]]:
    high = build_highres_outlines(320000)
    medium = [_decimate_closed(poly, every=3) for poly in high]
    low = [_decimate_closed(poly, every=8) for poly in high]
    return {"low": low, "medium": medium, "high": high}


def load_outline_lods(path: Path) -> Dict[str, List[List[Point]]]:
    defaults = _build_default_outline_lods()
    if not path.exists():
        return defaults
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        lods = data.get("lods", {}) if isinstance(data, dict) else {}
        if not isinstance(lods, dict):
            return defaults
        low = _normalize_lod(lods.get("low"))
        medium = _normalize_lod(lods.get("medium"))
        high = _normalize_lod(lods.get("high"))
        if not low or not medium or not high:
            return defaults
        return {"low": low, "medium": medium, "high": high}
    except Exception:
        return defaults


OUTLINE_DATA_PATH = Path(__file__).resolve().parent / "data" / "australia_outline_lods.json"
AUS_OUTLINE_LODS: Dict[str, List[List[Point]]] = load_outline_lods(OUTLINE_DATA_PATH)
AUS_OUTLINE_POLYGONS: List[List[Point]] = AUS_OUTLINE_LODS["high"]
AUS_OUTLINE_POINT_COUNT: int = sum(len(poly) for poly in AUS_OUTLINE_POLYGONS)
