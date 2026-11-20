"""Transparent scenario model, not a CFD solution or a calibrated species model."""

import math

SPECIES = [
    {"id": "custom", "name": "Свои параметры", "height": 15, "porosity": 0.35},
    {"id": "elm", "name": "Вяз приземистый", "height": 12, "porosity": 0.40},
    {"id": "poplar", "name": "Тополь сибирский", "height": 20, "porosity": 0.35},
    {"id": "maple", "name": "Клён татарский", "height": 6, "porosity": 0.45},
]
SPECIES_NOTE = (
    "Высота и проницаемость — условные сценарные настройки, а не измерения из статей "
    "или нормативы для породы. Укажите параметры своего насаждения. Возраст, сезон, "
    "число рядов и приживаемость отдельно не моделируются. При одинаковых H и p результат одинаков."
)


def profile_ratio(distance_h, porosity):
    """Original exponential deficit, smoothly tapered over 15–20H to ambient wind."""
    if distance_h < 0 or distance_h >= 20:
        return 1.0
    taper = max(0.0, min(1.0, (20 - distance_h) / 5))
    taper = taper * taper * (3 - 2 * taper)
    return 1 - (1 - porosity) * math.exp(-0.15 * distance_h) * taper


def belt_wind_ratio(x, y, belt, wind_from, height, porosity):
    """Trace upstream to the finite belt. Oblique incidence reduces its effect."""
    angle = math.radians((wind_from + 180) % 360)
    rx, ry = -math.sin(angle), -math.cos(angle)
    ax, ay = belt["a"]
    bx, by = belt["b"]
    ex, ey = bx - ax, by - ay
    length = math.hypot(ex, ey)
    denominator = rx * ey - ry * ex
    if length < 1e-9 or abs(denominator) < 1e-9:
        return 1.0
    qx, qy = ax - x, ay - y
    distance = (qx * ey - qy * ex) / denominator
    fraction = (qx * ry - qy * rx) / denominator
    if distance < 0 or not -1e-9 <= fraction <= 1 + 1e-9:
        return 1.0
    incidence = min(1.0, abs(denominator) / length)
    return 1 - incidence * (1 - profile_ratio(distance / height, porosity))


def field_ratio(x, y, belts, wind_from, height, porosity):
    # Multiple belts use the strongest shelter, not an unjustified product.
    return min((belt_wind_ratio(x, y, b, wind_from, height, porosity) for b in belts), default=1.0)
