"""Unit normalisation, scale classification and interpolation helpers.

ORCA stores everything in SI internally (metres, km/h, degC, UTC) and converts
only at the presentation edge. Knots are offered alongside km/h because Indian
maritime users routinely work in knots.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

# India Standard Time is UTC+05:30 with no daylight saving.
IST = timezone(timedelta(hours=5, minutes=30), name="IST")

KMH_PER_KNOT = 1.852
MS_TO_KMH = 3.6


# ---------------------------------------------------------------------------
# Conversions
# ---------------------------------------------------------------------------


def kmh_to_knots(kmh: float | None) -> float | None:
    return None if kmh is None else kmh / KMH_PER_KNOT


def knots_to_kmh(kn: float | None) -> float | None:
    return None if kn is None else kn * KMH_PER_KNOT


def ms_to_kmh(ms: float | None) -> float | None:
    return None if ms is None else ms * MS_TO_KMH


def kelvin_to_celsius(k: float | None) -> float | None:
    return None if k is None else k - 273.15


def to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def to_ist(dt: datetime) -> datetime:
    return to_utc(dt).astimezone(IST)


def format_ist(dt: datetime | None) -> str | None:
    """Render a UTC instant for an Indian user, e.g. '26 Aug 2026, 18:00 IST'."""
    if dt is None:
        return None
    return to_ist(dt).strftime("%d %b %Y, %H:%M IST")


# ---------------------------------------------------------------------------
# Interpolation
# ---------------------------------------------------------------------------


def interpolate(value: float, xs: list[float], ys: list[float]) -> float:
    """Piecewise-linear interpolation, clamped at both ends.

    This is the single mechanism behind every ORCA sub-score, so that each
    score is traceable to the documented anchor points in thresholds.toml.
    """
    if not xs or len(xs) != len(ys):
        raise ValueError("interpolate: xs and ys must be non-empty and equal length")
    if value <= xs[0]:
        return float(ys[0])
    if value >= xs[-1]:
        return float(ys[-1])
    for i in range(1, len(xs)):
        if value <= xs[i]:
            x0, x1 = xs[i - 1], xs[i]
            y0, y1 = ys[i - 1], ys[i]
            if x1 == x0:
                return float(y1)
            frac = (value - x0) / (x1 - x0)
            return float(y0 + frac * (y1 - y0))
    return float(ys[-1])


def decay(value: float, full: float, zero: float) -> float:
    """Linear decay from 1.0 at `full` to 0.0 at `zero`. Clamped to [0, 1].

    Used by the confidence engine so that 'freshness' and 'spatial relevance'
    are measured quantities rather than opinions.
    """
    if zero == full:
        return 1.0 if value <= full else 0.0
    if value <= full:
        return 1.0
    if value >= zero:
        return 0.0
    return float(1.0 - (value - full) / (zero - full))


def clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


# ---------------------------------------------------------------------------
# Standard scale classification (cited standards, not invented bands)
# ---------------------------------------------------------------------------

# Beaufort wind force scale (WMO), upper bound of each force in km/h.
_BEAUFORT_UPPER_KMH = [1, 5, 11, 19, 28, 38, 49, 61, 74, 88, 102, 117]
_BEAUFORT_LABEL = [
    "Calm",
    "Light air",
    "Light breeze",
    "Gentle breeze",
    "Moderate breeze",
    "Fresh breeze",
    "Strong breeze",
    "Near gale",
    "Gale",
    "Strong gale",
    "Storm",
    "Violent storm",
    "Hurricane force",
]


def beaufort_force(kmh: float | None) -> tuple[int, str] | None:
    """Classify a 10 m wind speed on the Beaufort scale."""
    if kmh is None:
        return None
    for i, upper in enumerate(_BEAUFORT_UPPER_KMH):
        if kmh < upper:
            return i, _BEAUFORT_LABEL[i]
    return 12, _BEAUFORT_LABEL[12]


# WMO Douglas sea state, upper bound of significant wave height in metres.
_DOUGLAS_UPPER_M = [0.0, 0.1, 0.5, 1.25, 2.5, 4.0, 6.0, 9.0, 14.0]
_DOUGLAS_LABEL = [
    "Calm (glassy)",
    "Calm (rippled)",
    "Smooth",
    "Slight",
    "Moderate",
    "Rough",
    "Very rough",
    "High",
    "Very high",
    "Phenomenal",
]


def douglas_sea_state(wave_height_m: float | None) -> tuple[int, str] | None:
    """Classify significant wave height on the WMO Douglas sea state scale."""
    if wave_height_m is None:
        return None
    if wave_height_m <= 0.0:
        return 0, _DOUGLAS_LABEL[0]
    for i, upper in enumerate(_DOUGLAS_UPPER_M):
        if wave_height_m <= upper:
            return i, _DOUGLAS_LABEL[i]
    return 9, _DOUGLAS_LABEL[9]


def compass_point(degrees: float | None) -> str | None:
    """16-point compass label for a direction in degrees."""
    if degrees is None:
        return None
    points = [
        "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
    ]
    idx = int((degrees % 360) / 22.5 + 0.5) % 16
    return points[idx]


# ---------------------------------------------------------------------------
# WMO weather code descriptions (as documented by Open-Meteo)
# ---------------------------------------------------------------------------

WMO_WEATHER_CODES: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow fall",
    73: "Moderate snow fall",
    75: "Heavy snow fall",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def weather_code_text(code: int | float | None) -> str | None:
    if code is None:
        return None
    return WMO_WEATHER_CODES.get(int(code), f"WMO code {int(code)}")


# ---------------------------------------------------------------------------
# Range sanity checks (external JSON is never trusted blindly)
# ---------------------------------------------------------------------------

PLAUSIBLE_RANGES: dict[str, tuple[float, float]] = {
    "wave_height": (0.0, 30.0),          # m
    "swell_height": (0.0, 30.0),         # m
    "wave_period": (0.0, 30.0),          # s
    "swell_period": (0.0, 30.0),         # s
    "wave_direction": (0.0, 360.0),      # deg
    "current_velocity": (0.0, 40.0),     # km/h
    "current_direction": (0.0, 360.0),   # deg
    "sst": (-2.0, 40.0),                 # degC
    "wind_speed": (0.0, 300.0),          # km/h
    "wind_gusts": (0.0, 400.0),          # km/h
    "wind_direction": (0.0, 360.0),      # deg
    "air_temperature": (-60.0, 60.0),    # degC
    "surface_pressure": (800.0, 1100.0), # hPa
    "precipitation": (0.0, 500.0),       # mm
    "chlorophyll_a": (0.0, 100.0),       # mg m^-3
}


def is_plausible(variable: str, value: float | None) -> bool:
    """Range-sanity check. Unknown variables pass; None fails."""
    if value is None:
        return False
    rng = PLAUSIBLE_RANGES.get(variable)
    if rng is None:
        return True
    lo, hi = rng
    return lo <= value <= hi
