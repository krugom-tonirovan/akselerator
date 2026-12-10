"""Локальный сервер цифрового двойника лесополос."""

from __future__ import annotations

from array import array
import json
import math
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from gis_assessment import assess_belts, combine_assessments, data_status as gis_data_status
from wind_model import SPECIES, SPECIES_NOTE, profile_ratio, belt_wind_ratio, field_ratio


ROOT = Path(__file__).resolve().parent
MODEL_PATH = ROOT / "model" / "elista_forest.json"
PORT = 8000
FRONTEND_DIST = ROOT / "frontend" / "dist"
FRONTEND_INDEX = FRONTEND_DIST / "index.html"
EARTH_RADIUS_M = 6_371_008.8
STATION_LAT = 46.3727
STATION_LON = 44.3301
REGION_NAME = "Элиста, Республика Калмыкия"
MODEL: dict[str, Any] | None = None


def load_model() -> dict[str, Any]:
    global MODEL
    if MODEL is None:
        if not MODEL_PATH.exists():
            raise ValueError("Модель Элисты не найдена. Сначала обучите её командой python tools/train_elista.py.")
        with MODEL_PATH.open("r", encoding="utf-8") as stream:
            MODEL = json.load(stream)
    return MODEL


def rf_predict(features: list[float]) -> float:
    """Run the exported sklearn forest using only the Python standard library."""
    model = load_model()
    features = array("f", features)  # sklearn trees evaluate float32 input.
    total = 0.0
    for tree in model["trees"]:
        node = 0
        while tree["left"][node] != -1:
            feature = tree["feature"][node]
            node = tree["left"][node] if features[feature] <= tree["threshold"][node] else tree["right"][node]
        total += tree["values"][node][1]
    return total / len(model["trees"])


def number(value: Any, label: str, low: float, high: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"Поле «{label}» должно быть числом, а не логическим значением.")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Поле «{label}» должно быть числом.") from None
    if not math.isfinite(result) or result < low or result > high:
        raise ValueError(f"Поле «{label}» должно быть в диапазоне {low:g}–{high:g}.")
    return result


def weather_features(weather: dict[str, Any], wind_ratio: float = 1.0) -> list[float]:
    temperature = number(weather.get("temperature_c"), "Температура", -50, 60)
    humidity = number(weather.get("humidity"), "Влажность", 0, 100)
    wind = number(weather.get("wind_speed"), "Скорость ветра", 0, 60)
    gust = max(wind, number(weather.get("wind_gust", wind), "Порывы ветра", 0, 75))
    direction = number(weather.get("wind_from", 315), "Направление ветра", 0, 360) % 360
    visibility = number(weather.get("visibility"), "Видимость", 0, 100)
    month_value = number(weather.get("month"), "Месяц сценария", 1, 12)
    if not month_value.is_integer():
        raise ValueError("Месяц сценария должен быть целым числом от 1 до 12.")
    month = int(month_value)

    # Model features mirror the Elista training data and its exact exported order.
    wind_to = math.radians((direction + 180) % 360)
    speed = wind * wind_ratio
    gust_after = gust * wind_ratio
    month_angle = 2 * math.pi * (month - 1) / 12
    return [
        temperature,
        humidity,
        speed,
        gust_after,
        speed * math.sin(wind_to),
        speed * math.cos(wind_to),
        visibility,
        math.sin(month_angle),
        math.cos(month_angle),
    ]


def local_polygon(ring: list[list[float]]) -> tuple[list[tuple[float, float]], float, float]:
    if not isinstance(ring, list) or len(ring) < 3 or len(ring) > 500:
        raise ValueError("Нарисуйте участок из 3–499 вершин.")
    coords: list[tuple[float, float]] = []
    for pair in ring:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            raise ValueError("Участок должен быть задан координатами [долгота, широта].")
        lon = number(pair[0], "Долгота", -180, 180)
        lat = number(pair[1], "Широта", -85, 85)
        coords.append((lon, lat))
    if coords[0] != coords[-1]:
        coords.append(coords[0])
    if len(set(coords[:-1])) < 3 or any(a == b for a, b in zip(coords, coords[1:])):
        raise ValueError("Контур должен содержать не менее трёх различных вершин без повторов подряд.")
    lon0 = sum(p[0] for p in coords[:-1]) / (len(coords) - 1)
    lat0 = sum(p[1] for p in coords[:-1]) / (len(coords) - 1)
    x_scale = math.cos(math.radians(lat0)) * math.pi / 180 * EARTH_RADIUS_M
    y_scale = math.pi / 180 * EARTH_RADIUS_M
    return [((lon - lon0) * x_scale, (lat - lat0) * y_scale) for lon, lat in coords], lon0, lat0


def polygon_area(coords: list[tuple[float, float]]) -> float:
    total = 0.0
    for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2


def orientation(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segments_intersect(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> bool:
    eps = 1e-8
    o1, o2, o3, o4 = orientation(a, b, c), orientation(a, b, d), orientation(c, d, a), orientation(c, d, b)
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and ((o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)):
        return True
    def on_segment(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> bool:
        return min(p[0], r[0]) - eps <= q[0] <= max(p[0], r[0]) + eps and min(p[1], r[1]) - eps <= q[1] <= max(p[1], r[1]) + eps
    return ((abs(o1) <= eps and on_segment(a, c, b)) or (abs(o2) <= eps and on_segment(a, d, b))
            or (abs(o3) <= eps and on_segment(c, a, d)) or (abs(o4) <= eps and on_segment(c, b, d)))


def has_self_intersection(polygon: list[tuple[float, float]]) -> bool:
    edge_count = len(polygon) - 1
    for i in range(edge_count):
        for j in range(i + 1, edge_count):
            if j == i + 1 or (i == 0 and j == edge_count - 1):
                continue
            if segments_intersect(polygon[i], polygon[i + 1], polygon[j], polygon[j + 1]):
                return True
    return False


def point_in_polygon(point: tuple[float, float], polygon: list[tuple[float, float]]) -> bool:
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:]):
        if (y1 > y) != (y2 > y):
            at_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < at_x:
                inside = not inside
    return inside


def shelter_spans(polygon_st: list[tuple[float, float]], along: float) -> list[tuple[float, float]]:
    """Crosswind intervals where a proposed line intersects a simple parcel polygon."""
    hits: list[float] = []
    for (s1, t1), (s2, t2) in zip(polygon_st, polygon_st[1:]):
        if (s1 <= along < s2) or (s2 <= along < s1):
            fraction = (along - s1) / (s2 - s1)
            hits.append(t1 + fraction * (t2 - t1))
    hits.sort()
    return [(hits[i], hits[i + 1]) for i in range(0, len(hits) - 1, 2) if hits[i + 1] - hits[i] > 0.5]


def grid_points(
    polygon: list[tuple[float, float]],
    ux: float,
    uy: float,
    vx: float,
    vy: float,
    count: int = 9,
) -> list[tuple[float, float, float, float]]:
    min_x, max_x = min(x for x, _ in polygon), max(x for x, _ in polygon)
    min_y, max_y = min(y for _, y in polygon), max(y for _, y in polygon)
    # s is downwind distance and t is crosswind position in the same basis as the parcel.
    points: list[tuple[float, float, float, float]] = []
    for ix in range(count):
        x = min_x + (ix + 0.5) * (max_x - min_x) / count
        for iy in range(count):
            y = min_y + (iy + 0.5) * (max_y - min_y) / count
            if point_in_polygon((x, y), polygon):
                points.append((x, y, x * ux + y * uy, x * vx + y * vy))
    if len(points) < 8:
        # Refine equal-area cells; vertex averages may lie outside concave fields.
        if count < 272:
            return grid_points(polygon, ux, uy, vx, vy, count * 2)
        raise ValueError("Участок слишком узкий для расчётной сетки. Уточните контур.")
    return points


def simplify_ring(polygon: list[tuple[float, float]], tolerance_m: float = 8.0) -> list[tuple[float, float]]:
    """Remove lasso jitter while preserving corners and the closed field boundary."""
    points = list(polygon[:-1])
    changed = True
    while changed and len(points) > 3:
        changed = False
        for index in range(len(points)):
            a = points[index - 1]
            b = points[index]
            c = points[(index + 1) % len(points)]
            dx, dy = c[0] - a[0], c[1] - a[1]
            length2 = dx * dx + dy * dy
            if length2 <= 1e-9:
                distance = math.hypot(b[0] - a[0], b[1] - a[1])
            else:
                t = max(0.0, min(1.0, ((b[0] - a[0]) * dx + (b[1] - a[1]) * dy) / length2))
                distance = math.hypot(b[0] - (a[0] + t * dx), b[1] - (a[1] + t * dy))
            if distance <= tolerance_m:
                del points[index]
                changed = True
                break
    return points + [points[0]]


def segment_distance(point: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 <= 1e-12:
        return math.hypot(point[0] - a[0], point[1] - a[1])
    t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length2))
    return math.hypot(point[0] - (a[0] + t * dx), point[1] - (a[1] + t * dy))


def line_is_outside_polygon(
    start: tuple[float, float], end: tuple[float, float], polygon: list[tuple[float, float]],
    spacing_m: float = 5.0, min_clearance_m: float = 2.0,
) -> bool:
    """Reject an external planting segment if it enters or hugs the selected field."""
    length = math.hypot(end[0] - start[0], end[1] - start[1])
    steps = max(2, math.ceil(length / spacing_m))
    edges = list(zip(polygon, polygon[1:]))
    if any(segments_intersect(start, end, a, b) for a, b in edges):
        return False
    for index in range(steps + 1):
        fraction = index / steps
        point = (start[0] + fraction * (end[0] - start[0]), start[1] + fraction * (end[1] - start[1]))
        if point_in_polygon(point, polygon):
            return False
        if min(segment_distance(point, a, b) for a, b in edges) < min_clearance_m:
            return False
    return True


def trim_external_segment(start, end, polygon, min_length_m=35.0):
    """Keep a usable edge when only its offset endpoints hit a concave corner."""
    length = math.dist(start, end)
    if length < min_length_m:
        return None
    tx, ty = (end[0]-start[0])/length, (end[1]-start[1])/length
    for trim in (0.0, 5.0, 10.0, 20.0, 35.0, 50.0):
        if length-2*trim < min_length_m:
            break
        a = (start[0]+tx*trim, start[1]+ty*trim)
        b = (end[0]-tx*trim, end[1]-ty*trim)
        if line_is_outside_polygon(a, b, polygon, min_clearance_m=5.0):
            return a, b
    return None


def join_adjacent_belts(candidates, planning_polygon, parcel, min_length_m):
    """Meet at the intersection of adjacent offsets when both new legs fit."""
    by_edge = {belt["edge_index"]: dict(belt) for belt in candidates}
    edge_count = len(planning_polygon) - 1
    for edge, first in by_edge.items():
        second = by_edge.get((edge + 1) % edge_count)
        if second is None:
            continue
        nx, ny = first["outward"]
        mx, my = second["outward"]
        scale = 1 + nx * mx + ny * my
        # Limit the tip to three setbacks from the vertex at sharp turns.
        if scale < 2 / 9:
            continue
        vertex = planning_polygon[edge + 1]
        offset = first["offset_m"] / scale
        joint = (vertex[0] + offset * (nx + mx), vertex[1] + offset * (ny + my))
        legs = ((first, first["a"], joint), (second, joint, second["b"]))
        if not all(
            (end[0] - start[0]) * belt["axis_vector"][0] + (end[1] - start[1]) * belt["axis_vector"][1] >= min_length_m
            and line_is_outside_polygon(start, end, parcel, min_clearance_m=5.0)
            for belt, start, end in legs
        ):
            continue
        for belt, start, end in legs:
            belt.update(a=start, b=end, length_m=math.dist(start, end))
    return [by_edge[belt["edge_index"]] for belt in candidates]


def assess_candidate_lines(lines):
    try:
        return assess_belts(lines)
    except Exception as exc:
        return [{
            "available": False,
            "reason": f"ГИС-слои не удалось прочитать: {exc}",
            "blocked": False,
            "hard_conflict_pct": None,
            "landcover_shares_pct": {},
            "soil": {},
            "warnings": ["ГИС-слои не удалось прочитать; размещение сравнивается только по погодной модели."],
        } for _ in lines]


def has_mapped_conflict(assessment):
    return bool(assessment.get("landcover_samples") and assessment.get("blocked"))


def simulate(payload: dict[str, Any]) -> dict[str, Any]:
    model = load_model()
    reference_scenario = model.get("reference_scenario")
    supplied_weather = payload.get("weather")
    automatic_weather = supplied_weather is None
    if supplied_weather is not None and not isinstance(supplied_weather, dict):
        raise ValueError("Погодный сценарий должен быть объектом.")
    if automatic_weather and reference_scenario is None:
        raise ValueError("В модели нет автоматического погодного сценария. Переобучите модель из папки проекта.")
    weather = supplied_weather if not automatic_weather else reference_scenario
    wind_override = payload.get("wind_override")
    if wind_override is not None:
        if not isinstance(wind_override, dict) or not automatic_weather:
            raise ValueError("Изменение скорости задаётся объектом wind_override поверх архивного сценария.")
        weather = dict(weather)
        weather["wind_speed"] = number(wind_override.get("wind_speed"), "Скорость ветра", 0.5, 60)
        weather["wind_gust"] = number(wind_override.get("wind_gust", max(weather["wind_speed"], weather["wind_gust"])), "Порывы", 0.5, 75)
        if weather["wind_gust"] < weather["wind_speed"]:
            raise ValueError("Порывы должны быть не меньше средней скорости ветра.")
    design = payload.get("design", {})
    if not isinstance(weather, dict) or not isinstance(design, dict):
        raise ValueError("Не удалось загрузить погодный сценарий или параметры лесополосы.")

    custom_mode = "custom_belts" in design
    raw_count = str(design.get("strips", "auto")).strip().lower()
    requested_count: int | None = None
    if raw_count not in {"", "auto", "авто"}:
        try:
            count_value = float(raw_count)
        except (TypeError, ValueError):
            raise ValueError("\u0427\u0438\u0441\u043b\u043e \u043b\u0435\u0441\u043e\u043f\u043e\u043b\u043e\u0441 \u0434\u043e\u043b\u0436\u043d\u043e \u0431\u044b\u0442\u044c \u043f\u043e\u043b\u043e\u0436\u0438\u0442\u0435\u043b\u044c\u043d\u044b\u043c \u0446\u0435\u043b\u044b\u043c \u0447\u0438\u0441\u043b\u043e.") from None
        if not math.isfinite(count_value) or count_value < 1 or not count_value.is_integer():
            raise ValueError("\u0427\u0438\u0441\u043b\u043e \u043b\u0435\u0441\u043e\u043f\u043e\u043b\u043e\u0441 \u0434\u043e\u043b\u0436\u043d\u043e \u0431\u044b\u0442\u044c \u043f\u043e\u043b\u043e\u0436\u0438\u0442\u0435\u043b\u044c\u043d\u044b\u043c \u0446\u0435\u043b\u044b\u043c \u0447\u0438\u0441\u043b\u043e.")
        requested_count = int(count_value)
    species = next((item for item in SPECIES if item["id"] == design.get("species", "custom")), None)
    if species is None:
        raise ValueError("Неизвестная порода дерева.")
    height = number(design.get("height", species["height"]), "Высота деревьев", 4, 35)
    porosity = number(design.get("porosity", species["porosity"]), "Проницаемость", 0.1, 0.8)
    setback_m = 10.0
    try:
        ring = payload["polygon"]
    except (KeyError, TypeError):
        raise ValueError("Сначала обведите участок лассо на карте.") from None

    polygon, lon0, lat0 = local_polygon(ring)
    if has_self_intersection(polygon):
        raise ValueError("Контур пересекает сам себя. Перерисуйте участок одной замкнутой линией.")
    area_m2 = polygon_area(polygon)
    if area_m2 < 2500:
        raise ValueError("Площадь участка должна быть не меньше 0,25 га.")

    station_lat, station_lon = STATION_LAT, STATION_LON
    dlat = math.radians(lat0 - station_lat)
    dlon = math.radians(lon0 - station_lon)
    haversine = math.sin(dlat / 2) ** 2 + math.cos(math.radians(station_lat)) * math.cos(math.radians(lat0)) * math.sin(dlon / 2) ** 2
    station_distance_km = 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(haversine))) / 1000

    direction_names = ["\u0421", "\u0421\u0412", "\u0412", "\u042e\u0412", "\u042e", "\u042e\u0417", "\u0417", "\u0421\u0417"]
    if automatic_weather:
        direction_entries = reference_scenario.get("direction_counts") or [{
            "wind_from": reference_scenario.get("wind_from", 135),
            "sector_name": direction_names[round(float(reference_scenario.get("wind_from", 135)) / 45) % 8],
            "count": reference_scenario.get("event_count", 1),
        }]
        wind_scenarios = []
        for entry in direction_entries:
            count = int(entry.get("count", 0))
            if count <= 0:
                continue
            scenario_weather = dict(weather)
            scenario_weather["wind_from"] = float(entry["wind_from"])
            wind_scenarios.append({
                "weather": scenario_weather,
                "wind_from": float(entry["wind_from"]) % 360,
                "sector_name": direction_names[round(float(entry["wind_from"]) / 45) % 8],
                "event_count": count,
            })
    else:
        direction = number(weather.get("wind_from", 315), "Направление ветра", 0, 360) % 360
        manual_weather = dict(weather)
        manual_weather["wind_from"] = direction
        wind_scenarios = [{"weather": manual_weather, "wind_from": direction, "sector_name": direction_names[round(direction / 45) % 8], "event_count": 1}]

    if not wind_scenarios:
        raise ValueError("В архиве модели нет направлений пыльных бурь для расчёта.")
    total_events = sum(item["event_count"] for item in wind_scenarios)
    for item in wind_scenarios:
        item["weight"] = item["event_count"] / total_events

    planning_polygon = simplify_ring(polygon, tolerance_m=8.0)
    if has_self_intersection(planning_polygon) or polygon_area(planning_polygon) < area_m2 * 0.7:
        planning_polygon = polygon
    signed_area = sum(
        a[0] * b[1] - b[0] * a[1]
        for a, b in zip(planning_polygon, planning_polygon[1:])
    )
    ring_is_ccw = signed_area > 0
    candidates: list[dict[str, Any]] = []
    geometry_rejections: dict[int, str] = {}
    candidate_lookup: dict[tuple[tuple[int, int], tuple[int, int]], int] = {}
    min_edge_length_m = 35.0  # Stable candidate ids when comparing tree scenarios.
    if not custom_mode:
        for scenario in wind_scenarios:
            direction = scenario["wind_from"]
            wind_to = math.radians((direction + 180) % 360)
            downwind = (math.sin(wind_to), math.cos(wind_to))
            source = (-downwind[0], -downwind[1])
            proposals: list[tuple[float, dict[str, Any]]] = []
            for edge_index, (start, end) in enumerate(zip(planning_polygon, planning_polygon[1:])):
                dx, dy = end[0] - start[0], end[1] - start[1]
                length = math.hypot(dx, dy)
                if length < min_edge_length_m:
                    continue
                tangent = (dx / length, dy / length)
                outward = (dy / length, -dx / length) if ring_is_ccw else (-dy / length, dx / length)
                alignment = outward[0] * source[0] + outward[1] * source[1]
                if alignment < 0.25:
                    continue
                trim = min(setback_m * 0.5, length * 0.12)
                a = (
                    start[0] + tangent[0] * trim + outward[0] * setback_m,
                    start[1] + tangent[1] * trim + outward[1] * setback_m,
                )
                b = (
                    end[0] - tangent[0] * trim + outward[0] * setback_m,
                    end[1] - tangent[1] * trim + outward[1] * setback_m,
                )
                safe_segment = trim_external_segment(a, b, polygon, min_edge_length_m)
                if safe_segment is None:
                    geometry_rejections[edge_index] = "Внешний отступ пересекает поле или подходит к другой его стороне ближе 5 м."
                    continue
                a, b = safe_segment
                length_out = math.hypot(b[0] - a[0], b[1] - a[1])
                if length_out < min_edge_length_m * 0.65:
                    continue
                belt = {
                    "a": a,
                    "b": b,
                    "length_m": length_out,
                    "offset_m": setback_m,
                    "axis_name": "field_edge",
                    "axis_vector": tangent,
                    "outward": outward,
                    "axis_azimuth_deg": math.degrees(math.atan2(tangent[0], tangent[1])) % 180,
                    "wind_alignment": alignment,
                    "edge_index": edge_index,
                    "source_sectors": [{"wind_from": direction, "sector_name": scenario["sector_name"], "event_count": scenario["event_count"]}],
                }
                proposals.append((alignment * math.sqrt(length_out), belt))
            # Limit each weather sector to eight strong real boundary segments. This
            # avoids combinations of tiny lasso edges while retaining irregular sides.
            proposals.sort(key=lambda item: (item[0], item[1]["length_m"]), reverse=True)
            for _, belt in proposals[:8]:
                endpoints = sorted(((round(belt["a"][0] / 5), round(belt["a"][1] / 5)), (round(belt["b"][0] / 5), round(belt["b"][1] / 5))))
                key = (endpoints[0], endpoints[1])
                if key in candidate_lookup:
                    candidates[candidate_lookup[key]]["source_sectors"].extend(belt["source_sectors"])
                else:
                    candidate_lookup[key] = len(candidates)
                    candidates.append(belt)

    else:
        raw_lines = design["custom_belts"]
        if not isinstance(raw_lines, list) or len(raw_lines) > 32:
            raise ValueError("Можно нарисовать не более 32 лесополос.")
        lon_scale = math.cos(math.radians(lat0)) * math.pi / 180 * EARTH_RADIUS_M
        lat_scale = math.pi / 180 * EARTH_RADIUS_M
        for index, line in enumerate(raw_lines):
            if not isinstance(line, list) or len(line) != 2:
                raise ValueError("Каждая нарисованная полоса должна содержать две точки.")
            ends = []
            for point in line:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise ValueError("Точка полосы должна содержать долготу и широту.")
                lon = number(point[0], "Долгота полосы", -180, 180)
                lat = number(point[1], "Широта полосы", -85, 85)
                x, y = (lon-lon0)*lon_scale, (lat-lat0)*lat_scale
                if not (min(v[0] for v in polygon)-5000 <= x <= max(v[0] for v in polygon)+5000 and min(v[1] for v in polygon)-5000 <= y <= max(v[1] for v in polygon)+5000):
                    raise ValueError("Нарисованные полосы должны быть не дальше 5 км от поля.")
                ends.append((x,y))
            a, b = ends
            length = math.dist(a,b)
            if not 5 <= length <= 20000:
                raise ValueError("Длина нарисованной полосы должна быть от 5 м до 20 км.")
            tangent = ((b[0]-a[0])/length, (b[1]-a[1])/length)
            candidates.append({"a":a,"b":b,"length_m":length,"offset_m":0,
                "axis_name":"drawn","axis_vector":tangent,
                "axis_azimuth_deg":math.degrees(math.atan2(tangent[0],tangent[1]))%180,
                "wind_alignment":0,"edge_index":index,
                "source_sectors":[{"wind_from":w["wind_from"],"sector_name":w["sector_name"],"event_count":w["event_count"]} for w in wind_scenarios]})
    if not candidates and not custom_mode:
        raise ValueError("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u043e\u0441\u0442\u0440\u043e\u0438\u0442\u044c \u043b\u0435\u0441\u043e\u043f\u043e\u043b\u043e\u0441\u0443 \u043f\u043e \u0440\u0435\u0430\u043b\u044c\u043d\u043e\u0439 \u0433\u0440\u0430\u043d\u0438\u0446\u0435 \u0443\u0447\u0430\u0441\u0442\u043a\u0430 \u0434\u043b\u044f \u044d\u0442\u0438\u0445 \u043d\u0430\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0439 \u0432\u0435\u0442\u0440\u0430. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043a\u043e\u043d\u0442\u0443\u0440 \u0438 \u043f\u043e\u043f\u0440\u043e\u0431\u0443\u0439\u0442\u0435 \u0441\u043d\u043e\u0432\u0430.")
    def belt_line(belt):
        return [geographic_xy(*belt["a"], lon0, lat0), geographic_xy(*belt["b"], lon0, lat0)]

    unjoined_candidates = candidates
    if not custom_mode:
        candidates = join_adjacent_belts(candidates, planning_polygon, polygon, min_edge_length_m)
    candidate_lines = [belt_line(belt) for belt in candidates]
    candidate_gis = assess_candidate_lines(candidate_lines)
    if not custom_mode:
        # Keep the original usable edge when only the extended corner is blocked.
        retry = [i for i, assessment in enumerate(candidate_gis)
                 if has_mapped_conflict(assessment) and candidates[i] != unjoined_candidates[i]]
        if retry:
            original_lines = [belt_line(unjoined_candidates[i]) for i in retry]
            for index, line, assessment in zip(retry, original_lines, assess_candidate_lines(original_lines)):
                if not has_mapped_conflict(assessment):
                    candidates[index] = unjoined_candidates[index]
                    candidate_lines[index] = line
                    candidate_gis[index] = assessment

    # Cropland is a cover class, not a planting prohibition or ownership boundary.
    # Only mapped buildings and permanent water exclude a candidate here.
    usable_indices = [
        index for index, assessment in enumerate(candidate_gis)
        if custom_mode or not has_mapped_conflict(assessment)
    ]
    excluded_sides = [{
        "side": belt["edge_index"] + 1,
        "line": candidate_lines[index],
        "reason": "Карта показывает застройку или воду.",
    } for index, belt in enumerate(candidates) if index not in usable_indices]
    represented_edges = {belt["edge_index"] for belt in candidates}
    mode_scenario = max(wind_scenarios, key=lambda item: item["weight"])
    for edge_index, (a, b) in enumerate(zip(planning_polygon, planning_polygon[1:])):
        if custom_mode or edge_index in represented_edges:
            continue
        dx, dy = b[0]-a[0], b[1]-a[1]
        length = math.hypot(dx, dy)
        normal = (dy/length, -dx/length) if ring_is_ccw else (-dy/length, dx/length)
        alignments = [normal[0]*math.sin(math.radians(s["wind_from"])) + normal[1]*math.cos(math.radians(s["wind_from"])) for s in wind_scenarios]
        reason = geometry_rejections.get(edge_index)
        if length < min_edge_length_m:
            reason = "Сторона короче минимальных 35 м."
        elif max(alignments) < 0.25:
            reason = "Подветренная сторона или почти параллельна рассматриваемым ветрам."
        elif not reason:
            reason = "Не вошла в восемь наиболее подходящих сторон для каждого направления."
        excluded_sides.append({"side": edge_index+1, "line": [geographic_xy(*a,lon0,lat0), geographic_xy(*b,lon0,lat0)], "reason": reason})
    if not usable_indices and not custom_mode:
        raise ValueError("Все предложенные линии пересекают отмеченную на карте застройку или воду. Проверьте контур и причины ограничений; подходящий внешний вариант не найден.")
    candidates = [candidates[index] for index in usable_indices]
    candidate_gis = [candidate_gis[index] for index in usable_indices]
    candidate_lines = [candidate_lines[index] for index in usable_indices]

    points = grid_points(polygon, 1.0, 0.0, 0.0, 1.0, 33)
    # For every historical direction and candidate outer boundary line, precompute
    # shelter at each grid point for cumulative plans and manual selections.
    impacts: dict[tuple[int, int], dict[str, list[float]]] = {}
    baseline_by_scenario: list[float] = []
    for scenario_index, scenario in enumerate(wind_scenarios):
        scenario_weather = scenario["weather"]
        baseline = rf_predict(weather_features(scenario_weather))
        baseline_by_scenario.append(baseline)
        for candidate_index, belt in enumerate(candidates):
            ratios: list[float] = []
            risks: list[float] = []
            for x, y, _, _ in points:
                ratio = belt_wind_ratio(x, y, belt, scenario["wind_from"], height, porosity)
                if ratio < 1.0:
                    risk = rf_predict(weather_features(scenario_weather, ratio))
                else:
                    ratio, risk = 1.0, baseline
                ratios.append(ratio)
                risks.append(risk)
            impacts[(candidate_index, scenario_index)] = {"ratios": ratios, "risks": risks}

    baseline_risk = sum(scenario["weight"] * baseline_by_scenario[index] for index, scenario in enumerate(wind_scenarios))

    def evaluate_belts(chosen: list[int]) -> dict[str, Any]:
        weighted_risk = 0.0
        weighted_ratio = 0.0
        protected_share = 0.0
        sheltered_share_10pct = 0.0
        direction_metrics = []
        for scenario_index, scenario in enumerate(wind_scenarios):
            impact_rows = [impacts[(candidate_index, scenario_index)] for candidate_index in chosen]
            scenario_risk = 0.0
            scenario_ratio = 0.0
            protected_points = 0
            sheltered_points_10pct = 0
            for point_index in range(len(points)):
                best_ratio = 1.0
                best_risk = baseline_by_scenario[scenario_index]
                for impact in impact_rows:
                    ratio = impact["ratios"][point_index]
                    if ratio < best_ratio:
                        best_ratio = ratio
                        best_risk = impact["risks"][point_index]
                scenario_risk += best_risk
                scenario_ratio += best_ratio
                if best_ratio < 1.0:
                    protected_points += 1
                if best_ratio <= 0.9:
                    sheltered_points_10pct += 1
            weighted_risk += scenario["weight"] * scenario_risk / len(points)
            weighted_ratio += scenario["weight"] * scenario_ratio / len(points)
            protected_share += scenario["weight"] * protected_points / len(points)
            sheltered_share_10pct += scenario["weight"] * sheltered_points_10pct / len(points)
            direction_metrics.append({
                "baseline_risk": baseline_by_scenario[scenario_index],
                "risk": scenario_risk / len(points),
                "protected_share": protected_points / len(points),
                "sheltered_share_10pct": sheltered_points_10pct / len(points),
            })
        crop_values = [
            float(candidate_gis[index]["cropland_pct"])
            for index in chosen
            if candidate_gis[index].get("cropland_pct") is not None
        ]
        return {
            "positions": list(chosen),
            "risk": weighted_risk,
            "direction_metrics": direction_metrics,
            "wind_ratio": weighted_ratio,
            "protected_share": protected_share,
            "sheltered_share_10pct": sheltered_share_10pct,
            "length_m": sum(candidates[index]["length_m"] for index in chosen),
            "gis_unassessed": sum(not bool(candidate_gis[index].get("landcover_samples")) for index in chosen),
            "gis_conflicts": sum(bool(candidate_gis[index].get("blocked")) for index in chosen),
            "cropland_pct": sum(crop_values) / len(crop_values) if crop_values else None,
        }

    # Rank shelter directly, not a weather classifier that can be saturated or
    # non-monotonic in wind speed. This is a design heuristic, not an agronomic norm.
    min_wind_gain = 0.002  # 0.2 percentage points of weighted mean wind reduction.
    best_by_count: dict[int, dict[str, Any]] = {}
    chosen: list[int] = []
    current = evaluate_belts(chosen)
    for _ in range(0 if custom_mode else len(candidates)):
        ranked: list[tuple[tuple[Any, ...], int, dict[str, Any]]] = []
        for candidate_index in range(len(candidates)):
            if candidate_index in chosen:
                continue
            trial = evaluate_belts(chosen + [candidate_index])
            if current["wind_ratio"] - trial["wind_ratio"] < min_wind_gain:
                continue
            key = (
                trial["wind_ratio"], trial["gis_unassessed"],
                trial["length_m"], trial["positions"],
            )
            ranked.append((key, candidate_index, trial))
        if not ranked:
            break
        ranked.sort(key=lambda item: item[0])
        _, next_index, next_choice = ranked[0]
        chosen.append(next_index)
        current = next_choice
        best_by_count[len(chosen)] = current

    recommended_belt_ids = list(chosen)
    selected_belts_provided = "selected_belts" in design or custom_mode
    selected_belt_ids = recommended_belt_ids
    if selected_belts_provided:
        raw_selected = design.get("selected_belts", list(range(len(candidates))))
        if not isinstance(raw_selected, list):
            raise ValueError("selected_belts must be a list of belt ids.")
        if any(not isinstance(value, int) or isinstance(value, bool) for value in raw_selected):
            raise ValueError("Belt ids must be integers.")
        selected_belt_ids = list(dict.fromkeys(raw_selected))
        if any(value < 0 or value >= len(candidates) for value in selected_belt_ids):
            raise ValueError("A selected belt id is outside the available candidate list.")
        selected_count = len(selected_belt_ids)
        selected_choice = evaluate_belts(selected_belt_ids)
        option_choices = {selected_count: selected_choice}
    else:
        selected_count = requested_count if requested_count is not None else len(recommended_belt_ids)
        if selected_count == 0 and not best_by_count:
            selected_choice = evaluate_belts([])
            option_choices = {0: selected_choice}
        else:
            if selected_count not in best_by_count:
                maximum_available = max(best_by_count, default=0)
                raise ValueError(
                    f"\u0414\u043b\u044f \u044d\u0442\u043e\u0433\u043e \u043a\u043e\u043d\u0442\u0443\u0440\u0430 \u043c\u043e\u0434\u0435\u043b\u044c \u0440\u0430\u0441\u0441\u0447\u0438\u0442\u0430\u043b\u0430 \u0432\u0430\u0440\u0438\u0430\u043d\u0442\u044b \u0434\u043e {maximum_available} \u043b\u0438\u043d\u0438\u0439. "
                    "\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0430\u0432\u0442\u043e\u043f\u043e\u0434\u0431\u043e\u0440 \u0438\u043b\u0438 \u0438\u0437\u043c\u0435\u043d\u0438\u0442\u0435 \u043a\u043e\u043d\u0442\u0443\u0440."
                )
            selected_choice = best_by_count[selected_count]
            selected_belt_ids = list(selected_choice["positions"])
            option_choices = best_by_count

    selection_mode = "drawn" if custom_mode else "manual" if selected_belts_provided or requested_count is not None else "auto"
    if selected_belts_provided and selected_count == 0:
        selection_reason = "Все полосы отключены. Скорость ветра на поле остаётся исходной."
    elif selected_belts_provided:
        selection_reason = (
            f"Вручную включено линий: {selected_count}. "
            f"Среднее ослабление по полю и розе ветров: {(1-selected_choice['wind_ratio'])*100:.1f}%. "
            "Скорость и площадь ослабления для выбранного направления показаны выше."
        )
    elif selected_count == 0:
        selection_reason = (
            "Заметная защита доступными внешними линиями не найдена. "
            "Ни одна линия не уменьшает взвешенную среднюю скорость хотя бы на 0,2 п.п. "
            "Посадка автоматически не рекомендована; доступные линии можно проверить вручную."
        )
    else:
        selection_reason = (
            "Полосы добавлены по снижению средней скорости ветра на поле с учётом частоты направлений. "
            "Подбор остановлен: подходящие стороны исчерпаны либо следующая линия даёт менее 0,2 п.п. "
            "дополнительного ослабления. Это настройка алгоритма, не норматив посадки. "
            "Индекс RF показан для сравнения и не определяет расположение."
        )

    gis_available = any(item.get("landcover_samples") for item in candidate_gis)
    least_unassessed = selected_choice["gis_unassessed"]
    least_gis_conflicts = selected_choice["gis_conflicts"]
    selected_axis_azimuth = candidates[selected_belt_ids[0]]["axis_azimuth_deg"] if selected_belt_ids else 0.0
    result_options: list[dict[str, Any]] = []

    for option_id, (strip_count, choice) in enumerate(sorted(option_choices.items()), start=1):
        line_coordinates: list[list[list[float]]] = []
        zone_coordinates: list[list[list[float]]] = []
        zone_directions: list[dict[str, Any]] = []
        belt_sectors: list[list[str]] = []
        belt_sector_counts: list[list[dict[str, Any]]] = []
        for candidate_index in choice["positions"]:
            belt = candidates[candidate_index]
            ax, ay = belt["a"]
            bx, by = belt["b"]
            line_coordinates.append(candidate_lines[candidate_index])
            dominant_sector = max(belt["source_sectors"], key=lambda item: item["event_count"])
            wind_to_deg = (dominant_sector["wind_from"] + 180) % 360
            wind_to = math.radians(wind_to_deg)
            ux, uy = math.sin(wind_to), math.cos(wind_to)
            reach_x, reach_y = ux * height * 20, uy * height * 20
            zone_coordinates.append([
                geographic_xy(ax, ay, lon0, lat0),
                geographic_xy(bx, by, lon0, lat0),
                geographic_xy(bx + reach_x, by + reach_y, lon0, lat0),
                geographic_xy(ax + reach_x, ay + reach_y, lon0, lat0),
                geographic_xy(ax, ay, lon0, lat0),
            ])
            belt_sectors.append([entry["sector_name"] for entry in belt["source_sectors"]])
            belt_sector_counts.append([{ "sector_name": entry["sector_name"], "count": entry["event_count"] } for entry in belt["source_sectors"]])
            zone_directions.append({
                "from_sector": dominant_sector["sector_name"],
                "to_sector": direction_names[round(wind_to_deg / 45) % 8],
                "count": dominant_sector["event_count"],
            })
        reduction = (baseline_risk - choice["risk"]) / baseline_risk * 100 if baseline_risk > 1e-9 else None
        mode_wind = max(wind_scenarios, key=lambda item: item["event_count"])["wind_from"]
        mode_w = math.radians((mode_wind + 180) % 360)
        mode_ux, mode_uy = math.sin(mode_w), math.cos(mode_w)
        if choice["positions"]:
            axis_bx, axis_by = candidates[choice["positions"][0]]["axis_vector"]
            axis_wind_angle = math.degrees(math.acos(max(-1.0, min(1.0, abs(axis_bx * mode_ux + axis_by * mode_uy)))))
        else:
            axis_wind_angle = 0.0
        result_options.append({
            "id": option_id,
            "strips": strip_count,
            "belt_ids": list(choice["positions"]),
            "risk": choice["risk"],
            "reduction_pct": reduction,
            "mean_wind_ratio": choice["wind_ratio"],
            "protected_share": choice["protected_share"],
            "sheltered_share_10pct": choice["sheltered_share_10pct"],
            "length_m": choice["length_m"],
            "axis_azimuth_deg": candidates[choice["positions"][0]]["axis_azimuth_deg"] if choice["positions"] else 0.0,
            "wind_angle_deg": axis_wind_angle,
            "offsets_m": [candidates[index]["offset_m"] for index in choice["positions"]],
            "belt_sectors": belt_sectors,
            "belt_sector_counts": belt_sector_counts,
            "zone_directions": zone_directions,
            "recommended": not selected_belts_provided and strip_count == selected_count,
            "lines": line_coordinates,
            "zones": zone_coordinates,
            "gis_assessment": combine_assessments([candidate_gis[index] for index in choice["positions"]]),
            "gis_lines": [candidate_gis[index] for index in choice["positions"]],
            "belt_marginal_wind_pp": {
                str(index): max(0.0, (evaluate_belts([i for i in choice["positions"] if i != index])["wind_ratio"] - choice["wind_ratio"]) * 100)
                for index in choice["positions"]
            },
        })

        # One direction at a time: the map must not combine incompatible winds.
        size = 49
        domain_points = list(polygon) + [p for i in choice["positions"] for p in (candidates[i]["a"],candidates[i]["b"])]
        min_x, max_x = min(x for x, _ in domain_points), max(x for x, _ in domain_points)
        min_y, max_y = min(y for _, y in domain_points), max(y for _, y in domain_points)
        margin = height * 25
        min_x, max_x = min_x-margin, max_x+margin
        min_y, max_y = min_y-margin, max_y+margin
        chosen_belts = [candidates[index] for index in choice["positions"]]
        result_options[-1]["wind_field"] = {
            "size": size,
            "model": {"height": height, "porosity": porosity, "decay": 0.15, "taper_start_h": 15, "reach_h": 20},
            "origin": [lon0, lat0],
            "belts_xy": [{"a": belt["a"], "b": belt["b"]} for belt in chosen_belts],
            "bounds_xy": [min_x,min_y,max_x,max_y],
            "bounds": [geographic_xy(min_x, min_y, lon0, lat0), geographic_xy(max_x, max_y, lon0, lat0)],
            "scenarios": [{
                "wind_from": scenario["wind_from"], "sector_name": scenario["sector_name"],
                "weight": scenario["weight"], "speed_ms": scenario["weather"]["wind_speed"],
                **choice["direction_metrics"][si],
                "field_mean_ratio": sum(min((impacts[(i, si)]["ratios"][j] for i in choice["positions"]), default=1.0) for j in range(len(points))) / len(points),
                "field_min_ratio": min((impacts[(i, si)]["ratios"][j] for i in choice["positions"] for j in range(len(points))), default=1.0),
                "ratios": [field_ratio(min_x + ix * (max_x - min_x) / (size - 1),
                                       min_y + iy * (max_y - min_y) / (size - 1),
                                       chosen_belts, scenario["wind_from"], height, porosity)
                           for iy in range(size) for ix in range(size)],
            } for si, scenario in enumerate(wind_scenarios)],
        }

    selected_option = next(option for option in result_options if option["strips"] == selected_count)
    available_belts = [
        {
            "id": index,
            "length_m": candidates[index]["length_m"],
            "axis_azimuth_deg": candidates[index]["axis_azimuth_deg"],
            "wind_sectors": list(dict.fromkeys(entry["sector_name"] for entry in candidates[index]["source_sectors"])),
            "wind_sector_counts": [{ "sector_name": entry["sector_name"], "count": entry["event_count"] } for entry in candidates[index]["source_sectors"]],
            "line": candidate_lines[index],
            "gis_assessment": candidate_gis[index],
            "field_wind_reduction_pct": (1-evaluate_belts([index])["wind_ratio"])*100,
            "main_wind_angle_deg": math.degrees(math.asin(min(1.0, abs(
                candidates[index]["axis_vector"][0] * math.cos(math.radians(mode_scenario["wind_from"]))
                - candidates[index]["axis_vector"][1] * math.sin(math.radians(mode_scenario["wind_from"]))
            )))),
        }
        for index in range(len(candidates))
    ]
    mode_direction = reference_scenario.get("wind_from", 135) if automatic_weather else weather.get("wind_from", 315)
    mode_name = direction_names[round(float(mode_direction) / 45) % 8]
    scenario_result = dict(weather)
    scenario_result["wind_from"] = float(mode_direction)
    scenario_result["source"] = "архив эпизодов пыльных бурь Элисты, 2010–2024" if automatic_weather else "ручной сценарий"
    scenario_result["event_count"] = reference_scenario.get("event_count", 0) if automatic_weather else 0
    scenario_result["period"] = reference_scenario.get("period", "2010–2024") if automatic_weather else ""
    scenario_result["basis"] = (
        "\u041f\u043e\u0433\u043e\u0434\u043d\u044b\u0435 \u043f\u0430\u0440\u0430\u043c\u0435\u0442\u0440\u044b \u0432\u0437\u044f\u0442\u044b \u043a\u0430\u043a \u043c\u0435\u0434\u0438\u0430\u043d\u044b \u0441\u0442\u0440\u043e\u043a \u0441 \u043c\u0435\u0442\u043a\u043e\u0439 \u043f\u044b\u043b\u044c\u043d\u043e\u0439 \u0431\u0443\u0440\u0438; "
        "\u0432\u0441\u0435 \u0441\u0435\u043a\u0442\u043e\u0440\u044b \u0432\u0435\u0442\u0440\u0430 \u0432\u0437\u0432\u0435\u0448\u0435\u043d\u044b \u043f\u043e \u0447\u0438\u0441\u043b\u0443 \u0442\u0430\u043a\u0438\u0445 \u043d\u0430\u0431\u043b\u044e\u0434\u0435\u043d\u0438\u0439."
        if automatic_weather else "\u0417\u0430\u0434\u0430\u043d \u043e\u0434\u0438\u043d \u0440\u0443\u0447\u043d\u043e\u0439 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u0439 \u0438 \u043e\u0434\u043d\u043e \u043d\u0430\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u0432\u0435\u0442\u0440\u0430."
    )
    if wind_override is not None:
        scenario_result["source"] = "архивная роза ветров, скорость задана пользователем"
        scenario_result["basis"] = "Скорость и порывы заданы пользователем. Частоты направлений и остальные погодные параметры сохранены из архивного сценария."
    scenario_result["wind_overridden"] = wind_override is not None
    scenario_result["wind_sector_name"] = mode_name

    placement_reason = (
        f"\u041b\u0438\u043d\u0438\u0438 \u043f\u0440\u0435\u0434\u043b\u043e\u0436\u0435\u043d\u044b \u0441\u043d\u0430\u0440\u0443\u0436\u0438 \u043f\u043e\u043b\u044f, \u0441 \u043e\u0442\u0441\u0442\u0443\u043f\u043e\u043c {setback_m:.0f} \u043c \u043e\u0442 \u0435\u0433\u043e \u043d\u0430\u0432\u0435\u0442\u0440\u0435\u043d\u043d\u044b\u0445 \u0441\u0442\u043e\u0440\u043e\u043d, \u0447\u0442\u043e\u0431\u044b \u043d\u0435 \u0437\u0430\u043d\u0438\u043c\u0430\u0442\u044c \u043f\u0430\u0448\u043d\u044e. "
        "\u0421\u0442\u043e\u0440\u043e\u043d\u044b \u0432\u044b\u0431\u0438\u0440\u0430\u044e\u0442\u0441\u044f \u043f\u043e \u043d\u0430\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u044f\u043c \u0432\u0435\u0442\u0440\u0430 \u0438\u0437 \u0430\u0440\u0445\u0438\u0432\u0430 \u043f\u044b\u043b\u044c\u043d\u044b\u0445 \u0431\u0443\u0440\u044c. "
        "\u0414\u043e\u0441\u0442\u0443\u043f\u043d\u043e\u0441\u0442\u044c \u0437\u0435\u043c\u043b\u0438 \u0437\u0430 \u0433\u0440\u0430\u043d\u0438\u0446\u0435\u0439 \u043a\u043e\u043d\u0442\u0443\u0440\u0430, \u0434\u043e\u0440\u043e\u0433\u0438 \u0438 \u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u044f \u043f\u043e\u0441\u0430\u0434\u043a\u0438 \u043d\u0443\u0436\u043d\u043e \u043f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c \u043e\u0442\u0434\u0435\u043b\u044c\u043d\u043e."
    )
    
    if custom_mode:
        placement_reason = "Линии нарисованы пользователем и рассчитаны в указанных местах, в том числе внутри поля. Автоматический отступ не применяется. Проверка места по картам показана отдельно; конфликтные линии не скрываются из пользовательского сценария."
    selected_axis_azimuth = selected_option["axis_azimuth_deg"]
    return {
        "design": {"species": species["id"], "species_name": species["name"], "height": height,
                   "porosity": porosity, "note": SPECIES_NOTE, "placement_mode": "drawn" if custom_mode else "auto"},
        "wind_profile": [profile_ratio(step, porosity) for step in range(21)],
        "sample_count": len(points),
        "area_ha": area_m2 / 10_000,
        "area_m2": area_m2,
        "station_distance_km": station_distance_km,
        "wind_from": float(mode_direction),
        "wind_to": (float(mode_direction) + 180) % 360,
        "scenario": scenario_result,
        "direction_counts": [
            {"wind_from": item["wind_from"], "sector_name": item["sector_name"], "count": item["event_count"]}
            for item in wind_scenarios
        ] if automatic_weather else [],
        "selection_mode": selection_mode,
        "selected_strips": selected_count,
        "selected_belt_ids": selected_belt_ids,
        "recommended_belt_ids": recommended_belt_ids,
        "available_belts": available_belts,
        "excluded_sides": excluded_sides,
        "selection_thresholds": {"min_mean_wind_gain": min_wind_gain},
        "selection_reason": selection_reason,
        "planting_location": "user_drawn" if custom_mode else "outside_windward_perimeter",
        "setback_m": setback_m,
        "orientation": {
            "axis_azimuth_deg": selected_axis_azimuth,
            "placement_reason": placement_reason,
        },
        "baseline_risk": baseline_risk,
        "model_label": "экспериментальный балл погодной модели (Random Forest)",
        "options": result_options,
        "gis_method": {
            "layers": ["Copernicus DEM GLO-30", "ESA WorldCover 2021", "SoilGrids 250 m"],
            "purpose": "Предварительная проверка рельефа, земного покрова и почв вдоль внешних линий посадки.",
            "conflict_rule": "Линия помечается конфликтной, если вдоль неё найден хотя бы один пиксель ESA WorldCover класса застройки или постоянной воды.",
            "land_rights": "Класс WorldCover 40 может обозначать пашню, но кадастровые границы и сведения о собственнике не загружены; линию в таком покрове необходимо проверить по правам на землю.",
            "not_loaded": ["кадастровые границы участков", "дороги и полосы отвода", "границы аэропортов и приаэродромные ограничения"],
            "limits": "Уклон, ориентировочное направление вниз по склону и SoilGrids показываются как справочные признаки, но сейчас не влияют на выбор размещения и не являются признаками погодного Random Forest. WorldCover отдельно выявляет отмеченные на карте пиксели застройки и воды, но может пропускать узкие дороги и окрестности ВПП; он не заменяет кадастровые, дорожные и аэродромные ограничения. Слои не выбирают породу дерева. Направление потока не является полноценным гидрологическим моделированием.",
        },
        "model": {
            "name": model.get("name", "Random Forest"),
            "trees": len(model["trees"]),
            "features": model["features"],
        },
        "note": "Индекс показывает относительный результат сценарного прогона модели Элисты; это не калиброванная вероятность пыльной бури.",
    }


def geographic_xy(x: float, y: float, lon0: float, lat0: float) -> list[float]:
    lon_scale = math.cos(math.radians(lat0)) * math.pi / 180 * EARTH_RADIUS_M
    lat_scale = math.pi / 180 * EARTH_RADIUS_M
    return [lon0 + x / lon_scale, lat0 + y / lat_scale]


app = FastAPI(title="ПОЛЕ · ЛЕС API", version="1.0.0")


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"error": str(exc)})


@app.get("/api/health")
def health() -> dict[str, Any]:
    gis_status = gis_data_status()
    try:
        model = load_model()
    except ValueError as exc:
        return {"ok": False, "model": None, "trees": 0, "region": REGION_NAME, "message": str(exc), "gis": gis_status}
    return {
        "ok": True,
        "model": model.get("name"),
        "trees": len(model["trees"]),
        "region": REGION_NAME,
        "reference_scenario": model.get("reference_scenario"),
        "species": SPECIES,
        "species_note": SPECIES_NOTE,
        "gis": gis_status,
    }


@app.post("/api/simulate", response_model=None)
async def simulate_endpoint(request: Request) -> JSONResponse | dict[str, Any]:
    try:
        body = await request.body()
        if not body or len(body) > 1_000_000:
            raise ValueError("Размер запроса должен быть меньше 1 МБ.")
        payload = json.loads(body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Тело запроса должно быть JSON-объектом.")
        return await run_in_threadpool(simulate, payload)
    except (ValueError, KeyError, json.JSONDecodeError) as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    except Exception as exc:  # keep errors actionable in the local prototype
        return JSONResponse(status_code=500, content={"error": f"Ошибка расчёта: {exc}"})


def frontend_index() -> FileResponse:
    if not FRONTEND_INDEX.is_file():
        raise HTTPException(
            status_code=503,
            detail="Интерфейс ещё не собран. Выполните npm.cmd install и npm.cmd run build в папке frontend.",
        )
    return FileResponse(FRONTEND_INDEX)


@app.get("/", include_in_schema=False)
def frontend_root() -> FileResponse:
    return frontend_index()


app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets"), check_dir=False), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def frontend_fallback(path: str) -> FileResponse:
    if path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Эндпоинт не найден.")
    candidate = (FRONTEND_DIST / path).resolve()
    if FRONTEND_DIST.resolve() not in candidate.parents:
        raise HTTPException(status_code=404, detail="Файл не найден.")
    if candidate.is_file():
        return FileResponse(candidate)
    return frontend_index()


def main() -> None:
    import uvicorn

    host = os.environ.get("FOREST_HOST", "0.0.0.0")
    port = int(os.environ.get("FOREST_PORT", str(PORT)))
    print(f"API цифрового двойника запущен: http://127.0.0.1:{port}")
    if not MODEL_PATH.exists():
        print("Модель Элисты не найдена; сначала выполните tools/train_elista.py.")
    print("Остановите сервер сочетанием Ctrl+C.")
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
