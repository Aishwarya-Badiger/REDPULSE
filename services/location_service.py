import os
import time
import json
import math
import requests

from datetime import datetime, timedelta
from sqlalchemy import or_

from models import Hospital, HospitalSearchCache, db


class LocationService:
    """
    RedPulse location and hospital service.

    Location hierarchy:
        Country -> State -> District -> Sub-district
                 -> City/Town -> Village

    Administrative data: LGD public API.
    City/town and hospital search: OpenStreetMap (no hospital DB/cache dependency).
    """

    COUNTRY = "India"

    LGD_API_BASE = os.getenv(
        "REDPULSE_LGD_API_BASE",
        "https://lgd-json-api.vercel.app/api"
    ).rstrip("/")

    OSM_NOMINATIM_URL = (
        "https://nominatim.openstreetmap.org/search"
    )

    OVERPASS_ENDPOINTS = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    ]

    CACHE_DAYS = 7
    REQUEST_TIMEOUT = 15
    OVERPASS_TIMEOUT = 25

    USER_AGENT = os.getenv(
        "REDPULSE_GEOCODER_USER_AGENT",
        "RedPulseBloodDonationApp/1.0 (location search)"
    )

    SESSION = requests.Session()
    SESSION.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })

    # =========================================================
    # GENERAL HELPERS
    # =========================================================

    @staticmethod
    def _normalise(value):
        if value is None:
            return ""

        return " ".join(str(value).strip().split())

    @classmethod
    def _normalise_key(cls, value):
        return cls._normalise(value).casefold()

    @staticmethod
    def _first(data, *keys):
        if not isinstance(data, dict):
            return None

        for key in keys:
            value = data.get(key)

            if value not in (None, ""):
                return value

        return None

    @classmethod
    def _extract_rows(cls, response):
        """Extract records from common LGD API response formats."""

        if isinstance(response, list):
            return response

        if not isinstance(response, dict):
            return []

        row_keys = (
            "data",
            "states",
            "districts",
            "subdistricts",
            "cities",
            "villages",
            "localBodies",
            "local_bodies",
            "urbanLocalBodies",
            "urban_local_bodies",
            "towns",
            "municipalities",
            "ulbs",
            "results",
            "records",
            "items",
        )

        for key in row_keys:
            value = response.get(key)

            if isinstance(value, list):
                return value

            if isinstance(value, dict):
                rows = cls._extract_rows(value)

                if rows:
                    return rows

        return []

    @classmethod
    def _api_get(cls, endpoint, params=None):
        """
        Fetch LGD data with pagination.

        LGD API maximum page size is 100.
        If a later page fails, retain records already fetched.
        """

        url = f"{cls.LGD_API_BASE}/{endpoint.lstrip('/')}"
        base_params = dict(params or {})

        try:
            requested_limit = int(base_params.get("limit", 100))
        except (TypeError, ValueError):
            requested_limit = 100

        base_params["limit"] = max(
            1,
            min(requested_limit, 100)
        )

        all_rows = []

        for page in range(1, 101):
            request_params = dict(base_params)
            request_params["page"] = page

            try:
                response = cls.SESSION.get(
                    url,
                    params=request_params,
                    timeout=cls.REQUEST_TIMEOUT,
                )

                response.raise_for_status()
                payload = response.json()

            except (
                requests.RequestException,
                ValueError,
            ) as exc:
                print(
                    f"[LocationService] API error "
                    f"({endpoint}, page {page}): {exc}"
                )
                break

            if isinstance(payload, list):
                all_rows.extend(payload)
                break

            if not isinstance(payload, dict):
                break

            if payload.get("success") is False:
                print(
                    f"[LocationService] API failure "
                    f"({endpoint}): {payload}"
                )
                break

            rows = cls._extract_rows(payload)

            if not rows:
                break

            all_rows.extend(rows)

            pagination = payload.get("pagination")

            if not isinstance(pagination, dict):
                break

            total_pages = (
                pagination.get("pages")
                or pagination.get("totalPages")
                or pagination.get("total_pages")
            )

            if total_pages is None:
                if len(rows) < base_params["limit"]:
                    break
                continue

            try:
                if page >= int(total_pages):
                    break
            except (TypeError, ValueError):
                break

        return all_rows

    @classmethod
    def _unique_sorted(cls, items):
        result = {}

        for item in items:
            if isinstance(item, dict):
                name = cls._first(
                    item,
                    "name",
                    "nameEnglish",
                    "stateNameEnglish",
                    "districtNameEnglish",
                    "district",
                    "city",
                    "cityName",
                    "cityNameEnglish",
                    "localBodyNameEnglish",
                    "ulbName",
                    "villageName",
                    "villageNameEnglish",
                )

                code = cls._first(
                    item,
                    "code",
                    "lgdCode",
                    "stateCode",
                    "districtCode",
                    "cityCode",
                    "localBodyCode",
                    "villageCode",
                )

            else:
                name = item
                code = None

            if not name:
                continue

            name = cls._normalise(name)

            if not name:
                continue

            key = name.casefold()

            if key not in result:
                result[key] = {
                    "name": name,
                    "code": code,
                }

            elif result[key].get("code") is None and code is not None:
                result[key]["code"] = code

        return sorted(
            result.values(),
            key=lambda item: item["name"].casefold()
        )

    # =========================================================
    # COUNTRIES
    # =========================================================

    @classmethod
    def get_countries(cls):
        return ["India"]

    # =========================================================
    # STATES
    # =========================================================

    @classmethod
    def get_states(cls, country="India"):
        if cls._normalise_key(country) != "india":
            return []

        rows = cls._api_get(
            "states",
            {"limit": 100}
        )

        states = []

        for row in rows:
            if isinstance(row, str):
                states.append(row)
                continue

            name = cls._first(
                row,
                "name",
                "stateNameEnglish",
                "state_name",
                "state",
                "nameEnglish",
            )

            code = cls._first(
                row,
                "code",
                "stateCode",
                "lgdCode",
                "state_code",
            )

            if name:
                states.append({
                    "name": cls._normalise(name),
                    "code": code,
                })

        return cls._unique_sorted(states)

    # =========================================================
    # DISTRICTS
    # =========================================================

    @classmethod
    def get_districts(cls, state, country="India"):
        state = cls._normalise(state)

        if not state:
            return []

        states = cls.get_states(country)

        state_record = next(
            (
                item for item in states
                if cls._normalise_key(item["name"])
                == cls._normalise_key(state)
            ),
            None,
        )

        if not state_record:
            print(
                f"[LocationService] State not found: {state}"
            )
            return []

        state_code = state_record.get("code")

        params = {"limit": 100}

        if state_code is not None:
            params["stateCode"] = state_code

        rows = cls._api_get("districts", params)

        districts = []

        for row in rows:
            if isinstance(row, str):
                districts.append(row)
                continue

            name = cls._first(
                row,
                "name",
                "districtNameEnglish",
                "district_name",
                "district",
                "nameEnglish",
            )

            code = cls._first(
                row,
                "code",
                "districtCode",
                "lgdCode",
                "district_code",
            )

            parent = cls._first(
                row,
                "stateName",
                "stateNameEnglish",
                "state",
            )

            parent_code = cls._first(
                row,
                "stateCode",
                "state_code",
            )

            if parent and (
                cls._normalise_key(parent)
                != cls._normalise_key(state)
            ):
                continue

            if (
                parent_code is not None
                and state_code is not None
                and str(parent_code) != str(state_code)
            ):
                continue

            if name:
                districts.append({
                    "name": cls._normalise(name),
                    "code": code,
                })

        result = cls._unique_sorted(districts)

        print(
            f"[LocationService] Found {len(result)} districts "
            f"for {state}"
        )

        return result

    # =========================================================
    # SUB-DISTRICTS / TALUKS
    # =========================================================

    @classmethod
    def get_subdistricts(
        cls,
        state,
        district,
        country="India",
    ):
        state = cls._normalise(state)
        district = cls._normalise(district)

        if not state or not district:
            return []

        district_record = next(
            (
                item for item in cls.get_districts(state, country)
                if cls._normalise_key(item["name"])
                == cls._normalise_key(district)
            ),
            None,
        )

        if not district_record:
            return []

        district_code = district_record.get("code")

        if not district_code:
            return []

        rows = cls._api_get(
            "subdistricts",
            {
                "districtCode": district_code,
                "limit": 100,
            },
        )

        values = []

        for row in rows:
            if isinstance(row, str):
                values.append(row)
                continue

            name = cls._first(
                row,
                "name",
                "subdistrictNameEnglish",
                "subDistrictNameEnglish",
                "talukName",
                "tehsilName",
                "mandalName",
                "nameEnglish",
            )

            if name:
                values.append(name)

        return [
            item["name"]
            for item in cls._unique_sorted(values)
        ]

    # =========================================================
    # CITY RECORD HELPERS
    # =========================================================

    @classmethod
    def _get_city_record_name(cls, row):
        return cls._first(
            row,
            "name",
            "city",
            "cityName",
            "cityNameEnglish",
            "localBodyNameEnglish",
            "ulbName",
            "nameEnglish",
            "townName",
            "townNameEnglish",
        )

    @classmethod
    def _get_city_record_code(cls, row):
        return cls._first(
            row,
            "code",
            "cityCode",
            "localBodyCode",
            "lgdCode",
        )

    @classmethod
    def _city_matches_district(
        cls,
        row,
        district,
        district_code,
        state_code,
        exact_name_required=False,
    ):
        """
        Validate a city against the selected district and state.

        Some LGD city records have null districtCode and
        districtName. Such records are accepted only when their
        city name exactly matches the selected district and
        their state code matches the selected state.
        """

        if not isinstance(row, dict):
            return False

        name = cls._get_city_record_name(row)

        if not name:
            return False

        row_state_code = cls._first(
            row,
            "stateCode",
            "state_code",
        )

        row_state_name = cls._first(
            row,
            "stateName",
            "stateNameEnglish",
            "state_name",
        )

        if (
            row_state_code is not None
            and state_code is not None
            and str(row_state_code) != str(state_code)
        ):
            return False

        if row_state_name:
            if (
                cls._normalise_key(row_state_name)
                != cls._normalise_key(
                    cls._get_state_name_from_code(state_code)
                )
                and state_code is not None
            ):
                return False

        row_district_code = cls._first(
            row,
            "districtCode",
            "district_code",
        )

        row_district_name = cls._first(
            row,
            "districtName",
            "districtNameEnglish",
            "district_name",
            "district",
        )

        if row_district_code is not None:
            return (
                district_code is not None
                and str(row_district_code) == str(district_code)
            )

        if row_district_name:
            return (
                cls._normalise_key(row_district_name)
                == cls._normalise_key(district)
            )

        # Missing district metadata: accept only exact city name.
        if exact_name_required or (
            row_district_code is None
            and not row_district_name
        ):
            if (
                cls._normalise_key(name)
                != cls._normalise_key(district)
            ):
                return False

            # For records without district metadata, require
            # the selected state to be verifiable.
            if state_code is not None:
                return (
                    row_state_code is not None
                    and str(row_state_code) == str(state_code)
                )

            return True

        return False

    @classmethod
    def _get_state_name_from_code(cls, state_code):
        if state_code is None:
            return ""

        for state in cls.get_states():
            if str(state.get("code")) == str(state_code):
                return state.get("name", "")

        return ""


    @staticmethod
    def _point_in_ring(lon, lat, ring):
        """Return True if a coordinate is inside or on a polygon ring."""
        if not isinstance(ring, list) or len(ring) < 4:
            return False

        inside = False
        j = len(ring) - 1

        for i in range(len(ring)):
            try:
                xi, yi = float(ring[i][0]), float(ring[i][1])
                xj, yj = float(ring[j][0]), float(ring[j][1])
            except (TypeError, ValueError, IndexError):
                j = i
                continue

            # Treat points on the boundary as inside.
            cross = (
                (lon - xi) * (yj - yi)
                - (lat - yi) * (xj - xi)
            )

            if (
                abs(cross) < 1e-10
                and min(xi, xj) - 1e-10 <= lon <= max(xi, xj) + 1e-10
                and min(yi, yj) - 1e-10 <= lat <= max(yi, yj) + 1e-10
            ):
                return True

            if (yi > lat) != (yj > lat):
                intersection = (
                    (xj - xi) * (lat - yi) / (yj - yi) + xi
                )

                if lon < intersection:
                    inside = not inside

            j = i

        return inside

    @classmethod
    def _point_in_area_polygon(cls, lon, lat, geometry):
        """
        Check whether a coordinate is inside a GeoJSON Polygon
        or MultiPolygon, accounting for interior holes.
        """
        if not isinstance(geometry, dict):
            return False

        geometry_type = geometry.get("type")
        coordinates = geometry.get("coordinates")

        if not isinstance(coordinates, list):
            return False

        if geometry_type == "Polygon":
            polygons = [coordinates]
        elif geometry_type == "MultiPolygon":
            polygons = coordinates
        else:
            return False

        for polygon in polygons:
            if not isinstance(polygon, list) or not polygon:
                continue

            outer_ring = polygon[0]

            if not cls._point_in_ring(lon, lat, outer_ring):
                continue

            # A point inside a hole is outside the polygon.
            inside_hole = any(
                cls._point_in_ring(lon, lat, hole)
                for hole in polygon[1:]
            )

            if not inside_hole:
                return True

        return False


    # =========================================================
    # OPENSTREETMAP CITY / TOWN LOOKUP
    # =========================================================

    @classmethod
    def _geoapify_get_district_place_id(cls, state, district, country="India"):
        """Resolve the selected district to a Geoapify place ID."""
        try:
            from dotenv import load_dotenv

            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            load_dotenv(
                dotenv_path=os.path.join(project_root, ".env"),
                override=False,
            )
        except ImportError:
            pass

        api_key = os.getenv("GEOAPIFY_API_KEY")
        if not api_key:
            print("[LocationService] GEOAPIFY_API_KEY is not configured.")
            return None

        params = {
            "text": f"{district} district, {state}, {country}",
            "format": "json",
            "limit": 10,
            "apiKey": api_key,
        }

        try:
            response = cls.SESSION.get(
                "https://api.geoapify.com/v1/geocode/search",
                params=params,
                timeout=(10, cls.REQUEST_TIMEOUT),
            )
            response.raise_for_status()
            payload = response.json()
            results = payload.get("results", []) if isinstance(payload, dict) else []

            for item in results:
                if not isinstance(item, dict):
                    continue

                result_name = cls._normalise(item.get("name"))
                if cls._normalise_key(result_name) != cls._normalise_key(district):
                    continue

                result_state = cls._normalise(item.get("state"))
                if result_state and cls._normalise_key(result_state) != cls._normalise_key(state):
                    continue

                country_code = cls._normalise(item.get("country_code")).casefold()
                if country_code and country_code not in ("in", "ind"):
                    continue

                place_id = item.get("place_id")
                if place_id:
                    return place_id

            print(
                f"[LocationService] Geoapify could not resolve district "
                f"{district}, {state} to an exact place ID."
            )
            return None

        except (requests.RequestException, ValueError, TypeError) as exc:
            print(f"[LocationService] Geoapify district lookup failed: {exc}")
            return None

    @classmethod
    def _fetch_osm_cities(cls, state, district, country="India"):
        """Fetch city and town places belonging to the selected district."""
        place_id = cls._geoapify_get_district_place_id(
            state=state,
            district=district,
            country=country,
        )
        if not place_id:
            return None

        api_key = os.getenv("GEOAPIFY_API_KEY")
        if not api_key:
            print("[LocationService] GEOAPIFY_API_KEY is not configured.")
            return None

        places = []
        offset = 0
        page_limit = 500
        max_pages = 20

        try:
            for _ in range(max_pages):
                params = {
                    "categories": "populated_place",
                    "filter": f"place:{place_id}",
                    "limit": page_limit,
                    "offset": offset,
                    "apiKey": api_key,
                }

                response = cls.SESSION.get(
                    "https://api.geoapify.com/v2/places",
                    params=params,
                    timeout=(10, cls.REQUEST_TIMEOUT),
                )
                response.raise_for_status()
                payload = response.json()

                features = payload.get("features", []) if isinstance(payload, dict) else []
                if not isinstance(features, list):
                    raise ValueError("Invalid Geoapify Places response")
                if not features:
                    break

                for feature in features:
                    properties = feature.get("properties", {}) if isinstance(feature, dict) else {}
                    if not isinstance(properties, dict):
                        continue

                    categories = properties.get("categories", [])
                    if isinstance(categories, str):
                        categories = [categories]

                    categories = [str(value).casefold() for value in categories]

                    is_city_or_town = any(
                        category in ("populated_place.city", "populated_place.town")
                        or category.endswith(".populated_place.city")
                        or category.endswith(".populated_place.town")
                        for category in categories
                    )

                    if not is_city_or_town:
                        continue

                    name = cls._normalise(properties.get("name"))
                    city_place_id = properties.get("place_id")

                    geometry = feature.get("geometry", {})
                    coordinates = (
                        geometry.get("coordinates", [])
                        if isinstance(geometry, dict) else []
                    )

                    if name and city_place_id and len(coordinates) >= 2:
                        try:
                            longitude = float(coordinates[0])
                            latitude = float(coordinates[1])
                        except (TypeError, ValueError):
                            continue

                        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                            continue

                        places.append({
                            "name": name,
                            "code": city_place_id,
                            "lat": latitude,
                            "lng": longitude,
                        })

                if len(features) < page_limit:
                    break

                offset += len(features)
            else:
                print("[LocationService] Geoapify city lookup reached the pagination safety limit.")

            unique_places = {}
            for item in places:
                unique_places[item["name"].casefold()] = item

            result = sorted(
                unique_places.values(),
                key=lambda item: item["name"].casefold(),
            )

            print(
                f"[LocationService] Geoapify returned {len(result)} city/town records "
                f"for {district}, {state}."
            )

            return result

        except (requests.RequestException, ValueError, TypeError) as exc:
            print(f"[LocationService] Geoapify city lookup failed: {exc}")
            return None

    # =========================================================
    # CITIES / TOWNS
    # =========================================================

    @classmethod
    def get_cities(
        cls,
        state,
        district,
        country="India",
    ):
        """Get city and town names within the selected district."""

        state = cls._normalise(state)
        district = cls._normalise(district)
        country = cls._normalise(country) or "India"

        if not state or not district:
            return []

        # Do not call LGD get_states/get_districts again here.
        # The selected state and district are resolved dynamically
        # by Geoapify inside _fetch_osm_cities().
        print(
            f"[LocationService] Getting OSM towns for "
            f"{district}, {state}."
        )

        osm_cities = cls._fetch_osm_cities(
            state,
            district,
            country,
        )

        if osm_cities is None:
            print("[LocationService] OSM city lookup failed.")
            return []

        result = []

        for item in osm_cities:
            name = cls._normalise(item.get("name"))

            if not name:
                continue

            result.append({
                "name": name,
                "code": item.get("code"),
                "lat": item.get("lat"),
                "lng": item.get("lng"),
            })

        unique_cities = {}
        for item in result:
            unique_cities[item["name"].casefold()] = item

        result = sorted(
            unique_cities.values(),
            key=lambda item: item["name"].casefold(),
        )

        print(
            f"[LocationService] Found {len(result)} OSM "
            f"cities/towns for {district}, {state}."
        )

        return result

    # VILLAGES
    # =========================================================

    @classmethod
    def get_villages(
        cls,
        state,
        district,
        country="India",
    ):
        state = cls._normalise(state)
        district = cls._normalise(district)

        if not state or not district:
            return []

        district_record = next(
            (
                item for item in cls.get_districts(state, country)
                if cls._normalise_key(item["name"])
                == cls._normalise_key(district)
            ),
            None,
        )

        if not district_record:
            return []

        district_code = district_record.get("code")

        if not district_code:
            return []

        rows = cls._api_get(
            "villages",
            {
                "districtCode": district_code,
                "limit": 100,
            },
        )

        villages = []

        for row in rows:
            if isinstance(row, str):
                villages.append(row)
                continue

            name = cls._first(
                row,
                "name",
                "villageName",
                "villageNameEnglish",
                "nameEnglish",
            )

            if name:
                villages.append(name)

        return [
            item["name"]
            for item in cls._unique_sorted(villages)
        ]

    # =========================================================
    # CITY COORDINATES
    # =========================================================

    @classmethod
    def get_city_coordinates(
        cls,
        city,
        state=None,
        district=None,
        country="India",
    ):
        city = cls._normalise(city)
        state = cls._normalise(state)
        district = cls._normalise(district)

        if not city:
            return None

        query = ", ".join(
            part for part in (city, district, state, country)
            if part
        )

        try:
            response = cls.SESSION.get(
                cls.OSM_NOMINATIM_URL,
                params={
                    "q": query,
                    "format": "jsonv2",
                    "limit": 1,
                    "addressdetails": 1,
                },
                timeout=cls.REQUEST_TIMEOUT,
            )

            response.raise_for_status()
            results = response.json()

            if not results:
                return None

            return {
                "lat": float(results[0]["lat"]),
                "lng": float(results[0]["lon"]),
            }

        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            print(
                f"[LocationService] Coordinate lookup failed: {exc}"
            )
            return None

    # =========================================================
    # LOCATION ALIASES
    # =========================================================

    @staticmethod
    def _location_aliases(value):
        value = (value or "").strip()

        aliases = {
            "bangalore": ["Bengaluru"],
            "bengaluru": ["Bangalore"],
            "belgaum": ["Belagavi"],
            "belagavi": ["Belgaum"],
            "hubli": ["Hubballi"],
            "hubballi": ["Hubli"],
            "mysore": ["Mysuru"],
            "mysuru": ["Mysore"],
            "mangalore": ["Mangaluru"],
            "mangaluru": ["Mangalore"],
            "tumkur": ["Tumakuru"],
            "tumakuru": ["Tumkur"],
        }

        return [value] + aliases.get(value.casefold(), [])

    # =========================================================
    # HOSPITAL CACHE
    # =========================================================

    @classmethod
    def _hospital_cache_key(
        cls,
        country,
        state,
        city,
        district,
    ):
        parts = [country, state, district, city]

        return "|".join(
            cls._normalise(item).casefold()
            for item in parts
        )

    @classmethod
    def _get_cached_hospitals(cls, cache_key):
        try:
            cache = HospitalSearchCache.query.filter_by(
                location_key=cache_key
            ).first()

            if not cache or not cache.fetched_at:
                return None

            age = datetime.utcnow() - cache.fetched_at

            if age > timedelta(days=cls.CACHE_DAYS):
                return None

            data = json.loads(cache.hospitals_json or "[]")

            return data if isinstance(data, list) else None

        except Exception as exc:
            print(
                f"[LocationService] Cache read error: {exc}"
            )
            return None

    @classmethod
    def _save_hospital_cache(
        cls,
        cache_key,
        country,
        state,
        city,
        district,
        hospitals,
    ):
        try:
            cache = HospitalSearchCache.query.filter_by(
                location_key=cache_key
            ).first()

            if not cache:
                cache = HospitalSearchCache(
                    location_key=cache_key,
                    country=country,
                    state=state,
                    city=city,
                    district=district,
                )

                db.session.add(cache)

            cache.hospitals_json = json.dumps(hospitals)
            cache.fetched_at = datetime.utcnow()

            db.session.commit()

        except Exception as exc:
            db.session.rollback()

            print(
                f"[LocationService] Cache save error: {exc}"
            )


    # =========================================================
    # NOMINATIM AREA LOOKUP
    # =========================================================

    @classmethod
    def _get_area_bounds(cls, country, state, city, district):
        """
        Resolve the actual OSM administrative/place polygon.

        No radius fallback.
        No bounding-box-only fallback.
        Returns None if a valid polygon cannot be found.
        """

        country = cls._normalise(country) or "India"
        state = cls._normalise(state)
        city = cls._normalise(city)
        district = cls._normalise(district)

        area_name = city or district

        if not area_name or not state:
            return None

        if city:
            queries = [
                f"{city}, {district}, {state}, {country}",
                f"{city}, {state}, {country}",
            ]
        else:
            queries = [
                f"{district} district, {state}, {country}",
                f"{district}, {state}, {country}",
            ]

        for query in queries:
            try:
                response = cls.SESSION.get(
                    cls.OSM_NOMINATIM_URL,
                    params={
                        "q": query,
                        "format": "jsonv2",
                        "addressdetails": 1,
                        "polygon_geojson": 1,
                        "limit": 10,
                        "countrycodes": "in",
                    },
                    timeout=(10, cls.REQUEST_TIMEOUT + 10),
                )

                response.raise_for_status()
                results = response.json()

                if not isinstance(results, list):
                    continue

                candidates = []

                for item in results:
                    if not isinstance(item, dict):
                        continue

                    address = item.get("address") or {}
                    display = str(item.get("display_name") or "")

                    combined = (
                        display + " " +
                        " ".join(
                            str(value)
                            for value in address.values()
                            if value
                        )
                    ).casefold()

                    if area_name.casefold() not in combined:
                        continue

                    result_state = str(
                        address.get("state") or ""
                    )

                    if (
                        result_state
                        and state.casefold() not in result_state.casefold()
                        and state.casefold() not in display.casefold()
                    ):
                        continue

                    geometry = item.get("geojson") or {}

                    if geometry.get("type") not in (
                        "Polygon",
                        "MultiPolygon",
                    ):
                        continue

                    if not isinstance(
                        geometry.get("coordinates"), list
                    ):
                        continue

                    # District lookups must resolve an administrative
                    # boundary, not merely the district headquarters.
                    if not city:
                        is_administrative = (
                            item.get("type") == "administrative"
                            or item.get("class") == "boundary"
                        )

                        if not is_administrative:
                            continue

                    bbox = item.get("boundingbox")

                    if not bbox or len(bbox) != 4:
                        continue

                    try:
                        south, north, west, east = map(float, bbox)
                    except (TypeError, ValueError):
                        continue

                    if north <= south or east <= west:
                        continue

                    candidates.append({
                        "geometry": geometry,
                        "south": south,
                        "north": north,
                        "west": west,
                        "east": east,
                        "display_name": (
                            item.get("display_name") or query
                        ),
                        "osm_type": item.get("osm_type"),
                        "osm_id": item.get("osm_id"),
                    })

                if candidates:
                    area = candidates[0]

                    print(
                        f"[LocationService] Polygon resolved: "
                        f"{area_name}, {state}; "
                        f"OSM {area['osm_type']}/{area['osm_id']}"
                    )

                    return {
                        "mode": "polygon",
                        "geometry": area["geometry"],
                        "south": area["south"],
                        "north": area["north"],
                        "west": area["west"],
                        "east": area["east"],
                        "display_name": area["display_name"],
                        "osm_type": area["osm_type"],
                        "osm_id": area["osm_id"],
                    }

            except (
                requests.RequestException,
                ValueError,
                KeyError,
                TypeError,
            ) as exc:

                print(
                    f"[LocationService] Nominatim lookup failed "
                    f"for '{query}': {exc}"
                )

            time.sleep(1)

        print(
            f"[LocationService] No valid polygon found for "
            f"{area_name}, {state}, {country}."
        )

        return None


    # =========================================================
    # OPENSTREETMAP HOSPITAL SEARCH
    # =========================================================

    @classmethod
    def _fetch_osm_hospitals(
        cls, country, state, city, district, city_code=None
    ):
        """
        Fetch hospitals through Geoapify and retain strict polygon filtering.

        No database lookup.
        No cache lookup.
        No radius fallback.
        """
                # A city with a valid Geoapify place ID can be searched
        # directly without requiring a separate city polygon.
        city_place_id = cls._normalise(city_code)

        area = None

        if not city_place_id:
            area = cls._get_area_bounds(
                country, state, city, district
            )

            if (
                not area
                or not area.get("geometry")
                or area.get("mode") == "radius"
            ):
                print(
                    f"[LocationService] No valid polygon for hospital "
                    f"search: city={city}, district={district}, state={state}."
                )
                return None

        try:
            from dotenv import load_dotenv

            project_root = os.path.dirname(
                os.path.dirname(os.path.abspath(__file__))
            )
            load_dotenv(
                dotenv_path=os.path.join(project_root, ".env"),
                override=False,
            )
        except ImportError:
            pass

        api_key = os.getenv("GEOAPIFY_API_KEY")
        if not api_key:
            print("[LocationService] GEOAPIFY_API_KEY is not configured.")
            return None

        # Use the selected city's exact place ID when supplied.
        # Otherwise resolve the selected district dynamically.
        place_id = city_place_id

        if not place_id:
            place_id = cls._geoapify_get_district_place_id(
                state=state,
                district=district,
                country=country,
            )

        if not place_id:
            print("[LocationService] Could not resolve hospital search area.")
            return None

        hospitals = []
        seen = set()
        offset = 0
        page_limit = 500
        max_pages = 20

        try:
            for _ in range(max_pages):
                params = {
                    "categories": "healthcare.hospital",
                    "filter": f"place:{place_id}",
                    "limit": page_limit,
                    "offset": offset,
                    "apiKey": api_key,
                }

                response = cls.SESSION.get(
                    "https://api.geoapify.com/v2/places",
                    params=params,
                    timeout=(10, 30),
                )
                response.raise_for_status()
                payload = response.json()

                features = (
                    payload.get("features", [])
                    if isinstance(payload, dict)
                    else []
                )

                if not isinstance(features, list):
                    raise ValueError("Invalid Geoapify Places response")

                if not features:
                    break

                for feature in features:
                    if not isinstance(feature, dict):
                        continue

                    properties = feature.get("properties") or {}
                    if not isinstance(properties, dict):
                        continue

                    datasource = properties.get("datasource") or {}
                    raw = (
                        datasource.get("raw", {})
                        if isinstance(datasource, dict)
                        else {}
                    )
                    if not isinstance(raw, dict):
                        raw = {}

                    categories = properties.get("categories") or []
                    if isinstance(categories, str):
                        categories = [categories]

                    categories = [
                        str(category).casefold()
                        for category in categories
                    ]

                    # Exclude veterinary and animal hospitals.
                    if any(
                        "veterinary" in category
                        for category in categories
                    ):
                        continue

                    name = cls._normalise(
                        properties.get("name")
                        or raw.get("name")
                    )

                    if not name:
                        continue

                    # Exclude veterinary and animal-care facilities.
                    name_lower = name.casefold()

                    if any(
                        term in name_lower
                        for term in (
                            "veterinary",
                            "veterinarian",
                            "animal hospital",
                            "vet clinic",
                        )
                    ):
                        continue

                    lat = properties.get("lat")
                    lon = properties.get("lon")

                    if lat is None or lon is None:
                        coordinates = (
                            feature.get("geometry", {}).get("coordinates", [])
                        )
                        if isinstance(coordinates, list) and len(coordinates) >= 2:
                            lon, lat = coordinates[0], coordinates[1]

                    try:
                        lat = float(lat)
                        lon = float(lon)
                    except (TypeError, ValueError):
                        continue

                    # Critical: never accept a hospital outside the
                    # actual selected city/district polygon.
                                        # City place-ID searches are already constrained
                    # by Geoapify's selected-place filter.
                    # District searches retain strict polygon validation.
                    if area and not cls._point_in_area_polygon(
                        lon, lat, area["geometry"]
                    ):
                        continue

                    osm_type = raw.get("osm_type")
                    osm_id = raw.get("osm_id")

                    if osm_type and osm_id is not None:
                        osm_type = str(osm_type).casefold()
                        type_map = {
                            "n": "node",
                            "w": "way",
                            "r": "relation",
                        }
                        osm_type = type_map.get(osm_type, osm_type)
                        source_id = f"{osm_type}/{osm_id}"
                    else:
                        source_id = properties.get("place_id") or ""

                    if source_id:
                        key = source_id
                    else:
                        key = (
                            name.casefold(),
                            round(lat, 5),
                            round(lon, 5),
                        )

                    if key in seen:
                        continue

                    seen.add(key)

                    address = cls._normalise(
                        properties.get("formatted")
                        or properties.get("address_line2")
                        or properties.get("address_line1")
                    )

                    if not address:
                        address_parts = [
                            raw.get("addr:housenumber"),
                            raw.get("addr:street"),
                            raw.get("addr:suburb"),
                            raw.get("addr:city"),
                            raw.get("addr:district"),
                            raw.get("addr:state"),
                            raw.get("addr:postcode"),
                        ]
                        address = ", ".join(
                            str(part)
                            for part in address_parts
                            if part
                        )

                    place_id_value = properties.get("place_id") or source_id
                    stable_id = (
                        f"osm-{source_id.replace('/', '-')}"
                        if "/" in source_id
                        else f"geoapify-{place_id_value}"
                    )

                    contact = (
                        raw.get("phone")
                        or raw.get("contact:phone")
                        or raw.get("telephone")
                        or properties.get("datasource", {}).get("raw", {}).get("phone")
                    )

                    hospitals.append({
                        "id": stable_id,
                        "name": name,
                        "location": address or area.get("display_name", ""),
                        "lat": lat,
                        "lng": lon,
                        "contact": contact,
                        "source": "geoapify",
                        "source_id": source_id,
                        "attribution": (
                            "? OpenStreetMap contributors | ? Geoapify"
                        ),
                    })

                if len(features) < page_limit:
                    break

                offset += len(features)

            else:
                print(
                    "[LocationService] Geoapify hospital lookup "
                    "reached the pagination safety limit."
                )

        except (
            requests.RequestException,
            ValueError,
            TypeError,
        ) as exc:
            print(f"[LocationService] Geoapify hospital lookup failed: {exc}")
            return None

        print(
            f"[LocationService] Found {len(hospitals)} hospitals "
            f"inside the selected polygon."
        )

        return sorted(
            hospitals,
            key=lambda item: item["name"].casefold()
        )

    # =========================================================
    # DATABASE HOSPITALS
    # =========================================================

    @classmethod
    def _get_database_hospitals(
        cls,
        country,
        state,
        city,
        district,
    ):
        """Return registered hospitals matching the location."""

        try:
            query = Hospital.query

            if hasattr(Hospital, "status"):
                query = query.filter(
                    Hospital.status == "active"
                )

            if country and hasattr(Hospital, "country"):
                query = query.filter(
                    Hospital.country.ilike(country)
                )

            if state and hasattr(Hospital, "state"):
                query = query.filter(
                    Hospital.state.ilike(state)
                )

            if district and hasattr(Hospital, "district"):
                query = query.filter(
                    Hospital.district.ilike(district)
                )

            if city and hasattr(Hospital, "city"):
                aliases = cls._location_aliases(city)

                city_conditions = [
                    Hospital.city.ilike(alias)
                    for alias in aliases
                ]

                query = query.filter(
                    or_(*city_conditions)
                )

            records = query.all()
            hospitals = []

            for hospital in records:
                hospitals.append({
                    "id": str(
                        getattr(hospital, "id", "")
                    ),
                    "name": getattr(
                        hospital,
                        "name",
                        "Unnamed Hospital",
                    ),
                    "location": getattr(
                        hospital,
                        "location",
                        "",
                    ) or "",
                    "lat": getattr(
                        hospital,
                        "latitude",
                        None,
                    ),
                    "lng": getattr(
                        hospital,
                        "longitude",
                        None,
                    ),
                    "contact": getattr(
                        hospital,
                        "contact",
                        None,
                    ),
                    "source": "database",
                })

            return hospitals

        except Exception as exc:
            db.session.rollback()

            print(
                f"[LocationService] Database hospital error: {exc}"
            )

            return []

    # =========================================================
    # =========================================================
    # OPENSTREETMAP BLOOD BANK SEARCH
    # =========================================================

    @classmethod
    def get_blood_banks_for_location(
        cls,
        country="India",
        state=None,
        city=None,
        district=None,
        city_code=None,
    ):
        """
        Find real OpenStreetMap blood banks.

        Prefer the selected city polygon. If unavailable, use the
        verified district polygon. Never use an unrestricted radius.
        """

        country = cls._normalise(country) or "India"
        state = cls._normalise(state)
        city = cls._normalise(city)
        district = cls._normalise(district)

        if not state or not (city or district):
            return []

        area = cls._get_area_bounds(
            country, state, city, district
        )
        search_location = city or district

        if (
            not area
            or not isinstance(area.get("geometry"), dict)
            or area.get("mode") == "radius"
        ):
            if not district:
                print(
                    "[LocationService] No valid city or district "
                    "polygon for blood-bank search."
                )
                return []

            print(
                f"[LocationService] City polygon unavailable for "
                f"{city}; falling back to district polygon: {district}."
            )

            area = cls._get_area_bounds(
                country, state, None, district
            )
            search_location = district

        if (
            not area
            or not isinstance(area.get("geometry"), dict)
            or area.get("mode") == "radius"
        ):
            print(
                "[LocationService] No valid district polygon "
                f"for blood-bank search: {district}, {state}."
            )
            return []

        search_parts = ["blood bank"]

        for part in (search_location, state, country):
            if part and part.casefold() not in {
                value.casefold() for value in search_parts
            }:
                search_parts.append(part)

        query = ", ".join(search_parts)

        try:
            response = cls.SESSION.get(
                cls.OSM_NOMINATIM_URL,
                params={
                    "q": query,
                    "format": "jsonv2",
                    "addressdetails": 1,
                    "namedetails": 1,
                    "extratags": 1,
                    "limit": 50,
                    "countrycodes": (
                        "in" if country.casefold() == "india" else None
                    ),
                },
                timeout=(10, 30),
            )
            response.raise_for_status()
            payload = response.json()

            if not isinstance(payload, list):
                raise ValueError("Invalid Nominatim response")

        except (
            requests.RequestException,
            ValueError,
            TypeError,
        ) as exc:
            print(
                f"[LocationService] Nominatim blood-bank lookup failed: {exc}"
            )
            return []

        results = {}

        for item in payload:
            if not isinstance(item, dict):
                continue

            category = item.get("category") or item.get("class") or ""
            facility_type = item.get("type") or ""

            if (
                str(category).casefold() != "amenity"
                or str(facility_type).casefold() != "blood_bank"
            ):
                continue

            try:
                lat = float(item.get("lat"))
                lon = float(item.get("lon"))
            except (TypeError, ValueError):
                continue

            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue

            if not cls._point_in_area_polygon(
                lon, lat, area["geometry"]
            ):
                continue

            namedetails = item.get("namedetails") or {}
            extratags = item.get("extratags") or {}

            display_name = cls._normalise(item.get("display_name"))
            name = cls._normalise(
                item.get("name")
                or namedetails.get("name")
                or (display_name.split(",")[0] if display_name else "")
            )

            if not name:
                continue

            osm_type = str(item.get("osm_type") or "").casefold()
            osm_id = item.get("osm_id")

            source_id = (
                f"{osm_type}/{osm_id}"
                if osm_type and osm_id is not None
                else ""
            )

            stable_id = (
                "osm-" + source_id.replace("/", "-")
                if source_id
                else f"osm-{round(lat, 5)}-{round(lon, 5)}"
            )

            results[stable_id] = {
                "id": stable_id,
                "name": name,
                "location": display_name or area.get("display_name", ""),
                "lat": lat,
                "lng": lon,
                "contact": (
                    extratags.get("phone")
                    or extratags.get("contact:phone")
                    or extratags.get("telephone")
                    or ""
                ),
                "source": "openstreetmap",
                "source_id": source_id,
                "attribution": "? OpenStreetMap contributors",
            }

        result = sorted(
            results.values(),
            key=lambda item: item["name"].casefold(),
        )

        print(
            f"[LocationService] Returning {len(result)} "
            "Nominatim blood banks."
        )
        return result
    # =========================================================
    # GET HOSPITALS FOR SELECTED LOCATION
    # =========================================================

    @classmethod
    def get_hospitals_for_location(
        cls,
        country="India",
        state=None,
        city=None,
        district=None,
        city_code=None,
    ):
        """
        Fetch hospitals directly from OpenStreetMap.

        Does not read from the Hospital database.
        Does not read from or write to HospitalSearchCache.
        """

        country = cls._normalise(country) or "India"
        state = cls._normalise(state)
        city = cls._normalise(city)
        district = cls._normalise(district)

        if not state:
            return []

        if not city and not district:
            return []

        print(
            f"[LocationService] Searching OSM hospitals: "
            f"city={city}, district={district}, state={state}"
        )

        hospitals = cls._fetch_osm_hospitals(
            country,
            state,
            city,
            district,
            city_code=city_code,
        )

        if hospitals is None:
            print("[LocationService] OSM hospital search failed.")
            return []

        # Remove duplicate OSM entries and enforce stable IDs.
        unique = {}
        for hospital in hospitals:
            name = cls._normalise(hospital.get("name"))
            lat = hospital.get("lat")
            lng = hospital.get("lng")

            if not name or lat is None or lng is None:
                continue
            # Exclude veterinary and animal-care facilities
            # even when Geoapify omits their category.
            name_lower = name.casefold()

            if any(
                term in name_lower
                for term in (
                        "veterinary",
                        "veterinarian",
                        "animal hospital",
                        "vet clinic",
                    )
                ):
                    continue

            source_id = hospital.get("source_id") or ""
            key = (
                source_id
                if source_id
                else (
                    name.casefold(),
                    round(float(lat), 5),
                    round(float(lng), 5),
                )
            )

            if key in unique:
                continue

            hospital["name"] = name
            hospital["source"] = hospital.get("source") or "geoapify"
            hospital["id"] = hospital.get("id") or (
                "osm-" + source_id.replace("/", "-")
                if source_id
                else f"osm-{round(float(lat), 5)}-{round(float(lng), 5)}"
            )
            hospital["attribution"] = (
                "© OpenStreetMap contributors"
            )

            unique[key] = hospital

        result = sorted(
            unique.values(),
            key=lambda item: item["name"].casefold(),
        )

        print(
            f"[LocationService] Returning {len(result)} "
            f"OSM hospitals."
        )

        return result

