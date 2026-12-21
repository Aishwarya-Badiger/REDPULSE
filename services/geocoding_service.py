import hashlib
import json
import logging
import os
import requests

from models import db, GeocodingCache

logger = logging.getLogger(__name__)

# Fallback reference dictionary for major Indian locations
PRECONFIGURED_COORDINATES = {
    "bangalore": {"lat": 12.9716, "lng": 77.5946, "state": "Karnataka", "district": "Bangalore Urban", "country": "India"},
    "bengaluru": {"lat": 12.9716, "lng": 77.5946, "state": "Karnataka", "district": "Bangalore Urban", "country": "India"},
    "mumbai": {"lat": 19.0760, "lng": 72.8777, "state": "Maharashtra", "district": "Mumbai City", "country": "India"},
    "delhi": {"lat": 28.6139, "lng": 77.2090, "state": "Delhi", "district": "New Delhi", "country": "India"},
    "hyderabad": {"lat": 17.3850, "lng": 78.4867, "state": "Telangana", "district": "Hyderabad", "country": "India"},
    "chennai": {"lat": 13.0827, "lng": 80.2707, "state": "Tamil Nadu", "district": "Chennai", "country": "India"},
    "kolkata": {"lat": 22.5726, "lng": 88.3639, "state": "West Bengal", "district": "Kolkata", "country": "India"},
    "pune": {"lat": 18.5204, "lng": 73.8567, "state": "Maharashtra", "district": "Pune", "country": "India"},
    "ahmedabad": {"lat": 23.0225, "lng": 72.5714, "state": "Gujarat", "district": "Ahmedabad", "country": "India"},
    "hubli": {"lat": 15.3647, "lng": 75.1240, "state": "Karnataka", "district": "Dharwad", "country": "India"},
    "dharwad": {"lat": 15.4589, "lng": 75.0078, "state": "Karnataka", "district": "Dharwad", "country": "India"},
    "belgaum": {"lat": 15.8497, "lng": 74.4977, "state": "Karnataka", "district": "Belagavi", "country": "India"},
    "belagavi": {"lat": 15.8497, "lng": 74.4977, "state": "Karnataka", "district": "Belagavi", "country": "India"},
    "mangalore": {"lat": 12.9141, "lng": 74.8560, "state": "Karnataka", "district": "Dakshina Kannada", "country": "India"},
    "mysore": {"lat": 12.2958, "lng": 76.6394, "state": "Karnataka", "district": "Mysuru", "country": "India"},
}


class GeocodingService:
    @staticmethod
    def _get_hash(text):
        return hashlib.sha256(text.lower().strip().encode("utf-8")).hexdigest()

    @classmethod
    def reverse_geocode(cls, lat, lng):
        """
        Convert GPS coordinates into structured address fields with caching.
        Returns: {display_name, country, state, city, district, latitude, longitude}
        """
        try:
            lat = float(lat)
            lng = float(lng)
        except (ValueError, TypeError):
            return None, "Invalid coordinates provided"

        if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
            return None, "Coordinates out of bounds"

        cache_key = f"rev:{round(lat, 4)}:{round(lng, 4)}"
        query_hash = cls._get_hash(cache_key)

        try:
            cached = GeocodingCache.query.filter_by(query_hash=query_hash).first()
            if cached:
                return {
                    "display_name": cached.display_name,
                    "country": cached.country or "India",
                    "state": cached.state or "",
                    "city": cached.city or "",
                    "district": cached.district or "",
                    "latitude": cached.latitude,
                    "longitude": cached.longitude,
                    "source": "cache",
                }, None
        except Exception as e:
            logger.warning(f"Cache lookup failed: {e}")

        # Attempt remote geocoding via OpenStreetMap Nominatim or configured provider
        user_agent = os.environ.get("REDPULSE_GEOCODER_USER_AGENT", "RedPulse_BloodApp_Emergency/2.0")
        nominatim_url = "https://nominatim.openstreetmap.org/reverse"

        display_name = f"Location ({round(lat, 4)}, {round(lng, 4)})"
        city = ""
        district = ""
        state = ""
        country = "India"

        try:
            response = requests.get(
                nominatim_url,
                params={"lat": lat, "lon": lng, "format": "jsonv2", "zoom": 14},
                headers={"User-Agent": user_agent},
                timeout=4,
            )
            if response.status_code == 200:
                data = response.json()
                address = data.get("address", {})
                display_name = data.get("display_name", display_name)
                city = address.get("city") or address.get("town") or address.get("municipality") or address.get("suburb") or ""
                district = address.get("state_district") or address.get("county") or address.get("district") or city
                state = address.get("state", "")
                country = address.get("country", "India")
        except Exception as ex:
            logger.info(f"External geocoder not reachable, using spatial fallback: {ex}")
            # Find nearest preconfigured city
            best_city = "Bangalore"
            min_dist = float("inf")
            for c_name, c_data in PRECONFIGURED_COORDINATES.items():
                d = ((c_data["lat"] - lat) ** 2 + (c_data["lng"] - lng) ** 2) ** 0.5
                if d < min_dist:
                    min_dist = d
                    best_city = c_name

            c_info = PRECONFIGURED_COORDINATES[best_city]
            city = best_city.title()
            district = c_info["district"]
            state = c_info["state"]
            country = c_info["country"]
            display_name = f"{city}, {district}, {state}, {country}"

        result = {
            "display_name": display_name,
            "country": country or "India",
            "state": state or "Karnataka",
            "city": city or "Bangalore",
            "district": district or city or "Bangalore Urban",
            "latitude": lat,
            "longitude": lng,
            "source": "live",
        }

        # Cache the result
        try:
            new_cache = GeocodingCache(
                query_hash=query_hash,
                query_text=cache_key,
                latitude=lat,
                longitude=lng,
                display_name=display_name,
                country=country,
                state=state,
                city=city,
                district=district,
            )
            db.session.add(new_cache)
            db.session.commit()
        except Exception as ex:
            db.session.rollback()
            logger.warning(f"Could not write geocoding cache: {ex}")

        return result, None

    @classmethod
    def forward_geocode(cls, query):
        """Resolve a location using OpenStreetMap Nominatim."""

        if not query or not query.strip():
            return None, "Location query cannot be empty"

        clean_query = query.strip()

        user_agent = os.environ.get(
            "REDPULSE_GEOCODER_USER_AGENT",
            "RedPulse_BloodApp_Emergency/2.0"
        )

        try:
            response = requests.get(
                "https://nominatim.openstreetmap.org/search",
                params={
                    "q": clean_query + ", India",
                    "format": "jsonv2",
                    "addressdetails": 1,
                    "limit": 1
                },
                headers={"User-Agent": user_agent},
                timeout=10
            )

            response.raise_for_status()
            results = response.json()

            if not results:
                return None, f"Location not found: {clean_query}"

            item = results[0]
            address = item.get("address", {})

            city = (
                address.get("city")
                or address.get("town")
                or address.get("village")
                or address.get("municipality")
                or ""
            )

            result = {
                "display_name": item.get("display_name", clean_query),
                "country": address.get("country", ""),
                "state": address.get("state", ""),
                "city": city,
                "district": (
                    address.get("state_district")
                    or address.get("county")
                    or address.get("district")
                    or ""
                ),
                "latitude": float(item["lat"]),
                "longitude": float(item["lon"]),
                "source": "openstreetmap"
            }

            return result, None

        except requests.RequestException as ex:
            logger.error("Geocoding request failed: %s", ex)
            return None, "Unable to reach the location service. Please try again."
        except (ValueError, KeyError, TypeError) as ex:
            logger.error("Invalid geocoding response: %s", ex)
            return None, "Could not process the location result."
