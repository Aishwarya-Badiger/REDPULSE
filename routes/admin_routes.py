"""
REDPULSE — Comprehensive Admin Module Routes
Provides endpoints for admin dashboard, live stats, RBAC-protected user/donor management,
document reviews, blood request monitoring, donation completion, facility/inventory controls,
notification monitoring, and audit log tracking.
"""

from datetime import datetime, timedelta
from functools import wraps
import json
from flask import Blueprint, request, jsonify, render_template, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from sqlalchemy import func, or_, and_
from sqlalchemy.orm import joinedload

from models import (
    db,
    User,
    Donor,
    BloodRequest,
    DonationHistory,
    DonorDocument,
    DonorNotification,
    AdminAuditLog,
    Hospital,
    BloodBank,
    BloodInventory,
)

from services.ml_insights_service import get_ml_insights

admin_bp = Blueprint("admin_bp", __name__)


# =========================================================
# RBAC: ADMIN REQUIRED DECORATOR
# =========================================================

def admin_required():
    def wrapper(fn):
        @wraps(fn)
        @jwt_required()
        def decorator(*args, **kwargs):
            try:
                user_id = int(get_jwt_identity())
            except (TypeError, ValueError):
                return jsonify({"error": "Invalid authentication token identity"}), 401

            user = db.session.get(User, user_id)
            if not user or user.role != "admin":
                return jsonify({"error": "Access denied: Administrator privileges required"}), 403

            if user.status != "active":
                return jsonify({"error": "Administrator account has been suspended"}), 403

            return fn(*args, **kwargs)
        return decorator
    return wrapper


def log_admin_action(admin_id, action, target_type, target_id, details=None):
    """Helper to record administrative actions into AdminAuditLog."""
    try:
        ip = request.remote_addr or request.headers.get("X-Forwarded-For")
        audit_entry = AdminAuditLog(
            admin_id=admin_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=details,
            ip_address=ip,
        )
        db.session.add(audit_entry)
        db.session.commit()
    except Exception:
        db.session.rollback()


# =========================================================
# ADMIN TEMPLATE VIEWS
# =========================================================

@admin_bp.route("/admin/login", methods=["GET"])
def admin_login_page():
    return render_template("admin_login.html")


@admin_bp.route("/admin/dashboard", methods=["GET"])
def admin_dashboard_page():
    return render_template("admin_dashboard.html")


# =========================================================
# ADMIN OVERVIEW & REAL-TIME STATS
# =========================================================

@admin_bp.route("/api/admin/stats", methods=["GET"])
@admin_required()
def get_admin_stats():
    now = datetime.utcnow()

    total_users = User.query.count()
    total_donors = Donor.query.count()
    verified_donors = Donor.query.filter_by(verification_status="verified").count()
    pending_donors = Donor.query.filter_by(verification_status="pending").count()

    # Active donors availability taking 90-day cooldown into account via indexed SQL queries
    restricted_donors = Donor.query.filter(Donor.next_eligible_date > now).count()
    active_donors = Donor.query.filter(
        Donor.availability_status == "available",
        or_(Donor.next_eligible_date.is_(None), Donor.next_eligible_date <= now)
    ).count()

    active_requests = BloodRequest.query.filter_by(status="pending").count()
    completed_requests = BloodRequest.query.filter_by(status="completed").count()
    cancelled_requests = BloodRequest.query.filter_by(status="cancelled").count()
    matched_requests = BloodRequest.query.filter_by(status="matched").count()

    total_hospitals = Hospital.query.count()
    total_blood_banks = BloodBank.query.count()

    pending_docs = DonorDocument.query.filter(
        DonorDocument.review_status.in_(["pending_review", "needs_human_review"])
    ).count()

    # Blood group distribution
    bg_dist = db.session.query(
        Donor.blood_group, func.count(Donor.id)
    ).group_by(Donor.blood_group).all()
    bg_data = {bg: count for bg, count in bg_dist}

    # Inventory distribution
    inv_dist = db.session.query(
        BloodInventory.blood_group, func.sum(BloodInventory.units)
    ).group_by(BloodInventory.blood_group).all()
    inv_data = {bg: (units or 0) for bg, units in inv_dist}

    # Recent donation activity with eager joinedload to eliminate N+1 queries
    recent_donations = DonationHistory.query.options(
        joinedload(DonationHistory.donor).joinedload(Donor.user)
    ).order_by(
        DonationHistory.donated_at.desc()
    ).limit(5).all()

    recent_donations_list = []
    for d in recent_donations:
        recent_donations_list.append({
            "id": d.id,
            "donor_name": d.donor.user.name if (d.donor and d.donor.user) else "Unknown",
            "blood_group": d.donor.blood_group if d.donor else "N/A",
            "request_id": d.request_id,
            "status": d.status,
            "donated_at": d.donated_at.strftime("%Y-%m-%d %H:%M") if d.donated_at else None,
            "completed_at": d.completed_at.strftime("%Y-%m-%d %H:%M") if d.completed_at else None,
        })

    return jsonify({
        "total_users": total_users,
        "total_donors": total_donors,
        "verified_donors": verified_donors,
        "pending_donors": pending_donors,
        "available_donors": active_donors,
        "restricted_donors": restricted_donors,
        "active_requests": active_requests,
        "matched_requests": matched_requests,
        "completed_requests": completed_requests,
        "cancelled_requests": cancelled_requests,
        "total_hospitals": total_hospitals,
        "total_blood_banks": total_blood_banks,
        "pending_documents": pending_docs,
        "blood_group_distribution": bg_data,
        "inventory_summary": inv_data,
        "recent_donations": recent_donations_list,
    }), 200


# =========================================================
# USER & DONOR MANAGEMENT
# =========================================================

@admin_bp.route("/api/admin/users", methods=["GET"])
@admin_required()
def get_users_list():
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 15, type=int)
    search = request.args.get("search", "").strip()
    role_filter = request.args.get("role", "").strip()
    status_filter = request.args.get("status", "").strip()

    query = User.query.options(joinedload(User.donor))

    if search:
        query = query.filter(
            or_(
                User.name.ilike(f"%{search}%"),
                User.email.ilike(f"%{search}%"),
                User.phone.ilike(f"%{search}%")
            )
        )

    if role_filter:
        query = query.filter(User.role == role_filter)

    if status_filter:
        query = query.filter(User.status == status_filter)

    paginated = query.order_by(User.id.desc()).paginate(page=page, per_page=per_page, error_out=False)

    users_data = []
    for u in paginated.items:
        donor_info = None
        if u.donor:
            u.donor.check_and_update_eligibility()
            donor_info = {
                "donor_id": u.donor.id,
                "blood_group": u.donor.blood_group,
                "age": u.donor.age,
                "location": u.donor.location,
                "availability_status": u.donor.availability_status,
                "verification_status": u.donor.verification_status,
                "is_available": u.donor.is_available,
                "days_until_eligible": u.donor.days_until_eligible,
                "next_eligible_date": u.donor.next_eligible_date.strftime("%Y-%m-%d") if u.donor.next_eligible_date else None,
                "total_donations": u.donor.total_donations or 0,
            }

        users_data.append({
            "id": u.id,
            "name": u.name,
            "email": u.email,
            "phone": u.phone,
            "role": u.role,
            "status": u.status,
            "suspension_reason": u.suspension_reason,
            "created_at": u.created_at.strftime("%Y-%m-%d %H:%M") if u.created_at else None,
            "donor": donor_info,
        })

    return jsonify({
        "users": users_data,
        "total": paginated.total,
        "pages": paginated.pages,
        "current_page": paginated.page,
    }), 200


@admin_bp.route("/api/admin/users/<int:user_id>/status", methods=["POST"])
@admin_required()
def update_user_status(user_id):
    admin_id = int(get_jwt_identity())
    if admin_id == user_id:
        return jsonify({"error": "Administrators cannot suspend their own account"}), 400

    user = db.session.get(User, user_id)
    if not user:
        return jsonify({"error": "User not found"}), 404

    data = request.get_json(silent=True) or {}
    new_status = data.get("status")
    reason = data.get("reason", "").strip()

    if new_status not in ("active", "suspended"):
        return jsonify({"error": "Status must be 'active' or 'suspended'"}), 400

    old_status = user.status
    user.status = new_status
    user.suspension_reason = reason if new_status == "suspended" else None

    db.session.commit()

    log_admin_action(
        admin_id=admin_id,
        action=f"user_{new_status}",
        target_type="user",
        target_id=user.id,
        details=f"Status changed from '{old_status}' to '{new_status}'. Reason: {reason or 'None provided'}",
    )

    return jsonify({
        "message": f"User status successfully updated to {new_status}",
        "user_id": user.id,
        "status": user.status,
    }), 200


@admin_bp.route("/api/admin/donors", methods=["GET"])
@admin_required()
def get_donors_list():
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 15, type=int)
    blood_group = request.args.get("blood_group", "").strip()
    status_filter = request.args.get("verification_status", "").strip()

    query = Donor.query.options(joinedload(Donor.user))

    if blood_group:
        query = query.filter(Donor.blood_group == blood_group)

    if status_filter:
        query = query.filter(Donor.verification_status == status_filter)

    paginated = query.order_by(Donor.id.desc()).paginate(page=page, per_page=per_page, error_out=False)

    donors_data = []
    for d in paginated.items:
        d.check_and_update_eligibility()
        donors_data.append({
            "id": d.id,
            "user_id": d.user_id,
            "name": d.user.name if d.user else "Unknown",
            "email": d.user.email if d.user else "Unknown",
            "phone": d.user.phone if d.user else "Unknown",
            "blood_group": d.blood_group,
            "age": d.age,
            "location": d.location,
            "availability_status": d.availability_status,
            "verification_status": d.verification_status,
            "is_available": d.is_available,
            "days_until_eligible": d.days_until_eligible,
            "next_eligible_date": d.next_eligible_date.strftime("%Y-%m-%d") if d.next_eligible_date else None,
            "last_donation_date": d.last_donation_date.strftime("%Y-%m-%d") if d.last_donation_date else None,
            "total_donations": d.total_donations or 0,
        })

    return jsonify({
        "donors": donors_data,
        "total": paginated.total,
        "pages": paginated.pages,
        "current_page": paginated.page,
    }), 200


@admin_bp.route("/api/admin/donors/<int:donor_id>/availability", methods=["POST"])
@admin_required()
def manual_correct_donor_availability(donor_id):
    """Audited correction of donor availability / 90-day restriction date."""
    admin_id = int(get_jwt_identity())
    donor = db.session.get(Donor, donor_id)
    if not donor:
        return jsonify({"error": "Donor not found"}), 404

    data = request.get_json(silent=True) or {}
    new_avail = data.get("availability_status")
    next_date_str = data.get("next_eligible_date")
    reason = data.get("reason", "").strip()

    if not reason:
        return jsonify({"error": "A valid reason is required for audited availability adjustments."}), 400

    old_details = f"availability={donor.availability_status}, next_eligible={donor.next_eligible_date}"

    if new_avail in ("available", "unavailable"):
        donor.availability_status = new_avail

    if next_date_str is not None:
        if next_date_str == "":
            donor.next_eligible_date = None
        else:
            try:
                donor.next_eligible_date = datetime.strptime(next_date_str, "%Y-%m-%d")
            except ValueError:
                return jsonify({"error": "Invalid date format. Expected YYYY-MM-DD"}), 400

    db.session.commit()

    log_admin_action(
        admin_id=admin_id,
        action="availability_override",
        target_type="donor",
        target_id=donor.id,
        details=f"Audited correction from [{old_details}] to [availability={donor.availability_status}, next_eligible={donor.next_eligible_date}]. Reason: {reason}",
    )

    return jsonify({
        "message": "Donor availability record updated successfully",
        "donor_id": donor.id,
        "availability_status": donor.availability_status,
        "next_eligible_date": donor.next_eligible_date.strftime("%Y-%m-%d") if donor.next_eligible_date else None,
        "is_available": donor.is_available,
    }), 200


# =========================================================
# DOCUMENT REVIEW (IDENTITY & MEDICAL)
# =========================================================

@admin_bp.route("/api/admin/documents", methods=["GET"])
@admin_required()
def get_documents_list():
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 15, type=int)
    status_filter = request.args.get("status", "").strip()
    doc_type_filter = request.args.get("type", "").strip()

    query = DonorDocument.query

    if status_filter:
        query = query.filter(DonorDocument.review_status == status_filter)

    if doc_type_filter:
        query = query.filter(DonorDocument.document_type == doc_type_filter)

    paginated = query.order_by(DonorDocument.id.desc()).paginate(page=page, per_page=per_page, error_out=False)

    docs_data = []
    for doc in paginated.items:
        docs_data.append({
            "id": doc.id,
            "donor_id": doc.donor_id,
            "donor_name": doc.donor.user.name if (doc.donor and doc.donor.user) else "Unknown",
            "donor_blood_group": doc.donor.blood_group if doc.donor else "Unknown",
            "document_type": doc.document_type,
            "document_category": doc.document_category,
            "original_filename": doc.original_filename,
            "file_size": doc.file_size,
            "mime_type": doc.mime_type,
            "review_status": doc.review_status,
            "ai_confidence": doc.ai_confidence,
            "ai_flags": doc.get_ai_flags(),
            "extracted_data": doc.get_extracted_data(),
            "rejection_reason": doc.rejection_reason,
            "created_at": doc.created_at.strftime("%Y-%m-%d %H:%M") if doc.created_at else None,
            "reviewed_at": doc.reviewed_at.strftime("%Y-%m-%d %H:%M") if doc.reviewed_at else None,
            "reviewer_name": doc.reviewer.name if doc.reviewer else None,
        })

    return jsonify({
        "documents": docs_data,
        "total": paginated.total,
        "pages": paginated.pages,
        "current_page": paginated.page,
    }), 200


@admin_bp.route("/api/admin/documents/<int:doc_id>", methods=["GET"])
@admin_required()
def get_document_details(doc_id):
    doc = db.session.get(DonorDocument, doc_id)
    if not doc:
        return jsonify({"error": "Document not found"}), 404

    return jsonify({
        "id": doc.id,
        "donor_id": doc.donor_id,
        "donor_name": doc.donor.user.name if (doc.donor and doc.donor.user) else "Unknown",
        "donor_blood_group": doc.donor.blood_group if doc.donor else "Unknown",
        "document_type": doc.document_type,
        "document_category": doc.document_category,
        "original_filename": doc.original_filename,
        "file_size": doc.file_size,
        "mime_type": doc.mime_type,
        "review_status": doc.review_status,
        "ocr_text": doc.ocr_text,
        "extracted_data": doc.get_extracted_data(),
        "ai_flags": doc.get_ai_flags(),
        "ai_confidence": doc.ai_confidence,
        "rejection_reason": doc.rejection_reason,
        "reviewer_id": doc.reviewer_id,
        "reviewer_name": doc.reviewer.name if doc.reviewer else None,
        "created_at": doc.created_at.strftime("%Y-%m-%d %H:%M") if doc.created_at else None,
        "reviewed_at": doc.reviewed_at.strftime("%Y-%m-%d %H:%M") if doc.reviewed_at else None,
    }), 200


@admin_bp.route("/api/admin/documents/<int:doc_id>/review", methods=["POST"])
@admin_required()
def review_document(doc_id):
    admin_id = int(get_jwt_identity())
    doc = db.session.get(DonorDocument, doc_id)
    if not doc:
        return jsonify({"error": "Document not found"}), 404

    data = request.get_json(silent=True) or {}
    decision = data.get("action")  # 'approved', 'rejected', 'needs_human_review'
    reason = data.get("reason", "").strip()

    if decision not in ("approved", "rejected", "needs_human_review"):
        return jsonify({"error": "Decision must be 'approved', 'rejected', or 'needs_human_review'"}), 400

    if decision == "rejected" and not reason:
        return jsonify({"error": "A rejection reason is mandatory."}), 400

    doc.review_status = decision
    doc.reviewer_id = admin_id
    doc.reviewed_at = datetime.utcnow()
    doc.rejection_reason = reason if decision == "rejected" else None

    # If identity verification approved, update donor verification status
    donor = db.session.get(Donor, doc.donor_id)
    if donor and doc.document_type == "identity":
        if decision == "approved":
            donor.verification_status = "verified"
        elif decision == "rejected":
            donor.verification_status = "rejected"

    db.session.commit()

    log_admin_action(
        admin_id=admin_id,
        action=f"document_{decision}",
        target_type="document",
        target_id=doc.id,
        details=f"Document {doc.id} ({doc.document_type}) reviewed by admin {admin_id}. Decision: {decision}. Notes: {reason or 'Approved'}",
    )

    return jsonify({
        "message": f"Document successfully marked as {decision}",
        "document_id": doc.id,
        "review_status": doc.review_status,
        "donor_verification_status": doc.donor.verification_status,
    }), 200


# =========================================================
# BLOOD REQUESTS & DONATION COMPLETION
# =========================================================

@admin_bp.route("/api/admin/requests", methods=["GET"])
@admin_required()
def get_requests_list():
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 15, type=int)
    status_filter = request.args.get("status", "").strip()
    blood_group = request.args.get("blood_group", "").strip()
    priority = request.args.get("priority", "").strip()

    query = BloodRequest.query

    if status_filter:
        query = query.filter(BloodRequest.status == status_filter)

    if blood_group:
        query = query.filter(BloodRequest.blood_group == blood_group)

    if priority:
        query = query.filter(BloodRequest.priority == priority)

    paginated = query.order_by(BloodRequest.id.desc()).paginate(page=page, per_page=per_page, error_out=False)

    requests_data = []
    for r in paginated.items:
        # Find accepted/completed donation history if present
        donation = DonationHistory.query.filter_by(request_id=r.id).filter(
            DonationHistory.status.in_(["accepted", "completed"])
        ).first()

        donor_summary = None
        if donation and donation.donor and donation.donor.user:
            donor_summary = {
                "donor_id": donation.donor.id,
                "donor_name": donation.donor.user.name,
                "donor_phone": donation.donor.user.phone,
                "blood_group": donation.donor.blood_group,
                "donation_status": donation.status,
                "history_id": donation.id,
            }

        requests_data.append({
            "id": r.id,
            "requester_id": r.user_id,
            "requester_name": r.requester.name if r.requester else "Unknown",
            "requester_email": r.requester.email if r.requester else "Unknown",
            "blood_group": r.blood_group,
            "units": r.units,
            "location": r.location,
            "priority": r.priority,
            "status": r.status,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else None,
            "completed_at": r.completed_at.strftime("%Y-%m-%d %H:%M") if r.completed_at else None,
            "matched_donor": donor_summary,
        })

    return jsonify({
        "requests": requests_data,
        "total": paginated.total,
        "pages": paginated.pages,
        "current_page": paginated.page,
    }), 200


@admin_bp.route("/api/admin/requests/<int:request_id>/status", methods=["POST"])
@admin_required()
def update_request_status(request_id):
    admin_id = int(get_jwt_identity())
    req_obj = db.session.get(BloodRequest, request_id)
    if not req_obj:
        return jsonify({"error": "Blood request not found"}), 404

    data = request.get_json(silent=True) or {}
    new_status = data.get("status")
    reason = data.get("reason", "").strip()

    if new_status not in ("cancelled", "completed", "pending"):
        return jsonify({"error": "Status must be 'cancelled', 'completed', or 'pending'"}), 400

    old_status = req_obj.status
    req_obj.status = new_status

    if new_status == "cancelled":
        req_obj.cancelled_at = datetime.utcnow()
        req_obj.cancellation_reason = reason
        # If donor was matched, restore their availability safely
        donations = DonationHistory.query.filter_by(request_id=req_obj.id, status="accepted").all()
        for dh in donations:
            dh.status = "cancelled"
            if dh.donor:
                dh.donor.availability_status = "available"

    db.session.commit()

    log_admin_action(
        admin_id=admin_id,
        action="request_status_change",
        target_type="request",
        target_id=req_obj.id,
        details=f"Request status changed from '{old_status}' to '{new_status}'. Reason: {reason or 'None provided'}",
    )

    return jsonify({
        "message": f"Request status updated to {new_status}",
        "request_id": req_obj.id,
        "status": req_obj.status,
    }), 200


@admin_bp.route("/api/admin/donations/<int:history_id>/complete", methods=["POST"])
@admin_required()
def confirm_donation_completion(history_id):
    """
    CONFIRM DONATION COMPLETION (90-DAY RESTRICTION ENFORCEMENT)
    Starts the 90-day cooldown period ONLY upon confirmed completion.
    Prevents duplicate completion actions.
    """
    admin_id = int(get_jwt_identity())
    data = request.get_json(silent=True) or {}
    notes = data.get("notes", "").strip()
    units_donated = int(data.get("units_donated", 1))

    from services.cooldown_service import CooldownService
    try:
        result = CooldownService.confirm_donation_completion(
            history_id=history_id,
            authorized_user_id=admin_id,
            notes=notes,
            units_donated=units_donated,
        )
    except ValueError as val_err:
        msg = str(val_err)
        status_code = 404 if "not found" in msg.lower() else 400
        return jsonify({"error": msg}), status_code
    except PermissionError as perm_err:
        return jsonify({"error": str(perm_err)}), 403

    log_admin_action(
        admin_id=admin_id,
        action="donation_complete",
        target_type="donation",
        target_id=history_id,
        details=(
            f"Donation #{history_id} marked as completed for Donor #{result['donor_id']}. "
            f"90-day restriction active until {result['next_eligible_date']}."
        ),
    )

    return jsonify({
        "message": "Donation successfully confirmed as completed. 90-day rest period is now active.",
        "history_id": history_id,
        "donor_id": result["donor_id"],
        "next_eligible_date": result["next_eligible_date"],
        "status": "completed",
    }), 200


# =========================================================
# FACILITIES & INVENTORY MANAGEMENT
# =========================================================

@admin_bp.route("/api/admin/facilities", methods=["GET"])
@admin_required()
def get_facilities():
    hospitals = Hospital.query.all()
    blood_banks = BloodBank.query.all()

    hospitals_list = [{
        "id": h.id,
        "name": h.name,
        "location": h.location,
        "latitude": h.latitude,
        "longitude": h.longitude,
        "contact": h.contact,
        "status": h.status,
    } for h in hospitals]

    blood_banks_list = []
    for b in blood_banks:
        invs = BloodInventory.query.filter_by(blood_bank_id=b.id).all()
        inv_dict = {inv.blood_group: inv.units for inv in invs}
        blood_banks_list.append({
            "id": b.id,
            "name": b.name,
            "location": b.location,
            "latitude": b.latitude,
            "longitude": b.longitude,
            "contact": b.contact,
            "status": b.status,
            "inventory": inv_dict,
        })

    return jsonify({
        "hospitals": hospitals_list,
        "blood_banks": blood_banks_list,
    }), 200


@admin_bp.route("/api/admin/facilities/hospital", methods=["POST"])
@admin_required()
def add_hospital():
    admin_id = int(get_jwt_identity())
    data = request.get_json(silent=True) or {}
    name = data.get("name")
    location = data.get("location")
    contact = data.get("contact")
    lat = data.get("latitude")
    lng = data.get("longitude")

    if not name or not location:
        return jsonify({"error": "Hospital name and location are required."}), 400

    hospital = Hospital(
        name=name.strip(),
        location=location.strip(),
        contact=contact.strip() if contact else None,
        latitude=float(lat) if lat is not None else None,
        longitude=float(lng) if lng is not None else None,
        status="active",
    )
    db.session.add(hospital)
    db.session.commit()

    log_admin_action(
        admin_id=admin_id,
        action="hospital_create",
        target_type="hospital",
        target_id=hospital.id,
        details=f"Hospital '{hospital.name}' added at {hospital.location}.",
    )

    return jsonify({"message": "Hospital added successfully", "id": hospital.id}), 201


@admin_bp.route("/api/admin/facilities/blood-bank", methods=["POST"])
@admin_required()
def add_blood_bank():
    admin_id = int(get_jwt_identity())
    data = request.get_json(silent=True) or {}
    name = data.get("name")
    location = data.get("location")
    contact = data.get("contact")
    lat = data.get("latitude")
    lng = data.get("longitude")

    if not name or not location:
        return jsonify({"error": "Blood bank name and location are required."}), 400

    bb = BloodBank(
        name=name.strip(),
        location=location.strip(),
        contact=contact.strip() if contact else None,
        latitude=float(lat) if lat is not None else None,
        longitude=float(lng) if lng is not None else None,
        status="active",
    )
    db.session.add(bb)
    db.session.flush()

    # Initialize empty inventory slots
    groups = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
    for g in groups:
        db.session.add(BloodInventory(blood_bank_id=bb.id, blood_group=g, units=0))

    db.session.commit()

    log_admin_action(
        admin_id=admin_id,
        action="blood_bank_create",
        target_type="blood_bank",
        target_id=bb.id,
        details=f"Blood Bank '{bb.name}' added at {bb.location} with 8 inventory slots.",
    )

    return jsonify({"message": "Blood bank registered successfully", "id": bb.id}), 201


@admin_bp.route("/api/admin/inventory/update", methods=["POST"])
@admin_required()
def update_inventory_units():
    admin_id = int(get_jwt_identity())
    data = request.get_json(silent=True) or {}
    bank_id = data.get("blood_bank_id")
    bg = data.get("blood_group")
    units = data.get("units")
    operation = data.get("operation", "set")  # 'set', 'add', 'subtract'

    if bank_id is None or not bg or units is None:
        return jsonify({"error": "blood_bank_id, blood_group, and units are required"}), 400

    try:
        units = int(units)
    except ValueError:
        return jsonify({"error": "Units must be an integer"}), 400

    inv = BloodInventory.query.filter_by(blood_bank_id=bank_id, blood_group=bg).first()
    if not inv:
        inv = BloodInventory(blood_bank_id=bank_id, blood_group=bg, units=0)
        db.session.add(inv)

    old_units = inv.units or 0
    if operation == "add":
        new_units = old_units + units
    elif operation == "subtract":
        new_units = old_units - units
    else:
        new_units = units

    if new_units < 0:
        return jsonify({"error": f"Operation would result in negative inventory ({new_units})."}), 400

    inv.units = new_units
    db.session.commit()

    log_admin_action(
        admin_id=admin_id,
        action="inventory_update",
        target_type="blood_bank",
        target_id=bank_id,
        details=f"Inventory for {bg} adjusted from {old_units} to {new_units} (Operation: {operation}).",
    )

    return jsonify({
        "message": f"Inventory updated: {bg} now has {new_units} units",
        "blood_bank_id": bank_id,
        "blood_group": bg,
        "units": new_units,
    }), 200


# =========================================================
# NOTIFICATION MONITORING & SYSTEM LOGS
# =========================================================

@admin_bp.route("/api/admin/notifications", methods=["GET"])
@admin_required()
def get_notifications_log():
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 20, type=int)
    status_filter = request.args.get("status", "").strip()

    query = DonorNotification.query

    if status_filter:
        query = query.filter(DonorNotification.delivery_status == status_filter)

    paginated = query.order_by(DonorNotification.sent_at.desc()).paginate(page=page, per_page=per_page, error_out=False)

    notif_data = []
    for n in paginated.items:
        notif_data.append({
            "id": n.id,
            "donor_id": n.donor_id,
            "donor_name": n.donor.user.name if (n.donor and n.donor.user) else "Unknown",
            "request_id": n.request_id,
            "request_blood_group": n.blood_request.blood_group if n.blood_request else "N/A",
            "notification_type": n.notification_type,
            "delivery_status": n.delivery_status,
            "distance_km": n.distance_km,
            "acceptance_probability": n.acceptance_probability,
            "sent_at": n.sent_at.strftime("%Y-%m-%d %H:%M:%S") if n.sent_at else None,
            "error_message": n.error_message,
        })

    return jsonify({
        "notifications": notif_data,
        "total": paginated.total,
        "pages": paginated.pages,
        "current_page": paginated.page,
    }), 200


# =========================================================
# AUDIT LOGS VIEWER
# =========================================================

@admin_bp.route("/api/admin/audit-logs", methods=["GET"])
@admin_required()
def get_audit_logs():
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 25, type=int)
    action_filter = request.args.get("action", "").strip()
    target_filter = request.args.get("target_type", "").strip()

    query = AdminAuditLog.query

    if action_filter:
        query = query.filter(AdminAuditLog.action == action_filter)

    if target_filter:
        query = query.filter(AdminAuditLog.target_type == target_filter)

    paginated = query.order_by(AdminAuditLog.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)

    logs_data = []
    for log in paginated.items:
        logs_data.append({
            "id": log.id,
            "admin_name": log.admin.name if log.admin else "System",
            "admin_email": log.admin.email if log.admin else "system",
            "action": log.action,
            "target_type": log.target_type,
            "target_id": log.target_id,
            "details": log.details,
            "ip_address": log.ip_address,
            "created_at": log.created_at.strftime("%Y-%m-%d %H:%M:%S") if log.created_at else None,
        })

    return jsonify({
        "audit_logs": logs_data,
        "total": paginated.total,
        "pages": paginated.pages,
        "current_page": paginated.page,
    }), 200


# =========================================================
# ML INSIGHTS ? ADMIN DECISION SUPPORT
# =========================================================

@admin_bp.route("/api/admin/ml-insights", methods=["GET"])
@admin_required()
def get_admin_ml_insights():
    try:
        return jsonify(get_ml_insights()), 200
    except Exception:
        current_app.logger.exception("Failed to generate admin ML insights")
        return jsonify({
            "error": "Unable to generate ML insights. Check application logs."
        }), 500
