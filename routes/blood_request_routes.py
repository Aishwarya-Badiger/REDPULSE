
"""
REDPULSE — Blood Request Routes

Handles:
- Accepted donor details for requesters and administrators
- Requester request history
- Blood request cancellation
- Donation completion confirmation
- Country, state, district, city and hospital lookup APIs
"""

import logging
from datetime import datetime

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity

from models import (
    db,
    User,
    Donor,
    BloodRequest,
    DonationHistory,
)

blood_request_bp = Blueprint("blood_request_bp", __name__)

logger = logging.getLogger(__name__)


# =========================================================
# COMMON HELPERS
# =========================================================

def _current_user_id():
    """Return the authenticated user's integer ID, or None."""
    try:
        return int(get_jwt_identity())
    except (TypeError, ValueError):
        return None


def _format_datetime(value, fmt="%Y-%m-%d %H:%M:%S"):
    """Safely format optional datetime values."""
    return value.strftime(fmt) if value else None


def _is_admin(user):
    return bool(user and user.role == "admin")


def _request_access_allowed(blood_request, user_id, user):
    return (
        blood_request.user_id == user_id
        or _is_admin(user)
    )


def _location_service():
    from services.location_service import LocationService
    return LocationService


# =========================================================
# REQUESTER ACCESS TO ACCEPTED DONOR DETAILS
# =========================================================

@blood_request_bp.route(
    "/api/request/<int:request_id>/accepted-donors",
    methods=["GET"],
)
@blood_request_bp.route(
    "/api/requests/<int:request_id>/accepted-donors",
    methods=["GET"],
)
@jwt_required()
def get_accepted_donors_for_request(request_id):

    user_id = _current_user_id()

    if user_id is None:
        return jsonify({"error": "Invalid authentication token identity"}), 401

    try:
        user = db.session.get(User, user_id)
        blood_request = db.session.get(BloodRequest, request_id)

        if not blood_request:
            return jsonify({"error": "Blood request not found"}), 404

        if not _request_access_allowed(blood_request, user_id, user):
            return jsonify({
                "error": "Unauthorized: You can only view accepted donors for your own requests."
            }), 403

        donations = (
            DonationHistory.query
            .filter_by(request_id=request_id)
            .filter(
                DonationHistory.status.in_(["accepted", "completed"])
            )
            .all()
        )

        accepted_donors = []

        for donation in donations:
            donor = db.session.get(Donor, donation.donor_id)

            if not donor or not donor.user:
                continue

            accepted_donors.append({
                "donation_id": donation.id,
                "donor_name": donor.user.name,
                "phone": (
                    donor.user.phone
                    or "Contact via RedPulse coordinator"
                ),
                "blood_group": donor.blood_group,
                "status": donation.status,
                "accepted_at": _format_datetime(donation.donated_at),
                "completed_at": _format_datetime(donation.completed_at),
            })

        return jsonify({
            "request_id": blood_request.id,
            "blood_group": blood_request.blood_group,
            "location": blood_request.location,
            "status": blood_request.status,
            "units_needed": blood_request.units,
            "accepted_donors_count": len(accepted_donors),
            "accepted_donors": accepted_donors,
        }), 200

    except Exception:
        db.session.rollback()
        logger.exception("Failed to retrieve accepted donors for request %s", request_id)
        return jsonify({"error": "Unable to retrieve accepted donor details"}), 500


# =========================================================
# REQUESTER VIEW OF OWN REQUESTS
# =========================================================

@blood_request_bp.route("/api/my-requests", methods=["GET"])
@jwt_required()
def get_my_requests():

    user_id = _current_user_id()

    if user_id is None:
        return jsonify({"error": "Invalid user identity"}), 401

    try:
        requests_list = (
            BloodRequest.query
            .filter_by(user_id=user_id)
            .order_by(BloodRequest.id.desc())
            .all()
        )

        results = []

        for blood_request in requests_list:
            accepted_donation = None

            if blood_request.matched_donor_id:
                accepted_donation = (
                    DonationHistory.query
                    .filter_by(
                        request_id=blood_request.id,
                        donor_id=blood_request.matched_donor_id,
                    )
                    .filter(
                        DonationHistory.status.in_(["accepted", "completed"])
                    )
                    .first()
                )

            donor_info = None

            if accepted_donation:
                donor = db.session.get(
                    Donor,
                    accepted_donation.donor_id,
                )

                if donor and donor.user:
                    donor_info = {
                        "donation_id": accepted_donation.id,
                        "donor_name": donor.user.name,
                        "phone": donor.user.phone,
                        "blood_group": donor.blood_group,
                        "status": accepted_donation.status,
                    }

            results.append({
                "id": blood_request.id,
                "blood_group": blood_request.blood_group,
                "units": blood_request.units,
                "location": blood_request.location,
                "priority": blood_request.priority,
                "status": blood_request.status,
                "created_at": _format_datetime(
                    blood_request.created_at,
                    "%Y-%m-%d %H:%M",
                ),
                "completed_at": _format_datetime(
                    blood_request.completed_at,
                    "%Y-%m-%d %H:%M",
                ),
                "accepted_donor": donor_info,
            })

        return jsonify({"requests": results}), 200

    except Exception:
        db.session.rollback()
        logger.exception("Failed to retrieve requests for user %s", user_id)
        return jsonify({"error": "Unable to retrieve your requests"}), 500


# =========================================================
# REQUEST CANCELLATION
# =========================================================

@blood_request_bp.route(
    "/api/request/<int:request_id>/cancel",
    methods=["POST"],
)
@jwt_required()
def cancel_blood_request(request_id):

    user_id = _current_user_id()

    if user_id is None:
        return jsonify({"error": "Invalid user identity"}), 401

    try:
        user = db.session.get(User, user_id)

        blood_request = (
            BloodRequest.query
            .filter_by(id=request_id)
            .with_for_update()
            .first()
        )

        if not blood_request:
            return jsonify({"error": "Blood request not found"}), 404

        if not _request_access_allowed(blood_request, user_id, user):
            return jsonify({
                "error": "Unauthorized to cancel this request."
            }), 403

        if blood_request.status == "completed":
            return jsonify({
                "error": "Cannot cancel a completed blood request."
            }), 400

        if blood_request.status == "cancelled":
            return jsonify({
                "error": "This blood request is already cancelled."
            }), 400

        data = request.get_json(silent=True) or {}

        reason = data.get("reason", "Cancelled by user")

        if not isinstance(reason, str):
            reason = "Cancelled by user"

        reason = reason.strip() or "Cancelled by user"

        blood_request.status = "cancelled"
        blood_request.cancelled_at = datetime.utcnow()
        blood_request.cancellation_reason = reason

        donations = (
            DonationHistory.query
            .filter_by(
                request_id=blood_request.id,
                status="accepted",
            )
            .with_for_update()
            .all()
        )

        for donation in donations:
            donation.status = "cancelled"

            donor = db.session.get(Donor, donation.donor_id)

            if donor and donor.days_until_eligible == 0:
                donor.availability_status = "available"

        db.session.commit()

        return jsonify({
            "message": "Blood request has been cancelled.",
            "request_id": blood_request.id,
            "status": "cancelled",
        }), 200

    except Exception:
        db.session.rollback()
        logger.exception("Failed to cancel blood request %s", request_id)
        return jsonify({"error": "Unable to cancel blood request"}), 500


# =========================================================
# CONFIRM DONATION COMPLETION
# =========================================================

@blood_request_bp.route(
    "/api/donation/<int:history_id>/complete",
    methods=["POST"],
)
@blood_request_bp.route(
    "/api/request/donation/<int:history_id>/complete",
    methods=["POST"],
)
@jwt_required()
def confirm_donation_by_requester(history_id):

    user_id = _current_user_id()

    if user_id is None:
        return jsonify({"error": "Invalid user identity"}), 401

    try:
        from services.cooldown_service import CooldownService

        result = CooldownService.confirm_donation_completion(
            history_id=history_id,
            authorized_user_id=user_id,
        )

        return jsonify({
            "message": (
                "Donation completion confirmed! "
                "90-day rest period is now active for donor."
            ),
            "history_id": history_id,
            "status": "completed",
            "next_eligible_date": result["next_eligible_date"],
        }), 200

    except ValueError as error:
        message = str(error)
        status_code = 404 if "not found" in message.lower() else 400
        return jsonify({"error": message}), status_code

    except PermissionError as error:
        return jsonify({"error": str(error)}), 403

    except Exception:
        db.session.rollback()
        logger.exception(
            "Donation completion failed for history %s",
            history_id,
        )
        return jsonify({
            "error": "Unable to confirm donation completion"
        }), 500


# =========================================================
# LOCATION HIERARCHY API
# =========================================================

@blood_request_bp.route(
    "/api/locations/countries",
    methods=["GET"],
)
def get_countries_api():

    try:
        LocationService = _location_service()

        return jsonify({
            "countries": LocationService.get_countries()
        }), 200

    except Exception:
        logger.exception("Country lookup failed")
        return jsonify({
            "error": "Unable to load countries",
            "countries": [],
        }), 502


@blood_request_bp.route(
    "/api/locations/states",
    methods=["GET"],
)
def get_states_api():

    country = request.args.get("country", "India").strip()

    try:
        LocationService = _location_service()
        states = LocationService.get_states(country)

        return jsonify({
            "country": country,
            "states": states,
        }), 200

    except Exception:
        logger.exception("State lookup failed for %s", country)
        return jsonify({
            "error": "Unable to load states",
            "country": country,
            "states": [],
        }), 502


@blood_request_bp.route(
    "/api/locations/districts",
    methods=["GET"],
)
def get_districts_api():

    country = request.args.get("country", "India").strip()
    state = request.args.get("state", "").strip()

    if not state:
        return jsonify({
            "error": "state query parameter required",
            "districts": [],
        }), 400

    try:
        LocationService = _location_service()

        districts = LocationService.get_districts(
            state=state,
            country=country,
        )

        return jsonify({
            "state": state,
            "districts": districts,
        }), 200

    except Exception:
        logger.exception("District lookup failed for %s", state)
        return jsonify({
            "error": "Unable to load districts",
            "state": state,
            "districts": [],
        }), 502


@blood_request_bp.route(
    "/api/locations/cities",
    methods=["GET"],
)
def get_cities_api():

    country = request.args.get("country", "India").strip()
    state = request.args.get("state", "").strip()
    district = request.args.get("district", "").strip()

    if not state or not district:
        return jsonify({
            "error": "Both state and district query parameters are required",
            "cities": [],
        }), 400

    try:
        LocationService = _location_service()

        cities = LocationService.get_cities(
            state=state,
            district=district,
            country=country,
        )

        return jsonify({
            "state": state,
            "district": district,
            "cities": cities,
        }), 200

    except Exception:
        logger.exception(
            "City lookup failed for %s, %s",
            district,
            state,
        )
        return jsonify({
            "error": "Unable to load cities",
            "state": state,
            "district": district,
            "cities": [],
        }), 502


# =========================================================
# HOSPITAL LOOKUP API
# =========================================================

@blood_request_bp.route(
    "/api/locations/hospitals",
    methods=["GET"],
)
def get_hospitals_api():

    country = request.args.get("country", "India").strip()
    state = request.args.get("state", "").strip()
    city = request.args.get("city", "").strip()
    district = request.args.get("district", "").strip()
    city_code = request.args.get("city_code", "").strip()

    if not state or not (city or district):
        return jsonify({
            "error": "State and either city or district are required",
            "hospitals": [],
            "count": 0,
        }), 400

    try:
        LocationService = _location_service()

        hospitals = LocationService.get_hospitals_for_location(
            country=country,
            state=state,
            city=city or None,
            district=district or None,
            city_code=city_code or None,
        )

        return jsonify({
            "hospitals": hospitals,
            "count": len(hospitals),
        }), 200

    except Exception:
        logger.exception(
            "Hospital lookup failed for %s, %s",
            city,
            state,
        )
        return jsonify({
            "error": "Unable to load hospitals",
            "hospitals": [],
            "count": 0,
        }), 502


# =========================================================
# BLOOD BANK LOOKUP API
# =========================================================

@blood_request_bp.route(
    "/api/locations/blood-banks",
    methods=["GET"],
)
def get_blood_banks_api():
    country = request.args.get("country", "India").strip()
    state = request.args.get("state", "").strip()
    city = request.args.get("city", "").strip()
    district = request.args.get("district", "").strip()

    if not state or not (city or district):
        return jsonify({
            "error": "State and either city or district are required",
            "blood_banks": [],
            "count": 0,
        }), 400

    try:
        LocationService = _location_service()

        blood_banks = LocationService.get_blood_banks_for_location(
            country=country,
            state=state,
            city=city or None,
            district=district or None,
        )

        return jsonify({
            "blood_banks": blood_banks,
            "count": len(blood_banks),
        }), 200

    except Exception:
        logger.exception(
            "Blood-bank lookup failed for %s, %s",
            city,
            state,
        )
        return jsonify({
            "error": "Unable to load blood banks",
            "blood_banks": [],
            "count": 0,
        }), 502
