"""
REDPULSE — Blood Bank Routes & Operations
Endpoints for blood banks:
- Real-time inventory matrix by blood group and component (Whole Blood, Packed RBCs, Platelets, Plasma)
- Stock movement tracking (inflow, issued, reserved, expired, replenished)
- Low-stock alerts
- District-wide stock discovery across participating facilities
- Blood donation camp management
- Demand forecasting with uncertainty, data freshness, and transparent fallbacks
"""

from functools import wraps
from datetime import datetime
import math
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity

from models import (
    db,
    User,
    BloodBank,
    BloodInventory,
    StockMovement,
    BloodCamp,
    BloodRequest,
    BloodBankRequestAcceptance,
    DonationHistory
)
from services.demand_forecast_service import DemandForecastService

blood_bank_bp = Blueprint("blood_bank", __name__)

BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
COMPONENTS = ["Whole Blood", "RBC", "Platelets", "Plasma"]
LOW_STOCK_THRESHOLD = 10


def blood_bank_required():
    """Restricts access to authenticated users with role 'blood_bank' or 'admin'."""
    def wrapper(fn):
        @wraps(fn)
        @jwt_required()
        def decorator(*args, **kwargs):
            try:
                user_id = int(get_jwt_identity())
            except (TypeError, ValueError):
                return jsonify({"error": "Invalid authentication token identity"}), 401

            user = db.session.get(User, user_id)
            if not user or user.role not in ("blood_bank", "admin"):
                return jsonify({"error": "Access denied: Blood Bank authorized account required"}), 403

            if getattr(user, "status", "active") == "suspended":
                return jsonify({
                    "error": f"Blood bank account suspended: {user.suspension_reason or 'Contact system administrator.'}"
                }), 403

            return fn(user, *args, **kwargs)
        return decorator
    return wrapper


def _get_user_bank(user):
    """Helper to locate the BloodBank record tied to this user, or first bank for admin."""
    bank = BloodBank.query.filter_by(user_id=user.id).first()
    if not bank and user.role == "admin":
        bank = BloodBank.query.first()
    return bank


# =========================================================
# 1. OVERVIEW & LIVE METRICS
# =========================================================

@blood_bank_bp.route("/api/blood-bank/overview", methods=["GET"])
@blood_bank_required()
def get_overview(current_user):
    bank = _get_user_bank(current_user)
    bank_id = bank.id if bank else None

    # Total units in inventory
    inv_query = BloodInventory.query
    if bank_id:
        inv_query = inv_query.filter_by(blood_bank_id=bank_id)
    inventories = inv_query.all()

    total_available = sum(i.units or 0 for i in inventories)
    total_reserved = sum(i.reserved_units or 0 for i in inventories)
    total_issued = sum(i.issued_units or 0 for i in inventories)
    total_expired = sum(i.expired_units or 0 for i in inventories)

    # Low stock alerts (< LOW_STOCK_THRESHOLD)
    low_stock_items = []
    for item in inventories:
        if (item.units or 0) < LOW_STOCK_THRESHOLD:
            low_stock_items.append({
                "blood_group": item.blood_group,
                "component": item.component,
                "units": item.units,
                "threshold": LOW_STOCK_THRESHOLD
            })

    # Upcoming camps count
    camps_count = BloodCamp.query.filter(
        BloodCamp.status.in_(["scheduled", "ongoing"])
    )
    if bank_id:
        camps_count = camps_count.filter(
            (BloodCamp.blood_bank_id == bank_id) | (BloodCamp.organizer_id == current_user.id)
        )
    upcoming_camps = camps_count.count()

    # Recent movements
    mov_query = StockMovement.query
    if bank_id:
        mov_query = mov_query.filter_by(blood_bank_id=bank_id)
    recent_movements = mov_query.order_by(StockMovement.created_at.desc()).limit(5).all()

    return jsonify({
        "facility": {
            "id": bank.id if bank else None,
            "name": bank.name if bank else "Central Blood Bank",
            "district": bank.district if bank else "Regional",
            "location": bank.location if bank else ""
        },
        "metrics": {
            "total_available": total_available,
            "total_reserved": total_reserved,
            "total_issued": total_issued,
            "total_expired": total_expired,
            "low_stock_alerts_count": len(low_stock_items),
            "upcoming_camps_count": upcoming_camps
        },
        "low_stock_alerts": low_stock_items,
        "recent_movements": [
            {
                "id": m.id,
                "blood_group": m.blood_group,
                "component": m.component,
                "movement_type": m.movement_type,
                "units": m.units,
                "notes": m.notes,
                "created_at": m.created_at.isoformat() if m.created_at else None
            }
            for m in recent_movements
        ]
    }), 200


# =========================================================
# 2. INVENTORY MATRIX (BY GROUP & COMPONENT)
# =========================================================

@blood_bank_bp.route("/api/blood-bank/inventory-matrix", methods=["GET"])
@blood_bank_required()
def get_inventory_matrix(current_user):
    bank = _get_user_bank(current_user)
    bank_id = bank.id if bank else None

    items = BloodInventory.query
    if bank_id:
        items = items.filter_by(blood_bank_id=bank_id)
    records = items.all()

    # Index by (blood_group, component)
    matrix = {}
    for bg in BLOOD_GROUPS:
        matrix[bg] = {}
        for comp in COMPONENTS:
            matrix[bg][comp] = {
                "available": 0,
                "reserved": 0,
                "issued": 0,
                "expired": 0,
                "id": None
            }

    for r in records:
        bg = r.blood_group
        comp = r.component or "Whole Blood"
        if bg in matrix and comp in matrix[bg]:
            matrix[bg][comp] = {
                "available": r.units or 0,
                "reserved": r.reserved_units or 0,
                "issued": r.issued_units or 0,
                "expired": r.expired_units or 0,
                "id": r.id
            }

    return jsonify({
        "matrix": matrix,
        "blood_groups": BLOOD_GROUPS,
        "components": COMPONENTS,
        "low_stock_threshold": LOW_STOCK_THRESHOLD
    }), 200


# =========================================================
# 3. STOCK MOVEMENTS (INFLOW, ISSUE, RESERVE, EXPIRE)
# =========================================================

@blood_bank_bp.route("/api/blood-bank/stock-movement", methods=["POST"])
@blood_bank_required()
def record_stock_movement(current_user):
    data = request.get_json() or {}
    blood_group = data.get("blood_group")
    component = data.get("component", "Whole Blood")
    movement_type = data.get("movement_type")  # 'inflow', 'outflow', 'reserved', 'issued', 'expired', 'replenished'
    units = int(data.get("units", 0))
    notes = data.get("notes", "")

    if blood_group not in BLOOD_GROUPS:
        return jsonify({"error": f"Invalid blood group: {blood_group}"}), 400
    if component not in COMPONENTS:
        return jsonify({"error": f"Invalid component: {component}"}), 400
    if units <= 0:
        return jsonify({"error": "Units must be greater than 0"}), 400
    if movement_type not in ["inflow", "outflow", "reserved", "issued", "expired", "replenished"]:
        return jsonify({"error": f"Invalid movement type: {movement_type}"}), 400

    bank = _get_user_bank(current_user)
    bank_id = bank.id if bank else 1

    # Locate or create BloodInventory row
    inv = BloodInventory.query.filter_by(
        blood_bank_id=bank_id,
        blood_group=blood_group,
        component=component
    ).with_for_update().first()

    if not inv:
        inv = BloodInventory(
            blood_bank_id=bank_id,
            blood_group=blood_group,
            component=component,
            units=0,
            reserved_units=0,
            issued_units=0,
            expired_units=0
        )
        db.session.add(inv)

    # Apply movement logic atomically
    if movement_type in ["inflow", "replenished"]:
        inv.units = (inv.units or 0) + units
    elif movement_type == "reserved":
        if (inv.units or 0) < units:
            return jsonify({"error": f"Insufficient available units ({inv.units}) to reserve {units}"}), 400
        inv.units -= units
        inv.reserved_units = (inv.reserved_units or 0) + units
    elif movement_type == "issued":
        if (inv.units or 0) < units:
            return jsonify({"error": f"Insufficient units ({inv.units}) to issue {units}"}), 400
        inv.units -= units
        inv.issued_units = (inv.issued_units or 0) + units
    elif movement_type == "expired":
        if (inv.units or 0) < units:
            return jsonify({"error": f"Insufficient units ({inv.units}) to mark {units} expired"}), 400
        inv.units -= units
        inv.expired_units = (inv.expired_units or 0) + units
    elif movement_type == "outflow":
        if (inv.units or 0) < units:
            return jsonify({"error": f"Insufficient units ({inv.units}) for outflow"}), 400
        inv.units -= units

    # Log movement
    movement = StockMovement(
        blood_bank_id=bank_id,
        blood_group=blood_group,
        component=component,
        movement_type=movement_type,
        units=units,
        performed_by_id=current_user.id,
        notes=notes
    )
    db.session.add(movement)
    db.session.commit()

    return jsonify({
        "message": f"Successfully recorded {movement_type} of {units} units {blood_group} ({component})",
        "inventory": {
            "blood_group": inv.blood_group,
            "component": inv.component,
            "available": inv.units,
            "reserved": inv.reserved_units,
            "issued": inv.issued_units,
            "expired": inv.expired_units
        }
    }), 201


@blood_bank_bp.route("/api/blood-bank/stock-movements", methods=["GET"])
@blood_bank_required()
def get_stock_movements(current_user):
    bank = _get_user_bank(current_user)
    bank_id = bank.id if bank else None

    query = StockMovement.query
    if bank_id:
        query = query.filter_by(blood_bank_id=bank_id)

    movements = query.order_by(StockMovement.created_at.desc()).limit(50).all()

    return jsonify([
        {
            "id": m.id,
            "blood_group": m.blood_group,
            "component": m.component,
            "movement_type": m.movement_type,
            "units": m.units,
            "notes": m.notes,
            "performed_by": m.performed_by.name if m.performed_by else "System",
            "created_at": m.created_at.isoformat() if m.created_at else None
        }
        for m in movements
    ]), 200


# =========================================================
# 4. BLOOD CAMPS MANAGEMENT
# =========================================================

@blood_bank_bp.route("/api/blood-bank/camps", methods=["GET"])
@blood_bank_required()
def get_blood_camps(current_user):
    camps = BloodCamp.query.order_by(BloodCamp.start_date.desc()).all()
    return jsonify([
        {
            "id": c.id,
            "name": c.name,
            "organizer": c.organizer,
            "location": c.location,
            "district": c.district,
            "city": c.city,
            "state": c.state,
            "start_date": c.start_date.isoformat() if c.start_date else None,
            "end_date": c.end_date.isoformat() if c.end_date else None,
            "target_units": c.target_units,
            "collected_units": c.collected_units,
            "contact_person": c.contact_person,
            "contact_phone": c.contact_phone,
            "status": c.status
        }
        for c in camps
    ]), 200


@blood_bank_bp.route("/api/blood-bank/camps", methods=["POST"])
@blood_bank_required()
def create_blood_camp(current_user):
    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    organizer = (data.get("organizer") or current_user.name).strip()
    location = (data.get("location") or "").strip()
    district = (data.get("district") or "").strip()
    start_date_str = data.get("start_date")
    end_date_str = data.get("end_date")
    target_units = int(data.get("target_units") or 50)
    contact_phone = (data.get("contact_phone") or "").strip()

    if not name or not location:
        return jsonify({"error": "Camp name and location are required"}), 400

    try:
        start_date = datetime.fromisoformat(start_date_str.replace("Z", "+00:00")) if start_date_str else datetime.utcnow()
        end_date = datetime.fromisoformat(end_date_str.replace("Z", "+00:00")) if end_date_str else start_date
    except Exception:
        start_date = datetime.utcnow()
        end_date = start_date

    bank = _get_user_bank(current_user)

    camp = BloodCamp(
        name=name,
        organizer=organizer,
        organizer_id=current_user.id,
        blood_bank_id=bank.id if bank else None,
        location=location,
        district=district or (bank.district if bank else "Bangalore Urban"),
        city=data.get("city") or (bank.city if bank else "Bangalore"),
        state=data.get("state") or (bank.state if bank else "Karnataka"),
        start_date=start_date,
        end_date=end_date,
        target_units=target_units,
        contact_person=data.get("contact_person") or current_user.name,
        contact_phone=contact_phone or current_user.phone,
        status="scheduled"
    )
    db.session.add(camp)
    db.session.commit()

    return jsonify({
        "message": "Blood donation camp scheduled successfully",
        "camp_id": camp.id
    }), 201


# =========================================================
# 5. DISTRICT-LEVEL STOCK DISCOVERY
# =========================================================

@blood_bank_bp.route("/api/blood-bank/district-inventory", methods=["GET"])
@blood_bank_required()
def get_district_inventory(current_user):
    bank = _get_user_bank(current_user)
    district = request.args.get("district") or (bank.district if bank else "Bangalore Urban")

    # Participating blood banks in district
    banks = BloodBank.query.filter(
        (BloodBank.district == district) | (BloodBank.location.like(f"%{district}%"))
    ).all()
    bank_ids = [b.id for b in banks]

    results = []
    for b in banks:
        invs = BloodInventory.query.filter_by(blood_bank_id=b.id).all()
        stock = {bg: sum(i.units for i in invs if i.blood_group == bg) for bg in BLOOD_GROUPS}
        results.append({
            "facility_id": b.id,
            "facility_name": b.name,
            "facility_type": "Blood Bank",
            "district": b.district or district,
            "contact": b.contact,
            "stock_by_group": stock,
            "total_available": sum(stock.values())
        })

    return jsonify({
        "district": district,
        "participating_facilities_count": len(results),
        "facilities": results
    }), 200


# =========================================================
# 6. DEMAND FORECASTING (REAL ML / HISTORICAL STATS)
# =========================================================

@blood_bank_bp.route("/api/blood-bank/forecast", methods=["GET"])
@blood_bank_required()
def get_forecast(current_user):
    bank = _get_user_bank(current_user)
    district = bank.district if bank else "Bangalore Urban"
    blood_group = request.args.get("blood_group")

    forecast_data = DemandForecastService.get_forecast(
        blood_bank_id=bank.id if bank else None,
        district=district,
        target_blood_group=blood_group
    )

    return jsonify(forecast_data), 200

@blood_bank_bp.route("/api/blood-bank/hospital-requests", methods=["GET"])
@blood_bank_required()
def get_hospital_requests(current_user):
    bank = _get_user_bank(current_user)

    if not bank:
        return jsonify({"error": "No blood bank facility is linked to this account."}), 404

    city = (bank.city or "").strip()
    district = (bank.district or "").strip()

    if not city or not district:
        return jsonify({"error": "Blood bank city and district must be configured."}), 400

    # Fetch active requests from both hospitals and individual users.
    items = (
        BloodRequest.query
        .join(User, BloodRequest.user_id == User.id)
        .filter(BloodRequest.status.in_(["pending", "matched"]))
        .order_by(BloodRequest.created_at.desc())
        .all()
    )

    accepted_records = BloodBankRequestAcceptance.query.filter_by(
        blood_bank_id=bank.id
    ).all()
    accepted_by_request = {
        record.blood_request_id: record.accepted_at
        for record in accepted_records
    }

    results = []

    for item in items:
        request_city = (item.city or "").strip()
        request_district = (item.district or "").strip()

        # Exact city + district match takes priority.
        locality_match = (
            request_city.casefold() == city.casefold()
            and request_district.casefold() == district.casefold()
        )

        # Use GPS only when locality information is incomplete.
        locality_incomplete = not request_city or not request_district
        gps_match = False
        distance_km = None

        if (
            not locality_match
            and locality_incomplete
            and bank.latitude is not None
            and bank.longitude is not None
            and item.latitude is not None
            and item.longitude is not None
        ):
            lat1 = math.radians(float(bank.latitude))
            lon1 = math.radians(float(bank.longitude))
            lat2 = math.radians(float(item.latitude))
            lon2 = math.radians(float(item.longitude))

            dlat = lat2 - lat1
            dlon = lon2 - lon1

            a = (
                math.sin(dlat / 2) ** 2
                + math.cos(lat1) * math.cos(lat2)
                * math.sin(dlon / 2) ** 2
            )
            distance_km = 6371.0 * 2 * math.atan2(
                math.sqrt(a), math.sqrt(1 - a)
            )
            gps_match = distance_km <= 10.0

        if not locality_match and not gps_match:
            continue

        role = (item.requester.role or "").strip().lower() if item.requester else ""

        if role == "hospital":
            source_type = "Hospital"
        elif role in ("user", "donor"):
            source_type = "Individual"
        else:
            source_type = "Other"

        results.append({
            "id": item.id,
            "request_source": source_type,
            "hospital_name": item.hospital_name or (
                "Hospital" if source_type == "Hospital" else "Individual requester"
            ),
            "blood_group": item.blood_group,
            "units": item.units,
            "priority": item.priority or "normal",
            "location": item.location or "",
            "city": request_city,
            "district": request_district,
            "required_by": item.required_by.isoformat() if item.required_by else None,
            "contact_name": item.contact_name or "",
            "contact_phone": item.contact_phone or "",
            "status": item.status,
            "accepted": item.id in accepted_by_request,
            "accepted_at": (
                accepted_by_request[item.id].isoformat()
                if item.id in accepted_by_request else None
            ),
            "created_at": item.created_at.isoformat() if item.created_at else None
        })

    return jsonify({
        "scope": {
            "blood_bank": bank.name,
            "city": city,
            "district": district,
            "state": bank.state or ""
        },
        "count": len(results),
        "requests": results
    }), 200

@blood_bank_bp.route(
    "/api/blood-bank/requests/<int:request_id>/accept",
    methods=["POST"]
)
@blood_bank_required()
def accept_blood_request(current_user, request_id):
    bank = _get_user_bank(current_user)

    if not bank:
        return jsonify({"error": "No blood bank facility is linked to this account."}), 404

    if not bank.city or not bank.district:
        return jsonify({"error": "Blood bank city and district must be configured."}), 400

    blood_request = db.session.get(BloodRequest, request_id)

    if not blood_request:
        return jsonify({"error": "Blood request not found."}), 404

    if blood_request.status not in ("pending", "matched"):
        return jsonify({"error": "This request is no longer active."}), 409

    request_city = (blood_request.city or "").strip()
    request_district = (blood_request.district or "").strip()

    locality_match = (
        request_city.casefold() == bank.city.strip().casefold()
        and request_district.casefold() == bank.district.strip().casefold()
    )

    locality_incomplete = not request_city or not request_district
    gps_match = False

    if (
        not locality_match
        and locality_incomplete
        and bank.latitude is not None
        and bank.longitude is not None
        and blood_request.latitude is not None
        and blood_request.longitude is not None
    ):
        lat1 = math.radians(float(bank.latitude))
        lon1 = math.radians(float(bank.longitude))
        lat2 = math.radians(float(blood_request.latitude))
        lon2 = math.radians(float(blood_request.longitude))

        dlat = lat2 - lat1
        dlon = lon2 - lon1

        a = (
            math.sin(dlat / 2) ** 2
            + math.cos(lat1) * math.cos(lat2)
            * math.sin(dlon / 2) ** 2
        )
        distance_km = 6371.0 * 2 * math.atan2(
            math.sqrt(a), math.sqrt(1 - a)
        )
        gps_match = distance_km <= 10.0

    if not locality_match and not gps_match:
        return jsonify({"error": "This request is outside your blood bank's service area."}), 403

    existing = BloodBankRequestAcceptance.query.filter_by(
        blood_request_id=blood_request.id,
        blood_bank_id=bank.id
    ).first()

    if existing:
        return jsonify({
            "message": "This blood request has already been accepted by your bank.",
            "request_id": blood_request.id,
            "accepted": True,
            "accepted_at": existing.accepted_at.isoformat()
        }), 200

    acceptance = BloodBankRequestAcceptance(
        blood_request_id=blood_request.id,
        blood_bank_id=bank.id,
        accepted_at=datetime.utcnow()
    )

    try:
        db.session.add(acceptance)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current = BloodBankRequestAcceptance.query.filter_by(
            blood_request_id=blood_request.id,
            blood_bank_id=bank.id
        ).first()

        if current:
            return jsonify({
                "message": "This blood request has already been accepted by your bank.",
                "request_id": blood_request.id,
                "accepted": True,
                "accepted_at": current.accepted_at.isoformat()
            }), 200

        raise

    return jsonify({
        "message": "Blood request accepted successfully.",
        "request_id": blood_request.id,
        "accepted": True,
        "accepted_at": acceptance.accepted_at.isoformat()
    }), 200

