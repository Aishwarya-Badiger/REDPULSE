
"""
REDPULSE — Hospital Routes & Clinical Emergency Operations
Dedicated endpoints for authorized hospital personnel:
- Real-time Hospital Clinical Dashboard Overview
- Filterable Emergency Blood Requests
- Validated Emergency Request Creation
- Intelligent Donor Matching with 90-day Cooldown Enforcement
- Donor Response Tracking & Contact Coordination
- Donation Lifecycle Timeline & Authorized Completion Confirmation
- Hospital Facility Profile Management
"""

from functools import wraps
from datetime import datetime, timedelta
from config import Config

from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from sqlalchemy.orm import joinedload
from services.voice_service import make_voice_call
from twilio.request_validator import RequestValidator

from models import (
    db,
    User,
    Hospital,
    BloodRequest,
    RequestEscalation,
    DonationHistory,
    DonorNotification,
    Donor,
    BloodCamp,
    StockMovement,
    BloodInventory,
)

from services.cooldown_service import CooldownService
from services.matching_services import MatchingService
from services.notification_services import notify_donor
from services.demand_forecast_service import DemandForecastService
import services.socket_service as socket_service


hospital_bp = Blueprint("hospital", __name__)


# =========================================================
# ROLE-BASED ACCESS CONTROL DECORATOR
# =========================================================

def hospital_required():
    """
    Restricts access to authenticated hospital users or administrators.
    """

    def wrapper(fn):

        @wraps(fn)
        @jwt_required()
        def decorator(*args, **kwargs):

            try:
                user_id = int(get_jwt_identity())
            except (TypeError, ValueError):
                return jsonify({
                    "error": "Invalid authentication token identity"
                }), 401

            user = db.session.get(User, user_id)

            if not user or user.role not in ("hospital", "admin"):
                return jsonify({
                    "error": "Access denied: Hospital authorized account required"
                }), 403

            if getattr(user, "status", "active") == "suspended":
                return jsonify({
                    "error": (
                        f"Hospital account suspended: "
                        f"{user.suspension_reason or 'Contact system administrator.'}"
                    )
                }), 403

            return fn(user, *args, **kwargs)

        return decorator

    return wrapper


# =========================================================
# 1. HOSPITAL DASHBOARD OVERVIEW & LIVE METRICS
# =========================================================

@hospital_bp.route("/api/hospital/overview", methods=["GET"])
@hospital_required()
def get_hospital_overview(current_user):

    # Restrict all statistics and activity to this hospital account.
    base_query = BloodRequest.query.filter(
        BloodRequest.user_id == current_user.id
    )

    total_requests = base_query.count()

    active_requests = base_query.filter(
        BloodRequest.status.in_(["pending", "matched"])
    ).count()

    emergency_requests = base_query.filter(
        BloodRequest.priority.in_(["emergency", "critical"])
    ).count()

    # Count accepted donations that have not yet been completed.
    donations_in_progress = (
        DonationHistory.query
        .join(
            BloodRequest,
            DonationHistory.request_id == BloodRequest.id
        )
        .filter(
            BloodRequest.user_id == current_user.id,
            DonationHistory.status == "accepted"
        )
        .count()
    )

    donations_completed = (
        DonationHistory.query
        .join(
            BloodRequest,
            DonationHistory.request_id == BloodRequest.id
        )
        .filter(
            BloodRequest.user_id == current_user.id,
            DonationHistory.status == "completed"
        )
        .count()
    )

    recent_requests = (
        base_query
        .order_by(BloodRequest.id.desc())
        .limit(10)
        .all()
    )

    recent_activity = []

    for item in recent_requests:
        recent_activity.append({
            "id": item.id,
            "reference": f"#REQ-{item.id:04d}",
            "blood_group": item.blood_group,
            "units": item.units,
            "priority": item.priority,
            "status": item.status,
            "created_at": (
                item.created_at.strftime("%Y-%m-%d %H:%M")
                if item.created_at else None
            ),
        })

    facility = Hospital.query.filter_by(
        user_id=current_user.id
    ).first()

    facility_name = (
        facility.name
        if facility and facility.name
        else current_user.name
    )

    return jsonify({
        "facility_name": facility_name,
        "statistics": {
            "total_requests": total_requests,
            "active_requests": active_requests,
            "emergency_requests": emergency_requests,
            "donations_in_progress": donations_in_progress,
            "donations_completed": donations_completed,
        },
        "recent_activity": recent_activity,
    }), 200


# =========================================================
# 1. HOSPITAL DASHBOARD OVERVIEW & LIVE METRICS
# =========================================================
@hospital_bp.route(
    "/api/hospital/requests/<int:request_id>/match",
    methods=["POST"]
)
@hospital_required()
def match_donors_for_hospital_request(current_user, request_id):

    blood_request = db.session.get(BloodRequest, request_id)

    if not blood_request:
        return jsonify({"error": "Blood request not found"}), 404

    is_owner = blood_request.user_id == current_user.id
    is_admin = current_user.role == "admin"

    if not (is_owner or is_admin):
        return jsonify({
            "error": "Unauthorized: Cannot perform matching on another hospital's request."
        }), 403

    if blood_request.status not in ("pending", "matched"):
        return jsonify({
            "error": (
                f"Cannot match donors for a request in "
                f"'{blood_request.status}' status."
            )
        }), 400

    data = request.get_json(silent=True) or {}

    try:
        max_distance = float(data.get("max_distance_km", 25))

        if not (0 < max_distance <= 500):
            raise ValueError

    except (ValueError, TypeError):
        return jsonify({
            "error": "max_distance_km must be between 0 and 500"
        }), 400

    matches = MatchingService.find_matching_donors(
        blood_request,
        max_distance_km=max_distance,
        exclude_already_notified=False
    )

    matched_candidates = []

    for m in matches:
        donor = m["donor"]
        donor_user = donor.user

        address_parts = [
            donor.location,
            donor.city,
            donor.district,
            donor.state,
            donor.country
        ]

        donor_address = ", ".join(
            str(part).strip()
            for part in address_parts
            if part and str(part).strip()
        )

        matched_candidates.append({
            "donor_id": donor.id,
            "donor_name": (
                donor_user.name if donor_user else "Not provided"
            ),
            "donor_phone": (
                donor_user.phone if donor_user else None
            ),
            "donor_email": (
                donor_user.email if donor_user else None
            ),
            "donor_address": donor_address or "Not provided",

            "blood_group": m["blood_group"],
            "verification_status": m["verification_status"],
            "distance_km": m["distance_km"],
            "distance_label": m.get(
                "distance_label",
                "Local area"
            ),
            "acceptance_probability": m["acceptance_probability"],
            "composite_rank_score": m.get(
                "composite_rank_score",
                m["acceptance_probability"]
            ),
            "is_ml_predicted": m.get(
                "is_ml_predicted",
                False
            ),
            "prediction_method": m.get(
                "prediction_method",
                "ProximityHeuristic"
            ),
            "contact_status": "Contact details available to authorized hospital staff"
        })

    return jsonify({
        "request_id": blood_request.id,
        "reference": f"#REQ-{blood_request.id:04d}",
        "blood_group": blood_request.blood_group,
        "max_distance_km": max_distance,
        "matched_count": len(matched_candidates),
        "candidates": matched_candidates,
    }), 200

# =========================================================
# 2. LIST & FILTER HOSPITAL'S BLOOD REQUESTS
# =========================================================

@hospital_bp.route("/api/hospital/requests", methods=["GET"])
@hospital_required()
def get_hospital_requests(current_user):

    user_id = current_user.id

    query = BloodRequest.query.filter_by(user_id=user_id)

    status_filter = request.args.get(
        "status", ""
    ).strip().lower()

    priority_filter = request.args.get(
        "priority", ""
    ).strip().lower()

    search_query = request.args.get(
        "search", ""
    ).strip()

    if status_filter and status_filter != "all":
        query = query.filter(
            BloodRequest.status == status_filter
        )

    if priority_filter and priority_filter != "all":
        query = query.filter(
            BloodRequest.priority == priority_filter
        )

    if search_query:
        query = query.filter(
            db.or_(
                BloodRequest.blood_group.ilike(f"%{search_query}%"),
                BloodRequest.location.ilike(f"%{search_query}%"),
                BloodRequest.priority.ilike(f"%{search_query}%"),
            )
        )

    requests_list = query.order_by(
        BloodRequest.id.desc()
    ).all()

    req_ids = [r.id for r in requests_list]

    donations_by_req = {}

    if req_ids:

        all_donations = (
            DonationHistory.query
            .filter(DonationHistory.request_id.in_(req_ids))
            .filter(
                DonationHistory.status.in_(
                    ["accepted", "completed"]
                )
            )
            .options(
                joinedload(DonationHistory.donor).joinedload(Donor.user)
            )
            .order_by(DonationHistory.id.desc())
            .all()
        )

        for d in all_donations:
            donations_by_req.setdefault(
                d.request_id, []
            ).append(d)

    results = []

    for r in requests_list:

        accepted_donations = donations_by_req.get(r.id, [])

        matched_donor_summary = None

        if accepted_donations:

            latest_dh = accepted_donations[0]
            donor = latest_dh.donor

            if donor and donor.user:

                matched_donor_summary = {
                    "donor_name": donor.user.name,
                    "phone": (
                        donor.user.phone
                        or "Coordinate via RedPulse dispatcher"
                    ),
                    "blood_group": donor.blood_group,
                    "donation_status": latest_dh.status,
                    "accepted_at": (
                        latest_dh.donated_at.strftime("%Y-%m-%d %H:%M")
                        if latest_dh.donated_at else None
                    ),
                }

        results.append({
            "id": r.id,
            "reference": f"#REQ-{r.id:04d}",
            "blood_group": r.blood_group,
            "units": r.units,
            "location": r.location,
            "latitude": r.latitude,
            "longitude": r.longitude,
            "priority": r.priority,
            "status": r.status,
            "created_at": (
                r.created_at.strftime("%Y-%m-%d %H:%M")
                if r.created_at else None
            ),
            "matched_at": (
                r.matched_at.strftime("%Y-%m-%d %H:%M")
                if r.matched_at else None
            ),
            "completed_at": (
                r.completed_at.strftime("%Y-%m-%d %H:%M")
                if r.completed_at else None
            ),
            "accepted_donors_count": len(accepted_donations),
            "matched_donor": matched_donor_summary,
        })

    return jsonify({
        "total": len(results),
        "requests": results,
    }), 200


# =========================================================
# 3. CREATE EMERGENCY BLOOD REQUEST
# =========================================================

@hospital_bp.route("/api/hospital/requests", methods=["POST"])
@hospital_required()
def create_hospital_request(current_user):

    data = request.get_json(silent=True) or {}

    blood_group = str(
        data.get("blood_group", "")
    ).strip().upper()

    valid_groups = (
        "A+", "A-", "B+", "B-",
        "AB+", "AB-", "O+", "O-"
    )

    if blood_group not in valid_groups:
        return jsonify({
            "error": (
                f"Invalid blood group. Must be one of: "
                f"{', '.join(valid_groups)}"
            )
        }), 400

    try:
        units = int(data.get("units", 1))

        if units <= 0 or units > 50:
            return jsonify({
                "error": "Units requested must be an integer between 1 and 50"
            }), 400

    except (ValueError, TypeError):
        return jsonify({
            "error": "Units must be a valid whole number"
        }), 400

    facility = Hospital.query.filter_by(
        user_id=current_user.id
    ).first()

    if not facility:
        return jsonify({
            "error": "No hospital facility is linked to this account"
        }), 400

    location = str(
        data.get("location") or facility.location or current_user.name
    ).strip()

    priority = str(
        data.get("priority", "emergency")
    ).strip().lower()

    valid_priorities = (
        "normal", "high", "emergency", "critical"
    )

    if priority not in valid_priorities:
        priority = "emergency"

    # Coordinates validation
    latitude = data.get("latitude")
    longitude = data.get("longitude")

    if (latitude is None) != (longitude is None):
        return jsonify({
            "error": "Latitude and longitude must be provided together"
        }), 400

    if latitude is not None and longitude is not None:

        try:
            latitude = float(latitude)
            longitude = float(longitude)

            if not (
                -90 <= latitude <= 90
                and -180 <= longitude <= 180
            ):
                return jsonify({
                    "error": "Invalid geographical coordinates range"
                }), 400

        except (ValueError, TypeError):
            return jsonify({
                "error": "Latitude and longitude must be valid floating numbers"
            }), 400

    else:
        if (
            facility.latitude is not None
            and facility.longitude is not None
        ):
            latitude = facility.latitude
            longitude = facility.longitude

    req = BloodRequest(
        user_id=current_user.id,
        hospital_id=facility.id,
        hospital_name=facility.name,
        blood_group=blood_group,
        units=units,
        location=location,
        latitude=latitude,
        longitude=longitude,
        priority=priority,
        status="pending",
    )

    try:
        # Save the request first so its ID and created_at are available.
        db.session.add(req)
        db.session.flush()

        # Register the first automatic escalation exactly 2 hours later.
        escalation = RequestEscalation(
            request_id=req.id,
            stage1_due_at=(
                req.created_at or datetime.utcnow()
            ) + timedelta(hours=2),
        )

        db.session.add(escalation)

        # Request and escalation schedule commit atomically.
        db.session.commit()

        current_app.logger.info(
            "Escalation schedule created for request %s; "
            "stage 1 due at %s",
            req.id,
            escalation.stage1_due_at,
        )

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Failed to create hospital blood request"
        )

        return jsonify({
            "error": "Database error while registering blood request"
        }), 500

    # Emit real-time WebSocket event
    if socket_service.socketio:

        try:
            socket_service.socketio.emit(
                "new_request",
                {
                    "request_id": req.id,
                    "blood_group": req.blood_group,
                    "location": req.location,
                    "priority": req.priority,
                    "units": req.units,
                },
                room=f"hospital_user_{req.user_id}",
            )

        except Exception:
            current_app.logger.exception(
                "WebSocket request event failed for request %s",
                req.id
            )

    # -----------------------------------------------------
    # DONOR MATCHING AND NOTIFICATION
    # -----------------------------------------------------

    matched_count = 0
    dashboard_count = 0
    external_delivery_count = 0
    notification_errors = []
    notification_results = []

    try:

        matches = MatchingService.find_matching_donors(
            req,
            max_distance_km=25,
            require_coordinates=True
        )

        matched_count = len(matches)

        for m in matches:

            donor = m["donor"]

            # Cooldown and availability checks remain inside
            # MatchingService and notify_donor.

            try:
                res = notify_donor(
                    donor=donor,
                    request=req,
                    distance_km=m["distance_km"],
                    probability=m["acceptance_probability"]
                )

                if not res:
                    notification_results.append({
                        "donor_id": donor.id,
                        "status": "EMPTY_RESULT"
                    })
                    continue

                notification_results.append({
    "donor_id": donor.id,
    "status": res.get("status"),
    "sms_status": res.get("sms_status"),
    "voice_status": res.get("voice_status"),
    "push_status": res.get("push_status"),
    "sms_error": res.get("sms_error"),
    "voice_error": res.get("voice_error")
})

                # Dashboard notification is counted separately.
                if res.get("push_status") in (
                    "Sent",
                    "Already Sent"
                ):
                    dashboard_count += 1

                # Only actual Twilio acceptance counts here.
                # Mock SMS and mock voice calls are excluded.
                sms_success = (
                    res.get("sms_status") == "SMS_ACCEPTED"
                )

                voice_success = (
                    res.get("voice_status") in (
                        "DELIVERED",
                        "SENT"
                    )
                    and not res.get("mock", False)
                )

                if sms_success or voice_success:
                    external_delivery_count += 1

            except Exception as exc:

                current_app.logger.exception(
                    "Notification failed for donor %s, request %s",
                    donor.id,
                    req.id
                )

                notification_errors.append({
                    "donor_id": donor.id,
                    "error": str(exc)
                })

    except Exception:

        current_app.logger.exception(
            "Donor matching failed for request %s",
            req.id
        )

    # -----------------------------------------------------
    # API RESPONSE
    # -----------------------------------------------------

    return jsonify({
        "message": (
            "Emergency blood request registered. "
            "Donor matching and notification attempts processed."
        ),
        "request_id": req.id,
        "reference": f"#REQ-{req.id:04d}",
        "blood_group": req.blood_group,
        "units": req.units,
        "priority": req.priority,
        "location": req.location,
        "status": req.status,

        "matched_donors": matched_count,

        "dashboard_notifications": dashboard_count,

        "external_deliveries_accepted": external_delivery_count,

        "notification_results": notification_results,

        "notification_errors_count": len(notification_errors),

        "notification_errors": notification_errors,

    }), 201


# =========================================================
# 4. GET SINGLE REQUEST DETAILS & LIFECYCLE TIMELINE
# =========================================================

@hospital_bp.route(
    "/api/hospital/requests/<int:request_id>",
    methods=["GET"]
)
@hospital_required()
def get_hospital_request_detail(current_user, request_id):

    blood_request = db.session.get(
        BloodRequest, request_id
    )

    if not blood_request:
        return jsonify({
            "error": "Blood request not found"
        }), 404

    is_owner = blood_request.user_id == current_user.id
    is_admin = current_user.role == "admin"

    if not (is_owner or is_admin):
        return jsonify({
            "error": (
                "Unauthorized: You do not have permission "
                "to view this hospital request."
            )
        }), 403

    donations = (
        DonationHistory.query
        .filter_by(request_id=request_id)
        .order_by(DonationHistory.id.desc())
        .all()
    )

    donations_data = []

    for dh in donations:

        donor = db.session.get(
            Donor, dh.donor_id
        )

        donor_user = donor.user if donor else None
        contact_allowed = dh.status in ("accepted", "completed")

        donor_address = ", ".join(
            value for value in [
                donor.location if donor else None,
                donor.city if donor else None,
                donor.district if donor else None,
                donor.state if donor else None,
                donor.country if donor else None,
            ]
            if value and value.strip()
        ) if contact_allowed else None

        donations_data.append({
            "donation_id": dh.id,
            "donor_id": dh.donor_id,
            "donor_name": (
                donor_user.name
                if contact_allowed and donor_user
                else "Restricted until donor accepts"
            ),
            "donor_blood_group": (
                donor.blood_group if donor else "Unknown"
            ),
            "donor_phone": (
                donor_user.phone
                if contact_allowed and donor_user and donor_user.phone
                else "Not provided" if contact_allowed
                else "Restricted until donor accepts"
            ),
            "donor_email": (
                donor_user.email
                if contact_allowed and donor_user and donor_user.email
                else "Not provided" if contact_allowed
                else "Restricted until donor accepts"
            ),
            "donor_address": donor_address or (
                "Not provided" if contact_allowed
                else "Restricted until donor accepts"
            ),
            "donor_verification": (
                donor.verification_status if donor else "pending"
            ),
            "status": dh.status,
            "units_donated": dh.units_donated or 1,
            "notes": dh.notes or "",
            "accepted_at": (
                dh.donated_at.strftime("%Y-%m-%d %H:%M:%S")
                if dh.donated_at else None
            ),
            "completed_at": (
                dh.completed_at.strftime("%Y-%m-%d %H:%M:%S")
                if dh.completed_at else None
            ),
        })

    # Notification dispatch telemetry
    notif_records = (
        DonorNotification.query
        .filter_by(request_id=request_id)
        .order_by(DonorNotification.id.desc())
        .all()
    )

    notifications_data = []

    for n in notif_records:

        notifications_data.append({
            "id": n.id,
            "donor_id": n.donor_id,
            "type": n.notification_type,
            "delivery_status": n.delivery_status,
            "distance_km": n.distance_km,
            "acceptance_probability": n.acceptance_probability,
            "sent_at": (
                n.sent_at.strftime("%Y-%m-%d %H:%M")
                if n.sent_at else None
            ),
        })

    # Lifecycle timeline
    timeline = [
        {
            "stage": "Request Created",
            "status": "completed",
            "timestamp": (
                blood_request.created_at.strftime("%Y-%m-%d %H:%M:%S")
                if blood_request.created_at else None
            ),
            "detail": (
                f"Emergency request registered for "
                f"{blood_request.units} unit(s) of "
                f"{blood_request.blood_group} blood."
            )
        },
        {
            "stage": "Donor Matching & Dispatch",
            "status": (
                "completed"
                if len(notifications_data) > 0
                or blood_request.status != "pending"
                else "in_progress"
            ),
            "timestamp": (
                blood_request.created_at.strftime("%Y-%m-%d %H:%M:%S")
                if blood_request.created_at else None
            ),
            "detail": (
                f"{len(notifications_data)} notification record(s) "
                f"available for this request."
            )
        },
        {
            "stage": "Donor Response",
            "status": (
                "completed"
                if len(donations_data) > 0
                else (
                    "cancelled"
                    if blood_request.status == "cancelled"
                    else "pending"
                )
            ),
            "timestamp": (
                blood_request.matched_at.strftime("%Y-%m-%d %H:%M:%S")
                if blood_request.matched_at else None
            ),
            "detail": (
                f"{len(donations_data)} donor response(s) logged."
                if donations_data
                else "Awaiting donor response."
            )
        },
        {
            "stage": "Clinical Completion",
            "status": (
                "completed"
                if blood_request.status == "completed"
                else (
                    "cancelled"
                    if blood_request.status == "cancelled"
                    else "pending"
                )
            ),
            "timestamp": (
                blood_request.completed_at.strftime("%Y-%m-%d %H:%M:%S")
                if blood_request.completed_at else None
            ),
            "detail": (
                "Donation successfully confirmed; "
                "90-day clinical cooldown active for donor."
                if blood_request.status == "completed"
                else "Pending medical completion."
            )
        }
    ]

    return jsonify({
        "id": blood_request.id,
        "reference": f"#REQ-{blood_request.id:04d}",
        "blood_group": blood_request.blood_group,
        "units": blood_request.units,
        "location": blood_request.location,
        "latitude": blood_request.latitude,
        "longitude": blood_request.longitude,
        "priority": blood_request.priority,
        "status": blood_request.status,
        "created_at": (
            blood_request.created_at.strftime("%Y-%m-%d %H:%M:%S")
            if blood_request.created_at else None
        ),
        "matched_at": (
            blood_request.matched_at.strftime("%Y-%m-%d %H:%M:%S")
            if blood_request.matched_at else None
        ),
        "completed_at": (
            blood_request.completed_at.strftime("%Y-%m-%d %H:%M:%S")
            if blood_request.completed_at else None
        ),
        "cancelled_at": (
            blood_request.cancelled_at.strftime("%Y-%m-%d %H:%M:%S")
            if blood_request.cancelled_at else None
        ),
        "cancellation_reason": blood_request.cancellation_reason,
        "donations": donations_data,
        "notifications": notifications_data,
        "timeline": timeline,
    }), 200


# =========================================================
# 6. CANCEL HOSPITAL BLOOD REQUEST
# =========================================================

@hospital_bp.route(
    "/api/hospital/requests/<int:request_id>/cancel",
    methods=["POST"]
)
@hospital_required()
def cancel_hospital_request(current_user, request_id):

    blood_request = (
        BloodRequest.query
        .filter_by(id=request_id)
        .with_for_update()
        .first()
    )

    if not blood_request:
        return jsonify({
            "error": "Blood request not found"
        }), 404

    is_owner = blood_request.user_id == current_user.id
    is_admin = current_user.role == "admin"

    if not (is_owner or is_admin):
        return jsonify({
            "error": (
                "Unauthorized: Cannot cancel another hospital's request."
            )
        }), 403

    if blood_request.status == "completed":
        return jsonify({
            "error": "A completed request cannot be cancelled."
        }), 400

    if blood_request.status == "cancelled":
        return jsonify({
            "error": "This request is already cancelled."
        }), 400

    data = request.get_json(silent=True) or {}

    reason = str(
        data.get(
            "reason",
            "Cancelled by hospital coordinator"
        )
    ).strip()

    now = datetime.utcnow()

    blood_request.status = "cancelled"
    blood_request.cancelled_at = now
    blood_request.cancellation_reason = reason

    # Restore donor availability if previously matched
    if blood_request.matched_donor_id:

        donor = db.session.get(
            Donor,
            blood_request.matched_donor_id
        )

        if (
            donor
            and donor.availability_status == "unavailable"
        ):

            cooldown = CooldownService.get_cooldown_details(
                donor
            )

            if not cooldown["in_cooldown"]:
                donor.availability_status = "available"

    donations = (
        DonationHistory.query
        .filter_by(
            request_id=request_id,
            status="accepted"
        )
        .with_for_update()
        .all()
    )

    for dh in donations:
        dh.status = "cancelled"

    try:
        db.session.commit()

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Failed to cancel hospital request %s",
            request_id
        )

        return jsonify({
            "error": "Failed to cancel blood request"
        }), 500

    return jsonify({
        "message": "Blood request successfully cancelled.",
        "request_id": blood_request.id,
        "status": "cancelled",
        "cancelled_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    }), 200

@hospital_bp.route(
    "/api/hospital/requests/<int:request_id>/donors/<int:donor_id>/call",
    methods=["POST"]
)
@hospital_required()
def manually_call_matched_donor(current_user, request_id, donor_id):

    blood_request = db.session.get(BloodRequest, request_id)

    if not blood_request:
        return jsonify({"error": "Blood request not found"}), 404

    is_owner = blood_request.user_id == current_user.id
    is_admin = current_user.role == "admin"

    if not (is_owner or is_admin):
        return jsonify({"error": "Unauthorized request"}), 403

    if blood_request.status not in ("pending", "matched"):
        return jsonify({
            "error": "This blood request is no longer active."
        }), 400

    data = request.get_json(silent=True) or {}

    try:
        max_distance = float(data.get("max_distance_km", 25))

        if not (0 < max_distance <= 500):
            raise ValueError

    except (ValueError, TypeError):
        return jsonify({
            "error": "Invalid matching distance."
        }), 400

    donor = db.session.get(Donor, donor_id)

    if not donor or not donor.user:
        return jsonify({"error": "Donor not found"}), 404

    # Revalidate donor against the matching algorithm.
    # This prevents calling an arbitrary donor ID.
    current_matches = MatchingService.find_matching_donors(
        blood_request,
        max_distance_km=max_distance,
        exclude_already_notified=False
    )

    eligible_ids = {
        match["donor_id"]
        for match in current_matches
    }

    if donor.id not in eligible_ids:
        return jsonify({
            "error": (
                "This donor is no longer eligible for this request. "
                "Please run matching again."
            )
        }), 400

    if not donor.user.phone:
        return jsonify({
            "error": "This donor has no registered phone number."
        }), 400

    try:
        result = make_voice_call(
            donor=donor,
            blood_request=blood_request,
            require_status_callback=True
        )

        status = result.get("status")

        if status == "SENT":
            return jsonify({
                "success": True,
                "status": status,
                "message": "Twilio accepted the call request.",
                "call_sid": result.get("call_sid")
            }), 200

        if status == "MOCKED":
            return jsonify({
                "success": True,
                "status": status,
                "message": "Mock call completed. No real call was placed.",
                "call_sid": result.get("call_sid"),
                "call_status": "mocked",
                "call_answered": False
            }), 200

        messages = {
            "DUPLICATE_SKIPPED": "A call has already been sent or is currently being processed for this donor and request.",
            "UNAVAILABLE_SKIPPED": "Donor is currently unavailable.",
            "OPTED_OUT_SKIPPED": "Donor has disabled voice notifications.",
            "NO_PHONE_SKIPPED": "Donor has no registered phone number.",
            "REQUEST_INACTIVE_SKIPPED": "The blood request is no longer active.",
            "NOT_CONFIGURED": "Twilio is not configured.",
            "FAILED": result.get("error", "The call could not be placed.")
        }

        return jsonify({
            "success": False,
            "status": status,
            "error": messages.get(
                status,
                result.get("error", "Call could not be initiated.")
            )
        }), 400

    except Exception:
        current_app.logger.exception(
            "Manual donor call failed for donor %s, request %s",
            donor_id,
            request_id
        )

        return jsonify({
            "success": False,
            "error": "Unexpected error while initiating the donor call."
        }), 500


# =========================================================
# MANUAL DONOR CALL STATUS
# =========================================================

@hospital_bp.route(
    "/api/hospital/twilio/voice-status",
    methods=["POST"]
)
def twilio_voice_status_callback():
    """
    Receives Twilio voice-call status updates.
    Only accepts requests with a valid Twilio signature.
    """

    auth_token = Config.TWILIO_AUTH_TOKEN
    public_base_url = Config.TWILIO_PUBLIC_BASE_URL

    if not auth_token or not public_base_url:
        current_app.logger.error(
            "Twilio callback rejected: callback configuration is missing."
        )
        return jsonify({"error": "Callback configuration unavailable"}), 503

    signature = request.headers.get("X-Twilio-Signature", "")

    external_url = public_base_url.rstrip("/") + request.path

    if request.query_string:
        external_url += "?" + request.query_string.decode("utf-8")

    try:
        validator = RequestValidator(auth_token)

        valid_signature = validator.validate(
            external_url,
            request.form,
            signature
        )

        if not valid_signature:
            current_app.logger.warning(
                "Rejected Twilio callback with invalid signature."
            )
            return jsonify({"error": "Invalid Twilio signature"}), 403

    except Exception:
        current_app.logger.exception(
            "Twilio callback signature validation failed."
        )
        return jsonify({"error": "Signature validation failed"}), 403

    call_sid = request.form.get("CallSid", "").strip()
    call_status = request.form.get("CallStatus", "").strip().lower()

    allowed_statuses = {
        "queued",
        "initiated",
        "ringing",
        "in-progress",
        "completed",
        "busy",
        "failed",
        "no-answer",
        "canceled",
    }

    if not call_sid or call_status not in allowed_statuses:
        return jsonify({"error": "Invalid callback data"}), 400

    try:
        notification = DonorNotification.query.filter_by(
            call_sid=call_sid,
            notification_type="call"
        ).first()

        if not notification:
            current_app.logger.warning(
                "No donor notification found for Twilio CallSid."
            )
            return jsonify({"error": "Call record not found"}), 404

        notification.call_status = call_status

        if call_status in {"in-progress", "completed"}:
            notification.call_answered = True

        db.session.commit()

        current_app.logger.info(
            "Updated donor voice-call status: %s",
            call_status
        )

        return "", 204

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Failed to save Twilio voice-call status."
        )
        return jsonify({"error": "Unable to save call status"}), 500


@hospital_bp.route(
    "/api/hospital/requests/<int:request_id>/donors/<int:donor_id>/call-status",
    methods=["GET"]
)
@hospital_required()
def get_manual_donor_call_status(current_user, request_id, donor_id):

    blood_request = db.session.get(BloodRequest, request_id)

    if not blood_request:
        return jsonify({"error": "Blood request not found"}), 404

    is_owner = blood_request.user_id == current_user.id
    is_admin = current_user.role == "admin"

    if not (is_owner or is_admin):
        return jsonify({"error": "Unauthorized request"}), 403

    donor = db.session.get(Donor, donor_id)

    if not donor:
        return jsonify({"error": "Donor not found"}), 404

    notification = DonorNotification.query.filter_by(
        donor_id=donor_id,
        request_id=request_id,
        notification_type="call"
    ).first()

    if not notification:
        return jsonify({
            "success": True,
            "call_status": "not_called",
            "call_answered": False,
            "delivery_status": None,
            "call_sid": None
        }), 200

    return jsonify({
        "success": True,
        "call_status": notification.call_status or notification.delivery_status,
        "call_answered": bool(notification.call_answered),
        "delivery_status": notification.delivery_status,
        "call_sid": notification.call_sid
    }), 200


# =========================================================
# 7. CONFIRM DONATION COMPLETION
# =========================================================

@hospital_bp.route(
    "/api/hospital/donations/<int:history_id>/complete",
    methods=["POST"]
)
@hospital_required()
def confirm_hospital_donation(current_user, history_id):

    data = request.get_json(silent=True) or {}

    notes = str(
        data.get("notes", "")
    ).strip()

    try:
        units_donated = int(
            data.get("units_donated", 1)
        )

    except (ValueError, TypeError):
        units_donated = 1

    try:

        result = CooldownService.confirm_donation_completion(
            history_id=history_id,
            authorized_user_id=current_user.id,
            notes=notes,
            units_donated=units_donated,
        )

    except ValueError as val_err:

        msg = str(val_err)

        status_code = (
            404 if "not found" in msg.lower() else 400
        )

        return jsonify({
            "error": msg
        }), status_code

    except PermissionError as perm_err:

        return jsonify({
            "error": str(perm_err)
        }), 403

    return jsonify({
        "message": (
            "Donation successfully confirmed. "
            "Authoritative 90-day donor rest restriction is now active."
        ),
        "history_id": history_id,
        "status": "completed",
        "completed_at": result["completed_at"],
        "next_eligible_date": result["next_eligible_date"],
        "cooldown_days": result["cooldown_days"],
    }), 200


# =========================================================
# 8. HOSPITAL FACILITY PROFILE
# =========================================================

@hospital_bp.route(
    "/api/hospital/profile",
    methods=["GET"]
)
@hospital_required()
def get_hospital_profile(current_user):

    facility = Hospital.query.filter_by(
        name=current_user.name
    ).first()

    return jsonify({
        "user_id": current_user.id,
        "name": current_user.name,
        "email": current_user.email,
        "phone": current_user.phone or (
            facility.contact if facility else ""
        ),
        "role": current_user.role,
        "location": (
            facility.location if facility else "Not specified"
        ),
        "latitude": facility.latitude if facility else None,
        "longitude": facility.longitude if facility else None,
        "facility_status": (
            facility.status if facility else "active"
        ),
        "has_registered_facility": facility is not None,
    }), 200


@hospital_bp.route(
    "/api/hospital/profile",
    methods=["PUT"]
)
@hospital_required()
def update_hospital_profile(current_user):

    data = request.get_json(silent=True) or {}

    if "phone" in data:
        current_user.phone = (
            str(data["phone"]).strip()[:15] or None
        )

    facility = Hospital.query.filter_by(
        name=current_user.name
    ).first()

    if "location" in data:

        new_loc = str(
            data["location"]
        ).strip()

        if facility and new_loc:
            facility.location = new_loc

    if "latitude" in data and "longitude" in data:

        try:

            if (
                data["latitude"] is not None
                and data["longitude"] is not None
            ):

                lat = float(data["latitude"])
                lon = float(data["longitude"])

                if -90 <= lat <= 90 and -180 <= lon <= 180:

                    if facility:
                        facility.latitude = lat
                        facility.longitude = lon

        except (ValueError, TypeError):
            return jsonify({
                "error": "Invalid latitude or longitude"
            }), 400

    try:
        db.session.commit()

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Failed to update hospital profile"
        )

        return jsonify({
            "error": "Failed to update profile"
        }), 500

    return jsonify({
        "message": "Hospital profile updated successfully",
        "name": current_user.name,
        "phone": current_user.phone,
        "location": (
            facility.location if facility else "Not specified"
        ),
    }), 200


# =========================================================
# 9. BACKWARD COMPATIBILITY ENDPOINTS
# =========================================================

@hospital_bp.route(
    "/hospital",
    methods=["POST"]
)
def legacy_add_hospital():

    data = request.get_json(silent=True) or {}

    hospital = Hospital(
        name=data.get("name", "Unknown Facility"),
        location=data.get("location"),
        latitude=data.get("latitude"),
        longitude=data.get("longitude"),
        contact=data.get("contact")
    )

    db.session.add(hospital)

    try:
        db.session.commit()

    except Exception:
        db.session.rollback()

        return jsonify({
            "error": "Failed to add hospital"
        }), 500

    return jsonify({
        "message": "Hospital Added Successfully"
    }), 201


@hospital_bp.route(
    "/hospitals",
    methods=["GET"]
)
def legacy_get_hospitals():

    hospitals = Hospital.query.all()

    result = [
        {
            "id": h.id,
            "name": h.name,
            "location": h.location,
            "contact": h.contact
        }
        for h in hospitals
    ]

    return jsonify(result), 200


# =========================================================
# 10. HOSPITAL BLOOD CAMPS & DEMAND FORECAST
# =========================================================

@hospital_bp.route(
    "/api/hospital/camps",
    methods=["GET"]
)
@hospital_required()
def get_hospital_camps(current_user):

    facility = Hospital.query.filter_by(
        user_id=current_user.id
    ).first()

    facility_id = facility.id if facility else None

    query = BloodCamp.query

    if facility_id:

        query = query.filter(
            (BloodCamp.hospital_id == facility_id)
            | (BloodCamp.organizer_id == current_user.id)
        )

    camps = query.order_by(
        BloodCamp.start_date.desc()
    ).all()

    return jsonify([
        {
            "id": c.id,
            "name": c.name,
            "organizer": c.organizer,
            "location": c.location,
            "district": c.district,
            "start_date": (
                c.start_date.isoformat()
                if c.start_date else None
            ),
            "end_date": (
                c.end_date.isoformat()
                if c.end_date else None
            ),
            "target_units": c.target_units,
            "collected_units": c.collected_units,
            "status": c.status
        }
        for c in camps
    ]), 200


@hospital_bp.route(
    "/api/hospital/camps",
    methods=["POST"]
)
@hospital_required()
def create_hospital_camp(current_user):

    facility = Hospital.query.filter_by(
        user_id=current_user.id
    ).first()

    data = request.get_json(silent=True) or {}

    name = (data.get("name") or "").strip()

    location = (
        data.get("location")
        or (facility.location if facility else "")
    ).strip()

    try:
        target_units = int(
            data.get("target_units") or 50
        )

        if target_units <= 0:
            raise ValueError

    except (ValueError, TypeError):
        return jsonify({
            "error": "Target units must be a positive whole number"
        }), 400

    start_date_str = data.get("start_date")
    end_date_str = data.get("end_date")

    if not name or not location:
        return jsonify({
            "error": "Camp title and location are required"
        }), 400

    try:

        start_date = (
            datetime.fromisoformat(
                start_date_str.replace("Z", "+00:00")
            )
            if start_date_str
            else datetime.utcnow()
        )

        end_date = (
            datetime.fromisoformat(
                end_date_str.replace("Z", "+00:00")
            )
            if end_date_str
            else start_date
        )

        if end_date < start_date:
            return jsonify({
                "error": "Camp end date cannot be before start date"
            }), 400

    except (ValueError, TypeError, AttributeError):

        return jsonify({
            "error": "Invalid camp start or end date"
        }), 400

    camp = BloodCamp(
        name=name,
        organizer=current_user.name,
        organizer_id=current_user.id,
        hospital_id=facility.id if facility else None,
        location=location,
        district=facility.district if facility else "Regional",
        city=facility.city if facility else "City Center",
        state=facility.state if facility else "State",
        start_date=start_date,
        end_date=end_date,
        target_units=target_units,
        contact_person=current_user.name,
        contact_phone=current_user.phone,
        status="scheduled"
    )

    db.session.add(camp)

    try:
        db.session.commit()

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Failed to create hospital blood camp"
        )

        return jsonify({
            "error": "Failed to schedule blood donation drive"
        }), 500

    return jsonify({
        "message": "Blood donation drive scheduled successfully",
        "camp_id": camp.id
    }), 201


@hospital_bp.route(
    "/api/hospital/forecast",
    methods=["GET"]
)
@hospital_required()
def get_hospital_forecast(current_user):

    facility = Hospital.query.filter_by(
        user_id=current_user.id
    ).first()

    facility_id = facility.id if facility else None
    district = facility.district if facility else None

    blood_group = request.args.get("blood_group")

    forecast_data = DemandForecastService.get_forecast(
        hospital_id=facility_id,
        district=district,
        target_blood_group=blood_group
    )

    return jsonify(forecast_data), 200


@hospital_bp.route(
    "/api/hospital/inventory",
    methods=["GET"]
)
@hospital_required()
def get_hospital_inventory(current_user):

    facility = Hospital.query.filter_by(
        user_id=current_user.id
    ).first()

    facility_id = facility.id if facility else None

    records = (
        BloodInventory.query.filter_by(
            hospital_id=facility_id
        ).all()
        if facility_id
        else []
    )

    return jsonify([
        {
            "id": r.id,
            "blood_group": r.blood_group,
            "component": r.component,
            "available_units": r.units,
            "reserved_units": r.reserved_units,
            "issued_units": r.issued_units
            
        }
        for r in records
    ]), 200
