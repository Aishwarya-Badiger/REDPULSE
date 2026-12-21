"""
REDPULSE — Donor Routes
Comprehensive donor APIs:
- Donor Profile & clinical info
- 90-Day Cooldown & Availability Controls
- Blood Request matching & response
- Donation History with authoritative confirmation tracking
- Secure document upload, AI analysis & download
- Notification delivery & read tracking
"""

import os
import hashlib
from datetime import datetime, timedelta
from flask import Blueprint, request, jsonify, send_from_directory
from flask_jwt_extended import jwt_required, get_jwt_identity

from models import (
    db,
    User,
    Donor,
    DonorDocument,
    BloodRequest,
    DonationHistory,
    DonorNotification,
)
from services.document_service import DocumentService, UPLOAD_FOLDER
from services.cooldown_service import CooldownService
from utils.blood_compatibility import COMPATIBILITY
from utils.distance import calculate_distance

donor_bp = Blueprint("donor_bp", __name__)


def get_current_user_and_donor():
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return None, None
    user = db.session.get(User, user_id)
    donor = Donor.query.filter_by(user_id=user_id).first() if user else None
    return user, donor


# =========================================================
# 1. DONOR PROFILE
# =========================================================

@donor_bp.route("/api/donor/profile", methods=["GET"])
@jwt_required()
def get_donor_profile():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    cooldown = CooldownService.get_cooldown_details(donor)
    db.session.commit()

    return jsonify({
        "donor_id": donor.id,
        "user_id": user.id,
        "name": user.name,
        "email": user.email,
        "phone": user.phone or "",
        "blood_group": donor.blood_group,
        "age": donor.age,
        "country": donor.country or "India",
        "state": donor.state or "",
        "district": donor.district or "",
        "city": donor.city or "",
        "location": donor.location or "Not specified",
        "latitude": donor.latitude,
        "longitude": donor.longitude,
        "verification_status": donor.verification_status,
        "availability_status": donor.availability_status,
        "is_available": donor.is_available,
        "total_donations": cooldown["total_completed_donations"],
        "cooldown": cooldown,
    }), 200


@donor_bp.route("/api/donor/profile", methods=["PUT"])
@jwt_required()
def update_donor_profile():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    data = request.get_json(silent=True) or {}

    if "phone" in data:
        phone_val = str(data["phone"]).strip()
        if phone_val and len(phone_val) > 20:
            return jsonify({"error": "Phone number is too long"}), 400
        user.phone = phone_val or None

    if "country" in data:
        donor.country = str(data["country"]).strip() or "India"
    if "state" in data:
        donor.state = str(data["state"]).strip() or None
    if "district" in data:
        donor.district = str(data["district"]).strip() or None
    if "city" in data:
        donor.city = str(data["city"]).strip() or None

    if "location" in data:
        loc_val = str(data["location"]).strip()
        if loc_val:
            donor.location = loc_val
    elif donor.city and donor.state:
        donor.location = f"{donor.city}, {donor.district or ''}, {donor.state}".replace(", ,", ",")

    # Update or derive coordinates if city is updated
    from services.location_service import LocationService
    if "latitude" in data and "longitude" in data and data["latitude"] is not None and data["longitude"] is not None:
        try:
            donor.latitude = float(data["latitude"])
            donor.longitude = float(data["longitude"])
        except (ValueError, TypeError):
            pass
    elif donor.city:
        coords = LocationService.get_city_coordinates(donor.country or "India", donor.state, donor.city)
        if coords:
            donor.latitude, donor.longitude, matched_dist = coords
            if not donor.district:
                donor.district = matched_dist

    if "age" in data and data["age"] is not None:
        try:
            age_int = int(data["age"])
            if age_int < 18 or age_int > 65:
                return jsonify({"error": "Donor age must be between 18 and 65"}), 400
            donor.age = age_int
        except ValueError:
            return jsonify({"error": "Age must be an integer"}), 400

    if "blood_group" in data and data["blood_group"]:
        new_bg = str(data["blood_group"]).strip().upper()
        if new_bg != donor.blood_group:
            valid_groups = ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-")
            if new_bg not in valid_groups:
                return jsonify({"error": "Invalid blood group"}), 400
            donor.blood_group = new_bg
            # Revert verification status to pending so clinical staff can reverify
            donor.verification_status = "pending"

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify({"error": "Could not update profile"}), 500

    return jsonify({
        "message": "Profile updated successfully",
        "phone": user.phone,
        "location": donor.location,
        "country": donor.country,
        "state": donor.state,
        "district": donor.district,
        "city": donor.city,
        "latitude": donor.latitude,
        "longitude": donor.longitude,
        "age": donor.age,
        "blood_group": donor.blood_group,
        "verification_status": donor.verification_status
    }), 200


# =========================================================
# 2. AVAILABILITY & 90-DAY COOLDOWN
# =========================================================

@donor_bp.route("/api/donor/availability", methods=["GET"])
@jwt_required()
def get_donor_availability():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    cooldown = CooldownService.get_cooldown_details(donor)
    db.session.commit()

    return jsonify({
        "donor_id": donor.id,
        "blood_group": donor.blood_group,
        "availability_status": donor.availability_status,
        "is_available": donor.is_available,
        "days_until_eligible": cooldown["remaining_days"],
        "next_eligible_date": cooldown["cooldown_until_str"],
        "last_donation_date": cooldown["last_donation_date_str"],
        "total_donations": cooldown["total_completed_donations"],
        "verification_status": donor.verification_status,
        "cooldown": cooldown,
    }), 200


@donor_bp.route("/api/donor/availability", methods=["POST"])
@jwt_required()
def toggle_donor_availability():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    data = request.get_json(silent=True) or {}
    new_status = data.get("availability_status")

    if new_status not in ("available", "unavailable"):
        return jsonify({"error": "availability_status must be 'available' or 'unavailable'"}), 400

    cooldown = CooldownService.get_cooldown_details(donor)

    # If the donor is currently under a 90-day rest restriction, prevent manual override to available
    if new_status == "available" and cooldown["in_cooldown"]:
        return jsonify({
            "error": (
                f"Cannot mark as available: 90-day rest restriction is currently active. "
                f"Next eligible date is {cooldown['cooldown_until_str']} "
                f"({cooldown['remaining_days']} days remaining)."
            )
        }), 400

    donor.availability_status = new_status
    db.session.commit()

    return jsonify({
        "message": f"Availability updated to {new_status}",
        "availability_status": donor.availability_status,
        "is_available": donor.is_available,
        "cooldown": CooldownService.get_cooldown_details(donor),
    }), 200


# =========================================================
# 3. BLOOD REQUESTS FOR DONOR
# =========================================================

@donor_bp.route("/api/donor/requests", methods=["GET"])
@jwt_required()
def get_donor_requests():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    cooldown = CooldownService.get_cooldown_details(donor)
    db.session.commit()

    if cooldown["in_cooldown"]:
        return jsonify({
            "in_cooldown": True,
            "remaining_days": cooldown["remaining_days"],
            "next_eligible_date": cooldown["cooldown_until_str"],
            "message": f"90-day cooldown active. Recovery period in progress ({cooldown['remaining_days']} days remaining).",
            "requests": [],
            "active_accepted": []
        }), 200

    compatible_groups = COMPATIBILITY.get(donor.blood_group, [])

    # Fetch pending emergency blood requests matching compatible blood groups
    pending_requests = (
        BloodRequest.query
        .filter(BloodRequest.status == "pending")
        .filter(BloodRequest.blood_group.in_(compatible_groups))
        .order_by(BloodRequest.id.desc())
        .limit(20)
        .all()
    )

    results = []
    for req in pending_requests:
        dist = None
        if donor.latitude and donor.longitude and req.latitude and req.longitude:
            dist = calculate_distance(donor.latitude, donor.longitude, req.latitude, req.longitude)

        results.append({
            "id": req.id,
            "reference": f"#REQ-{req.id:04d}",
            "blood_group": req.blood_group,
            "units": req.units,
            "location": req.location,
            "urgency": getattr(req, "urgency", "CRITICAL") or "CRITICAL",
            "distance_km": round(dist, 1) if dist is not None else None,
            "created_at": req.created_at.strftime("%Y-%m-%d %H:%M") if req.created_at else None,
            "status": req.status,
            "is_compatible": True
        })

    # Include active accepted requests
    active_donations = (
        DonationHistory.query
        .filter_by(donor_id=donor.id, status="accepted")
        .all()
    )
    active_accepted = []
    for dh in active_donations:
        req = dh.blood_request
        if req and req.status != "completed":
            dist = None
            if donor.latitude and donor.longitude and req.latitude and req.longitude:
                dist = calculate_distance(donor.latitude, donor.longitude, req.latitude, req.longitude)
            active_accepted.append({
                "id": req.id,
                "donation_id": dh.id,
                "reference": f"#REQ-{req.id:04d}",
                "blood_group": req.blood_group,
                "units": req.units,
                "location": req.location,
                "urgency": getattr(req, "urgency", "CRITICAL") or "CRITICAL",
                "distance_km": round(dist, 1) if dist is not None else None,
                "created_at": req.created_at.strftime("%Y-%m-%d %H:%M") if req.created_at else None,
                "status": "accepted_in_progress",
                "is_active_acceptance": True
            })

    return jsonify({
        "in_cooldown": False,
        "is_available": donor.is_available,
        "requests": results,
        "active_accepted": active_accepted
    }), 200


@donor_bp.route("/api/donor/requests/<int:request_id>/respond", methods=["POST"])
@jwt_required()
def respond_to_request(request_id):
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    data = request.get_json(silent=True) or {}
    response_val = str(data.get("response", "")).strip().lower()

    if response_val not in ("accepted", "rejected"):
        return jsonify({"error": "Response must be 'accepted' or 'rejected'"}), 400

    # Concurrency & row-level locking: Acquire exclusive lock on BloodRequest
    blood_request = (
        BloodRequest.query
        .filter_by(id=request_id)
        .with_for_update()
        .first()
    )
    if not blood_request:
        return jsonify({"error": "Blood request not found"}), 404

    if blood_request.status != "pending":
        return jsonify({"error": "This blood request is no longer pending"}), 409

    # Concurrency & row-level locking: Acquire exclusive lock on Donor
    donor_locked = (
        Donor.query
        .filter_by(id=donor.id)
        .with_for_update()
        .first()
    )
    if not donor_locked:
        return jsonify({"error": "Donor record not found"}), 404

    cooldown = CooldownService.get_cooldown_details(donor_locked)
    if response_val == "accepted":
        if cooldown["in_cooldown"]:
            return jsonify({
                "error": f"Cannot accept: 90-day rest period is currently active ({cooldown['remaining_days']} days remaining)."
            }), 409
        if not donor_locked.is_available:
            return jsonify({"error": "You are currently marked as unavailable for donations."}), 409

        existing = DonationHistory.query.filter_by(
            donor_id=donor_locked.id,
            request_id=blood_request.id,
            status="accepted"
        ).first()
        if existing:
            return jsonify({"error": "You have already accepted this blood request."}), 409

        active_commitment = DonationHistory.query.filter_by(
            donor_id=donor_locked.id,
            status="accepted"
        ).first()
        if active_commitment:
            return jsonify({"error": "You already have an active donation commitment in progress."}), 409

    try:
        history = DonationHistory(
            donor_id=donor_locked.id,
            request_id=blood_request.id,
            status=response_val,
        )
        db.session.add(history)

        if response_val == "accepted":
            donor_locked.availability_status = "unavailable"
            blood_request.status = "matched"
            blood_request.matched_donor_id = donor_locked.id
            blood_request.matched_at = datetime.utcnow()

        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify({"error": "Could not record response"}), 500

    return jsonify({
        "message": f"Response recorded: {response_val}",
        "request_id": blood_request.id,
        "status": response_val
    }), 200


# =========================================================
# 4. DONATION HISTORY
# =========================================================

@donor_bp.route("/api/donor/history", methods=["GET"])
@jwt_required()
def get_donor_history():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    history_records = (
        DonationHistory.query
        .filter_by(donor_id=donor.id)
        .order_by(DonationHistory.id.desc())
        .all()
    )

    cooldown = CooldownService.get_cooldown_details(donor)
    latest_completed = CooldownService.get_latest_completed_donation(donor.id)

    results = []
    for h in history_records:
        req = h.blood_request
        is_active_cooldown_source = (
            h.status == "completed"
            and latest_completed
            and h.id == latest_completed.id
            and cooldown["in_cooldown"]
        )

        completed_by_name = "Authorized Medical Authority"
        if h.completed_by:
            completed_by_name = h.completed_by.name or f"User #{h.completed_by.id}"

        results.append({
            "id": h.id,
            "request_id": h.request_id,
            "reference": f"#REQ-{h.request_id:04d}",
            "status": h.status,
            "units_donated": h.units_donated or 1,
            "hospital_location": req.location if req else "Hospital / Clinical Center",
            "blood_group": req.blood_group if req else donor.blood_group,
            "donated_at": h.donated_at.strftime("%Y-%m-%d %H:%M") if h.donated_at else None,
            "completed_at": h.completed_at.strftime("%Y-%m-%d %H:%M") if h.completed_at else None,
            "completed_by": completed_by_name if h.status == "completed" else None,
            "notes": h.notes or "",
            "is_active_cooldown_source": is_active_cooldown_source,
        })

    return jsonify({
        "donor_id": donor.id,
        "total_records": len(results),
        "total_completed": cooldown["total_completed_donations"],
        "cooldown": cooldown,
        "history": results
    }), 200


# =========================================================
# 5. NOTIFICATIONS
# =========================================================

@donor_bp.route("/api/donor/notifications", methods=["GET"])
@jwt_required()
def get_donor_notifications():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    notifications = (
        DonorNotification.query
        .filter_by(donor_id=donor.id)
        .order_by(DonorNotification.id.desc())
        .limit(30)
        .all()
    )

    results = []
    unread_count = 0
    for n in notifications:
        status_val = getattr(n, "status", "sent") or "sent"
        if status_val in ("sent", "unread"):
            unread_count += 1
        results.append({
            "id": n.id,
            "request_id": n.request_id,
            "reference": f"#REQ-{n.request_id:04d}" if n.request_id else "System Broadcast",
            "status": status_val,
            "created_at": n.created_at.strftime("%Y-%m-%d %H:%M") if getattr(n, "created_at", None) else "Recent",
        })

    return jsonify({
        "donor_id": donor.id,
        "unread_count": unread_count,
        "notifications": results
    }), 200


@donor_bp.route("/api/donor/notifications/read-all", methods=["POST"])
@jwt_required()
def mark_all_notifications_read():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    (
        DonorNotification.query
        .filter_by(donor_id=donor.id)
        .update({"status": "read"})
    )
    db.session.commit()
    return jsonify({"message": "All notifications marked as read"}), 200


# =========================================================
# 6. DOCUMENT UPLOAD & EVALUATION
# =========================================================

@donor_bp.route("/api/donor/documents/upload", methods=["POST"])
@jwt_required()
def upload_donor_document():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found. Please register as a donor first."}), 404

    if "file" not in request.files:
        return jsonify({"error": "No file uploaded. Please select a file."}), 400

    file = request.files["file"]
    document_type = request.form.get("document_type", "identity").strip().lower()
    document_category = request.form.get("document_category", "").strip().lower()

    if document_type not in ("identity", "medical"):
        return jsonify({"error": "document_type must be 'identity' or 'medical'"}), 400

    try:
        saved_file = DocumentService.save_document(
            file=file,
            donor_id=donor.id,
            document_type=document_type,
            document_category=document_category,
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception:
        return jsonify({"error": "Failed to save uploaded document."}), 500

    # OCR and AI Analysis
    try:
        extracted_text = DocumentService.extract_text(saved_file["file_path"])
        ai_result = DocumentService.analyze_document_with_ai(
            text=extracted_text,
            document_type=document_type,
            donor_blood_group=donor.blood_group,
        )
    except Exception:
        extracted_text = ""
        ai_result = {
            "review_status": "needs_human_review",
            "extracted_data": "{}",
            "ai_flags": "[\"Automatic extraction encountered an issue; human review required.\"]",
            "ai_confidence": 0.5,
        }

    doc = DonorDocument(
        donor_id=donor.id,
        document_type=document_type,
        document_category=document_category or "unspecified",
        filename=saved_file["filename"],
        original_filename=saved_file["original_filename"],
        file_path=saved_file["file_path"],
        file_size=saved_file["file_size"],
        mime_type=saved_file["mime_type"],
        review_status=ai_result["review_status"],
        ocr_text=extracted_text[:4000] if extracted_text else None,
        extracted_data=ai_result["extracted_data"],
        ai_flags=ai_result["ai_flags"],
        ai_confidence=ai_result["ai_confidence"],
    )

    db.session.add(doc)
    db.session.commit()

    return jsonify({
        "message": "Document uploaded and analyzed successfully",
        "document_id": doc.id,
        "review_status": doc.review_status,
        "ai_confidence": doc.ai_confidence,
        "ai_flags": doc.get_ai_flags(),
        "extracted_data": doc.get_extracted_data(),
    }), 201


@donor_bp.route("/api/donor/documents", methods=["GET"])
@jwt_required()
def get_my_documents():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    docs = DonorDocument.query.filter_by(donor_id=donor.id).order_by(DonorDocument.id.desc()).all()
    docs_data = []
    for d in docs:
        docs_data.append({
            "id": d.id,
            "document_type": d.document_type,
            "document_category": d.document_category,
            "original_filename": d.original_filename,
            "file_size": d.file_size,
            "mime_type": d.mime_type,
            "review_status": d.review_status,
            "ai_confidence": d.ai_confidence,
            "ai_flags": d.get_ai_flags(),
            "extracted_data": d.get_extracted_data(),
            "rejection_reason": d.rejection_reason,
            "created_at": d.created_at.strftime("%Y-%m-%d %H:%M") if d.created_at else None,
        })

    return jsonify({
        "donor_id": donor.id,
        "verification_status": donor.verification_status,
        "documents": docs_data,
    }), 200


@donor_bp.route("/api/documents/<int:doc_id>/download", methods=["GET"])
@jwt_required()
def download_document(doc_id):
    """
    Secure file delivery endpoint.
    Only the document owner or an authorized administrator can download/view the file.
    """
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid token"}), 401

    user = db.session.get(User, user_id)
    doc = db.session.get(DonorDocument, doc_id)

    if not doc or not user:
        return jsonify({"error": "Document not found"}), 404

    donor = db.session.get(Donor, doc.donor_id)
    is_owner = donor and donor.user_id == user.id
    is_admin = user.role == "admin"

    if not (is_owner or is_admin):
        return jsonify({"error": "Unauthorized: You do not have permission to view this document."}), 403

    safe_filename = os.path.basename(doc.filename)
    return send_from_directory(
        directory=UPLOAD_FOLDER,
        path=safe_filename,
        as_attachment=False,
        mimetype=doc.mime_type,
    )


# =========================================================
# TEMPORARY BREAK & AVAILABILITY OVERRIDES
# =========================================================

@donor_bp.route("/api/donor/temporary-break", methods=["POST"])
@jwt_required()
def set_temporary_break():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    data = request.get_json(silent=True) or {}
    days = data.get("days", 14)
    try:
        days = int(days)
        if days < 1 or days > 180:
            return jsonify({"error": "Break duration must be between 1 and 180 days"}), 400
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid days value"}), 400

    now = datetime.utcnow()
    donor.temporary_break_until = now + timedelta(days=days)
    donor.availability_status = "unavailable"
    db.session.commit()

    return jsonify({
        "message": f"Temporary break configured for {days} days. You will not receive emergency dispatch alerts until {donor.temporary_break_until.strftime('%Y-%m-%d')}.",
        "temporary_break_until": donor.temporary_break_until.strftime("%Y-%m-%d"),
        "availability_status": donor.availability_status,
        "is_available": False,
    }), 200


@donor_bp.route("/api/donor/resume-availability", methods=["POST"])
@jwt_required()
def resume_availability():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    cooldown = CooldownService.get_cooldown_details(donor)
    if cooldown["in_cooldown"]:
        return jsonify({
            "error": f"Cannot resume availability: Clinical 90-day cooldown is in progress ({cooldown['remaining_days']} days remaining)."
        }), 400

    donor.temporary_break_until = None
    donor.availability_status = "available"
    db.session.commit()

    return jsonify({
        "message": "Availability restored! You are now eligible for nearby emergency blood dispatch.",
        "availability_status": "available",
        "is_available": True,
    }), 200


# =========================================================
# DIGITAL DONOR PASSPORT & REWARD TIERS
# =========================================================

@donor_bp.route("/api/donor/passport", methods=["GET"])
@jwt_required()
def get_donor_passport():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    cooldown = CooldownService.get_cooldown_details(donor)
    total_completed = cooldown["total_completed_donations"]

    # Calculate milestone tier
    if total_completed >= 10:
        tier = "Champion Gold"
        tier_color = "#f59e0b"
    elif total_completed >= 5:
        tier = "Guardian Silver"
        tier_color = "#94a3b8"
    elif total_completed >= 1:
        tier = "Hero Bronze"
        tier_color = "#d97706"
    else:
        tier = "Initiate"
        tier_color = "#64748b"

    # Estimated lives impacted (1 donation touches up to 3 lives)
    estimated_lives_saved = total_completed * 3

    passport_hash = hashlib.sha256(f"PASSPORT:{donor.id}:{user.id}:{donor.blood_group}:{total_completed}".encode()).hexdigest()[:16].upper()

    return jsonify({
        "passport_id": f"RP-PASS-{donor.id:05d}",
        "passport_verification_code": passport_hash,
        "donor_id": donor.id,
        "donor_name": user.name,
        "blood_group": donor.blood_group,
        "verification_status": donor.verification_status,
        "tier": tier,
        "tier_color": tier_color,
        "total_donations": total_completed,
        "estimated_lives_saved": estimated_lives_saved,
        "badges": donor.get_badges_list(),
        "last_donation_date": cooldown["last_donation_date_str"],
        "next_eligible_date": cooldown["cooldown_until_str"],
        "in_cooldown": cooldown["in_cooldown"],
        "remaining_days": cooldown["remaining_days"],
        "issued_by": "RedPulse National Emergency Clinical Blood Network",
    }), 200


@donor_bp.route("/api/donor/badges-and-rewards", methods=["GET"])
@jwt_required()
def get_badges_and_rewards():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    cooldown = CooldownService.get_cooldown_details(donor)
    badges = donor.get_badges_list()
    messages = donor.get_appreciation_messages_list()

    return jsonify({
        "donor_id": donor.id,
        "donor_name": user.name,
        "blood_group": donor.blood_group,
        "total_donations": cooldown["total_completed_donations"],
        "badges": badges,
        "appreciation_messages": messages,
        "privacy_settings": {
            "public_leaderboard_consent": getattr(donor, "public_leaderboard_consent", True),
            "live_tracking_consent": getattr(donor, "live_tracking_consent", False),
        }
    }), 200


@donor_bp.route("/api/donor/privacy-settings", methods=["POST"])
@jwt_required()
def update_donor_privacy_settings():
    user, donor = get_current_user_and_donor()
    if not user or not donor:
        return jsonify({"error": "Donor profile not found"}), 404

    data = request.get_json(silent=True) or {}
    if "public_leaderboard_consent" in data:
        donor.public_leaderboard_consent = bool(data["public_leaderboard_consent"])
    if "live_tracking_consent" in data:
        donor.live_tracking_consent = bool(data["live_tracking_consent"])

    db.session.commit()

    return jsonify({
        "message": "Donor privacy settings updated successfully",
        "public_leaderboard_consent": donor.public_leaderboard_consent,
        "live_tracking_consent": donor.live_tracking_consent,
    }), 200
