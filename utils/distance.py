"""
REDPULSE — Distance & Geodesic Utility
Calculates straight-line (geodesic) distance in kilometers using the Haversine formula.
Validates coordinate ranges (-90..90 latitude, -180..180 longitude) and handles missing data safely.
"""

from math import radians, sin, cos, sqrt, atan2
from typing import Optional


def calculate_distance(lat1, lon1, lat2, lon2) -> Optional[float]:
    """
    Returns straight-line distance in kilometers using the Haversine formula.
    Safely validates coordinate bounds and types. Returns None if invalid or missing.
    """
    if lat1 is None or lon1 is None or lat2 is None or lon2 is None:
        return None

    try:
        f_lat1 = float(lat1)
        f_lon1 = float(lon1)
        f_lat2 = float(lat2)
        f_lon2 = float(lon2)
    except (ValueError, TypeError):
        return None

    # Validate coordinate bounds
    if not (-90.0 <= f_lat1 <= 90.0 and -180.0 <= f_lon1 <= 180.0):
        return None
    if not (-90.0 <= f_lat2 <= 90.0 and -180.0 <= f_lon2 <= 180.0):
        return None

    # Earth radius in kilometers
    R = 6371.0

    r_lat1 = radians(f_lat1)
    r_lon1 = radians(f_lon1)
    r_lat2 = radians(f_lat2)
    r_lon2 = radians(f_lon2)

    dlat = r_lat2 - r_lat1
    dlon = r_lon2 - r_lon1

    a = sin(dlat / 2.0) ** 2 + cos(r_lat1) * cos(r_lat2) * sin(dlon / 2.0) ** 2
    c = 2.0 * atan2(sqrt(a), sqrt(max(0.0, 1.0 - a)))

    return round(R * c, 2)