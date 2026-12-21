from datetime import datetime, timedelta
from collections import Counter, defaultdict

from models import BloodRequest, BloodInventory
from services.location_service import LocationService
from ml.predict_demand import predict_demand
from ml.predict_shortage import predict_shortage


BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]


def _number(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _date_value(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    return None


_REVERSE_GEOCODE_CACHE = {}


def _reverse_geocode(latitude, longitude):
    """Resolve GPS coordinates to a readable address using OSM Nominatim."""
    try:
        lat = float(latitude)
        lon = float(longitude)

        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None

        cache_key = (round(lat, 5), round(lon, 5))

        if cache_key in _REVERSE_GEOCODE_CACHE:
            return _REVERSE_GEOCODE_CACHE[cache_key]

        response = LocationService.SESSION.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={
                "lat": lat,
                "lon": lon,
                "format": "jsonv2",
                "zoom": 18,
                "addressdetails": 1,
            },
            timeout=(5, 12),
        )
        response.raise_for_status()

        payload = response.json()
        address = payload.get("address", {})
        display_name = payload.get("display_name")

        # Prefer a concise locality-based address.
        parts = []
        for key in (
            "road",
            "suburb",
            "neighbourhood",
            "village",
            "town",
            "city",
            "county",
            "state",
        ):
            value = address.get(key)
            if value and value not in parts:
                parts.append(value)

        result = ", ".join(parts) if parts else display_name

        _REVERSE_GEOCODE_CACHE[cache_key] = result
        return result

    except Exception as exc:
        print(f"[ML Insights] Reverse geocoding unavailable: {exc}")
        return None


def _request_location(request):
    city = getattr(request, "city", None)
    district = getattr(request, "district", None)
    state = getattr(request, "state", None)
    location = getattr(request, "location", None)

    latitude = getattr(request, "latitude", None)
    longitude = getattr(request, "longitude", None)

    # Resolve GPS coordinates rather than displaying raw coordinates.
    if latitude is not None and longitude is not None:
        address = _reverse_geocode(latitude, longitude)

        if address:
            return address

    # Fall back to administrative location fields.
    parts = [city, district, state]

    # Avoid exposing a raw GPS coordinate string as a fallback.
    if location:
        location_text = str(location).strip()
        if not (
            latitude is not None
            and longitude is not None
            and ("current location" in location_text.lower()
                 or "(" in location_text and ")" in location_text)
        ):
            parts.append(location_text)

    return ", ".join(
        str(part).strip()
        for part in parts
        if part and str(part).strip()
    ) or "Address unavailable"



def _request_location_key(request):
    """Build a stable location key for duplicate detection."""
    latitude = getattr(request, "latitude", None)
    longitude = getattr(request, "longitude", None)

    if latitude is not None and longitude is not None:
        try:
            return f"gps:{float(latitude):.4f},{float(longitude):.4f}"
        except (TypeError, ValueError):
            pass

    parts = [
        getattr(request, "city", None),
        getattr(request, "district", None),
        getattr(request, "state", None),
        getattr(request, "location", None),
    ]

    return "address:" + ",".join(
        str(part).strip().lower()
        for part in parts
        if part and str(part).strip()
    )


def _model_location(requests):

    text = " ".join(_request_location(r) for r in requests).lower()

    if "hubli" in text or "hubballi" in text:
        return "Hubli"
    if "bangalore" in text or "bengaluru" in text:
        return "Bangalore"
    return None


def get_ml_insights():
    now = datetime.utcnow()
    start_30d = now - timedelta(days=30)
    start_24h = now - timedelta(hours=24)

    all_requests = BloodRequest.query.all()

    recent_requests = []
    last_24h_requests = []

    for request in all_requests:
        created = _date_value(getattr(request, "created_at", None))
        if created is None:
            continue

        if created >= start_30d:
            recent_requests.append(request)

        if created >= start_24h:
            last_24h_requests.append(request)

    # ---------------------------------------------------------
    # 1. Suspicious request signals: human review only
    # ---------------------------------------------------------
    user_counts = Counter(
        str(getattr(r, "user_id", "unknown"))
        for r in last_24h_requests
    )

    duplicate_counts = Counter(
        (
            str(getattr(r, "user_id", "unknown")),
            str(getattr(r, "blood_group", "")).upper(),
            _request_location_key(r),
        )
        for r in last_24h_requests
    )

    suspicious = []

    for request in last_24h_requests:
        user_id = str(getattr(request, "user_id", "unknown"))
        blood_group = str(getattr(request, "blood_group", "")).upper()
        location = _request_location(request)

        reasons = []
        score = 0
        units = _number(getattr(request, "units", 0))

        account_count = user_counts[user_id]

        if account_count >= 4:
            reasons.append(
                f"This account submitted {account_count} requests "
                "within the last 24 hours."
            )
            score += 40

        duplicate_key = (
            user_id,
            blood_group,
            _request_location_key(request),
        )
        same_location_count = duplicate_counts[duplicate_key]

        if same_location_count >= 2:
            reasons.append(
                f"{same_location_count} requests for {blood_group} "
                f"were submitted by this account from the same location "
                f"({location}) within 24 hours."
            )
            score += 35

        if units >= 5:
            reasons.append(
                f"This request is for {int(units)} units, meeting the "
                "configured 5-unit threshold for manual verification."
            )
            score += 25

        if reasons:
            created = _date_value(getattr(request, "created_at", None))
            suspicious.append({
                "request_id": getattr(request, "id", None),
                "blood_group": blood_group,
                "units": int(units),
                "priority": str(getattr(request, "priority", "unknown")),
                "created_at": created.isoformat() if created else None,
                "location": location or "Not provided",
                "score": min(score, 100),
                "reasons": reasons,
                "score_type": "Rule-based review score, not fraud probability",
                "action": "Manual verification required; no automatic action taken",
            })

    suspicious.sort(key=lambda item: item["score"], reverse=True)

    # ---------------------------------------------------------
    # 2. Demand forecasting
    # ---------------------------------------------------------
    supported_location = _model_location(recent_requests)
    forecasts = []

    for group in BLOOD_GROUPS:
        group_requests = [
            r for r in recent_requests
            if str(getattr(r, "blood_group", "")).upper() == group
        ]

        total_units = sum(
            _number(getattr(r, "units", 0))
            for r in group_requests
        )

        daily_units = total_units / 30.0
        previous_day_units = sum(
            _number(getattr(r, "units", 0))
            for r in group_requests
            if _date_value(getattr(r, "created_at", None))
            and _date_value(getattr(r, "created_at", None)).date()
            == (now - timedelta(days=1)).date()
        )

        if not group_requests:
            forecasts.append({
                "blood_group": group,
                "predicted_units": None,
                "method": "insufficient_data",
                "status": "No requests recorded in the last 30 days",
                "records": 0,
                "forecast_period": "per day",
            })
            continue

        historical_average = round(daily_units, 1)
        model_prediction = None
        model_status = "Not calculated: insufficient history or unsupported location."

        # Experimental model comparison only; historical average remains primary.
        if len(group_requests) >= 10 and supported_location:
            try:
                model_value = predict_demand(
                    day_of_week=now.weekday(),
                    month=now.month,
                    blood_group=group,
                    location=supported_location,
                    normal_requests=sum(
                        1 for r in group_requests
                        if str(getattr(r, "priority", "")).lower() == "normal"
                    ) / 30.0,
                    high_requests=sum(
                        1 for r in group_requests
                        if str(getattr(r, "priority", "")).lower() == "high"
                    ) / 30.0,
                    emergency_requests=sum(
                        1 for r in group_requests
                        if str(getattr(r, "priority", "")).lower() == "emergency"
                    ) / 30.0,
                    total_requests=len(group_requests) / 30.0,
                    units_requested=daily_units,
                    previous_day_demand=previous_day_units,
                )
                model_prediction = max(0, round(float(model_value), 1))
                model_status = "Experimental model comparison; not validated for operational decisions."
            except Exception:
                model_status = "Experimental model comparison unavailable."

        forecasts.append({
            "blood_group": group,
            "predicted_units": historical_average,
            "model_predicted_units": model_prediction,
            "method": "30_day_historical_average",
            "status": (
                f"Historical average: {len(group_requests)} requests "
                "recorded over the last 30 days."
            ),
            "model_status": model_status,
            "records": len(group_requests),
            "forecast_period": "units per day",
        })

    # ---------------------------------------------------------
    # 3. Stock shortage prediction: actual inventory only
    # ---------------------------------------------------------
    inventory_rows = BloodInventory.query.all()
    stock_by_group = defaultdict(float)

    for row in inventory_rows:
        group = str(getattr(row, "blood_group", "")).upper()
        available = (
            _number(getattr(row, "units", 0))
            - _number(getattr(row, "reserved_units", 0))
            - _number(getattr(row, "issued_units", 0))
            - _number(getattr(row, "expired_units", 0))
        )
        stock_by_group[group] += max(0, available)

    shortage_results = []

    if not inventory_rows:
        inventory_status = "no_inventory_data"
        inventory_message = (
            "No inventory records are available. Shortage predictions "
            "cannot be calculated."
        )
    else:
        inventory_status = "available"
        inventory_message = "Shortage analysis uses recorded inventory."

        forecast_lookup = {
            item["blood_group"]: item["predicted_units"]
            for item in forecasts
        }

        for group in BLOOD_GROUPS:
            current_stock = round(stock_by_group[group], 2)
            predicted_demand = forecast_lookup.get(group)

            result = {
                "blood_group": group,
                "available_units": current_stock,
                "predicted_demand": predicted_demand,
                "risk": None,
                "risk_probability": None,
                "status": "Model unavailable for this location",
            }

            if supported_location and predicted_demand is not None:
                try:
                    group_requests = [
                        r for r in recent_requests
                        if str(getattr(r, "blood_group", "")).upper() == group
                    ]

                    total = len(group_requests)
                    normal = sum(
                        1 for r in group_requests
                        if str(getattr(r, "priority", "")).lower() == "normal"
                    )
                    high = sum(
                        1 for r in group_requests
                        if str(getattr(r, "priority", "")).lower() == "high"
                    )
                    emergency = sum(
                        1 for r in group_requests
                        if str(getattr(r, "priority", "")).lower() == "emergency"
                    )

                    prediction = predict_shortage(
                        blood_group=group,
                        location=supported_location,
                        current_inventory=current_stock,
                        predicted_demand=predicted_demand,
                        previous_day_demand=predicted_demand,
                        normal_requests=normal / 30.0,
                        high_requests=high / 30.0,
                        emergency_requests=emergency / 30.0,
                        total_requests=total / 30.0,
                    )

                    result["risk"] = int(prediction["shortage_risk"])
                    result["risk_probability"] = prediction.get("risk_probability")
                    result["status"] = "Experimental model prediction"
                except Exception:
                    result["status"] = "Prediction unavailable"

            shortage_results.append(result)

    return {
        "generated_at": now.isoformat(),
        "summary": {
            "requests_last_30_days": len(recent_requests),
            "requests_last_24_hours": len(last_24h_requests),
            "suspicious_requests_for_review": len(suspicious),
        },
        "suspicious_requests": suspicious[:50],
        "demand_forecasts": forecasts,
        "inventory_status": inventory_status,
        "inventory_message": inventory_message,
        "shortage_predictions": shortage_results,
        "model_location": supported_location,
        "disclaimer": (
            "Experimental decision-support results. Suspicious signals "
            "require human review. No requests or inventory records are "
            "automatically changed."
        ),
    }
