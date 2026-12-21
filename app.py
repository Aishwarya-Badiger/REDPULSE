from datetime import datetime
import math
import os

from dotenv import load_dotenv

# Load environment variables BEFORE importing Config or notification services
load_dotenv()

from flask import Flask, request, jsonify, render_template
from config import Config

from models import (
    db,
    User,
    Donor,
    BloodRequest,
    BloodBank,
    BloodInventory,
    Hospital,
    DonationHistory,
    BloodCamp,
    RequestEscalation,
)

from flask_bcrypt import Bcrypt
from flask_jwt_extended import (
    JWTManager,
    create_access_token,
    jwt_required,
    get_jwt_identity,
)

from flask_socketio import SocketIO
from sqlalchemy import text, func

from services.emergency_service import EmergencyService
from services.map_services import get_route
from services.cloud_service import CloudService
from services.allocation_service import AllocationService
from services.cloud_ai_service import CloudAIService
from services.notification_service import NotificationService
from services.notification_services import notify_donor
from services.call_service import call_donor
from services.mfa_service import MFAService


from ml.donor_prediction import predict_acceptance
from ml.predict_demand import predict_demand

from utils.blood_compatibility import get_compatible_donors, COMPATIBILITY
from utils.distance import calculate_distance

from routes.emergency_routes import emergency_bp
from routes.inventory_routes import inventory_bp
from routes.blood_bank_routes import blood_bank_bp
from routes.hospital_routes import hospital_bp
from routes.admin_routes import admin_bp
from routes.donor_routes import donor_bp
from routes.blood_request_routes import blood_request_bp
from routes.chatbot_routes import chatbot_bp
from services.matching_services import MatchingService

from socket_events import register_socket_events
from flask import render_template


# =========================================================
# APP INITIALIZATION
# =========================================================

app = Flask(__name__)
print("TEMPLATE FOLDER:", app.template_folder)
print("APP ROOT:", app.root_path)
app.config.from_object(Config)

db.init_app(app)
bcrypt = Bcrypt(app)
jwt = JWTManager(app)

@jwt.unauthorized_loader
def handle_missing_token(reason):
    return jsonify({
        "error": "Authentication token is missing"
    }), 401


@jwt.invalid_token_loader
def handle_invalid_token(reason):
    return jsonify({
        "error": "Authentication token is invalid"
    }), 401


@jwt.expired_token_loader
def handle_expired_token(jwt_header, jwt_payload):
    return jsonify({
        "error": "Authentication token has expired. Please log in again."
    }), 401

socketio = SocketIO(
    app,
    cors_allowed_origins="*",
    async_mode="threading",
)

from services.socket_service import init_socket

init_socket(socketio)
register_socket_events(socketio)

app.register_blueprint(blood_bank_bp)
app.register_blueprint(hospital_bp)
app.register_blueprint(inventory_bp)
app.register_blueprint(emergency_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(donor_bp)
app.register_blueprint(blood_request_bp)
app.register_blueprint(chatbot_bp)


# =========================================================
# DATABASE INITIALIZATION
# =========================================================

with app.app_context():
    with db.engine.connect() as connection:
        connection.execute(text("SELECT 1"))

    db.create_all()


# =========================================================
# HELPER FUNCTIONS
# =========================================================

def get_current_user_id():
    """Return the authenticated user's database ID."""
    try:
        return int(get_jwt_identity())
    except (TypeError, ValueError):
        return None


def get_request_payload():
    """Read JSON request data safely."""
    return request.get_json(silent=True) or {}


# =========================================================
# HOME
# =========================================================

@app.route("/", methods=["GET"])
def home():
    try:
        total_donors = Donor.query.count()
        total_requests = BloodRequest.query.count()
        fulfilled_requests = BloodRequest.query.filter_by(status="completed").count()
        active_requests = BloodRequest.query.filter_by(status="pending").count()
        total_hospitals = Hospital.query.count()
        total_blood_banks = BloodBank.query.count()
    except Exception:
        total_donors = 0
        total_requests = 0
        fulfilled_requests = 0
        active_requests = 0
        total_hospitals = 0
        total_blood_banks = 0

    stats = {
        "total_donors": total_donors,
        "total_requests": total_requests,
        "fulfilled_requests": fulfilled_requests,
        "active_requests": active_requests,
        "total_hospitals": total_hospitals,
        "total_blood_banks": total_blood_banks,
    }
    return render_template("index.html", stats=stats)


@app.route("/api/public/stats", methods=["GET"])
def public_stats():
    """Live public statistics from the database for dynamic counter animation."""
    try:
        total_donors = Donor.query.count()
        total_requests = BloodRequest.query.count()
        fulfilled_requests = BloodRequest.query.filter_by(status="completed").count()
        active_requests = BloodRequest.query.filter_by(status="pending").count()
        total_hospitals = Hospital.query.count()
        total_blood_banks = BloodBank.query.count()
    except Exception:
        total_donors = 0
        total_requests = 0
        fulfilled_requests = 0
        active_requests = 0
        total_hospitals = 0
        total_blood_banks = 0

    return jsonify({
        "total_donors": total_donors,
        "total_requests": total_requests,
        "fulfilled_requests": fulfilled_requests,
        "active_requests": active_requests,
        "total_hospitals": total_hospitals,
        "total_blood_banks": total_blood_banks,
    }), 200


@app.route("/login-page", methods=["GET"])
def login_page():
    return render_template("login.html")


@app.route("/register-page", methods=["GET"])
def register_page():
    return render_template("register.html")


# =========================================================
# REGISTER
# =========================================================

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return render_template("register.html")

    data = get_request_payload()

    name = str(data.get("name") or "").strip()
    email = str(data.get("email") or "").strip().lower()
    password = data.get("password")
    role = str(data.get("role") or "").strip().lower()
    phone = str(data.get("phone") or "").strip()

    if not all([name, email, password, role]):
        return jsonify({
            "error": "Name, email, password and role are required"
        }), 400

    if role == "admin":
        return jsonify({
            "error": "Administrator accounts cannot be registered publicly."
        }), 403

    allowed_roles = ["donor", "user", "hospital", "blood_bank"]

    if role not in allowed_roles:
        return jsonify({"error": "Invalid role selected"}), 400

    if len(str(password)) < 6:
        return jsonify({
            "error": "Password must be at least 6 characters"
        }), 400

    if User.query.filter(User.email == email).first():
        return jsonify({"error": "Email already registered"}), 409

    profile_data = {}

    if role == "donor":
        blood_group = str(data.get("blood_group") or "").strip().upper()

        try:
            age = int(data.get("age"))
        except (TypeError, ValueError):
            return jsonify({"error": "Please enter a valid donor age"}), 400

        country = str(data.get("country") or "").strip()
        state = str(data.get("state") or "").strip()
        district = str(data.get("district") or "").strip()
        city = str(data.get("city") or "").strip()

        if not blood_group:
            return jsonify({"error": "Blood group is required"}), 400

        if age < 18 or age > 65:
            return jsonify({
                "error": "Donor age must be between 18 and 65"
            }), 400

        if not all([country, state, district, city]):
            return jsonify({
                "error": "Donor country, state, district and city are required"
            }), 400

        try:
            latitude = float(data.get("latitude"))
            longitude = float(data.get("longitude"))
        except (TypeError, ValueError):
            return jsonify({
                "error": "Valid GPS coordinates are required for donor registration"
            }), 400

        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return jsonify({"error": "Invalid GPS coordinates"}), 400

        profile_data = {
            "blood_group": blood_group,
            "age": age,
            "country": country,
            "state": state,
            "district": district,
            "city": city,
            "location": ", ".join([city, district, state, country]),
            "latitude": latitude,
            "longitude": longitude,
        }

    elif role in ("hospital", "blood_bank"):
        facility_name = str(data.get("facility_name") or "").strip()
        facility_contact = str(data.get("facility_contact") or "").strip()
        contact_digits = "".join(
            character for character in facility_contact
            if character.isdigit()
        )

        # Normalize Indian phone prefixes before validating.
        if len(contact_digits) == 12 and contact_digits.startswith("91"):
            contact_digits = contact_digits[2:]
        elif len(contact_digits) == 11 and contact_digits.startswith("0"):
            contact_digits = contact_digits[1:]

        country = str(data.get("country") or "").strip()
        state = str(data.get("state") or "").strip()
        district = str(data.get("district") or "").strip()
        city = str(data.get("city") or "").strip()

        if not facility_name:
            return jsonify({"error": "Facility name is required"}), 400

        if len(contact_digits) != 10:
            return jsonify({
                "error": "A valid 10-digit facility contact number is required"
            }), 400

        if not all([country, state, district, city]):
            return jsonify({
                "error": "Facility country, state, district and city are required"
            }), 400

        # Prefer the selected facility's exact coordinates.
        # Fall back to city coordinates for manually entered facilities.
        latitude = None
        longitude = None

        supplied_latitude = data.get("facility_latitude")
        supplied_longitude = data.get("facility_longitude")

        if supplied_latitude not in (None, "") or supplied_longitude not in (None, ""):
            try:
                latitude = float(supplied_latitude)
                longitude = float(supplied_longitude)
            except (TypeError, ValueError):
                return jsonify({
                    "error": "Invalid facility coordinates"
                }), 400

            if not (
                -90 <= latitude <= 90 and
                -180 <= longitude <= 180
            ):
                return jsonify({
                    "error": "Facility coordinates are outside valid ranges"
                }), 400

        if latitude is None or longitude is None:
            latitude = None
            longitude = None

            try:
                from services.location_service import LocationService

                coordinates = LocationService.get_city_coordinates(
                    city, state, district, country
                )

                if coordinates:
                    latitude = coordinates.get("lat")
                    longitude = coordinates.get("lng")

            except Exception as location_error:
                app.logger.warning(
                    "Facility coordinate lookup failed: %s",
                    location_error
                )

        city_location = ", ".join([city, district, state, country])
        facility_location = str(
            data.get("facility_location") or ""
        ).strip() or city_location

        profile_data = {
            "name": facility_name,
            "contact": "+91 " + contact_digits,
            "country": country,
            "state": state,
            "district": district,
            "city": city,
            "location": facility_location,
            "latitude": latitude,
            "longitude": longitude,
        }

    try:
        hashed_password = bcrypt.generate_password_hash(
            password
        ).decode("utf-8")

        user = User(
            name=name,
            email=email,
            password=hashed_password,
            role=role,
            phone=phone or None,
        )

        db.session.add(user)
        db.session.flush()

        if role == "donor":
            donor = Donor(
                user_id=user.id,
                blood_group=profile_data["blood_group"],
                age=profile_data["age"],
                country=profile_data["country"],
                state=profile_data["state"],
                district=profile_data["district"],
                city=profile_data["city"],
                location=profile_data["location"],
                latitude=profile_data["latitude"],
                longitude=profile_data["longitude"],
                availability_status="available",
                verification_status="pending",
            )
            db.session.add(donor)

        elif role == "hospital":
            hospital = Hospital(
                user_id=user.id,
                **profile_data
            )
            db.session.add(hospital)

        elif role == "blood_bank":
            blood_bank = BloodBank(
                user_id=user.id,
                **profile_data
            )
            db.session.add(blood_bank)

        db.session.commit()

        return jsonify({
            "message": "User registered",
            "user_id": user.id
        }), 201

    except Exception:
        db.session.rollback()
        app.logger.exception("Registration failed")
        return jsonify({
            "error": "Could not register user"
        }), 500


# =========================================================
# LOGIN
# =========================================================
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")

    data = request.get_json(silent=True) or {}

    email = data.get("email")
    password = data.get("password")

    if not email or not password:
        return jsonify({
            "error": "Email and password are required"
        }), 400

    clean_email = str(email).strip().lower()

    user = User.query.filter(
        func.lower(User.email) == clean_email
    ).first()

    if not user or not bcrypt.check_password_hash(
        user.password, password
    ):
        return jsonify({"error": "Invalid credentials"}), 401

    if user.status == "suspended":
        return jsonify({
            "error": (
                "Account suspended: "
                f"{user.suspension_reason or 'Please contact administrator.'}"
            )
        }), 403

    try:
        clean_role = str(user.role).strip().lower()

        token = create_access_token(
            identity=str(user.id),
            additional_claims={"role": clean_role}
        )

        return jsonify({
            "message": "Login successful",
            "access_token": token,
            "token": token,
            "user_id": user.id,
            "role": clean_role
        }), 200

    except Exception:
        db.session.rollback()
        app.logger.exception("JWT token generation failed")

        return jsonify({
            "error": "Unable to generate authentication token"
        }), 500
# =========================================================
# MULTI-FACTOR AUTHENTICATION (MFA) API
# =========================================================

@app.route("/api/auth/mfa/enroll", methods=["POST"])
@jwt_required()
def mfa_enroll():
    """Generates a new TOTP secret and recovery codes for enrollment."""
    user_id = get_current_user_id()
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({"error": "User not found"}), 404

    secret = MFAService.generate_secret()
    totp_uri = MFAService.get_totp_uri(secret, user.email)
    plain_codes, hashed_codes = MFAService.generate_recovery_codes()

    # Temporarily store secret (unconfirmed until verify-enrollment)
    user.mfa_secret = secret
    import json
    user.mfa_recovery_codes = json.dumps(hashed_codes)
    db.session.commit()

    return jsonify({
        "secret": secret,
        "totp_uri": totp_uri,
        "recovery_codes": plain_codes,
        "instructions": "Add the secret or scan the URI into your authenticator app, then verify with a 6-digit code."
    }), 200


@app.route("/api/auth/mfa/verify-enrollment", methods=["POST"])
@jwt_required()
def mfa_verify_enrollment():
    """Confirms enrollment with a valid TOTP code to activate MFA."""
    user_id = get_current_user_id()
    user = db.session.get(User, user_id)
    if not user or not user.mfa_secret:
        return jsonify({"error": "MFA enrollment not initiated"}), 400

    data = request.get_json() or {}
    code = (data.get("code") or "").strip()

    if not MFAService.verify_totp(user.mfa_secret, code):
        return jsonify({"error": "Invalid verification code. Please check your authenticator clock."}), 400

    user.mfa_enabled = True
    user.mfa_failed_attempts = 0
    user.mfa_locked_until = None
    db.session.commit()

    return jsonify({"message": "Two-factor authentication successfully enabled on your account."}), 200


@app.route("/api/auth/mfa/status", methods=["GET"])
@jwt_required()
def mfa_status():
    """Returns current user's MFA status."""
    user_id = get_current_user_id()
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({"error": "User not found"}), 404

    return jsonify({
        "mfa_enabled": bool(user.mfa_enabled),
        "role": user.role
    }), 200


@app.route("/api/auth/mfa/disable", methods=["POST"])
@jwt_required()
def mfa_disable():
    """Disables MFA after verifying current password."""
    user_id = get_current_user_id()
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({"error": "User not found"}), 404

    data = request.get_json() or {}
    password = data.get("password")
    if not password or not bcrypt.check_password_hash(user.password, password):
        return jsonify({"error": "Current password is required to disable MFA"}), 401

    user.mfa_enabled = False
    user.mfa_secret = None
    user.mfa_recovery_codes = None
    user.mfa_failed_attempts = 0
    user.mfa_locked_until = None
    db.session.commit()

    return jsonify({"message": "Two-factor authentication disabled successfully."}), 200


# =========================================================
# CURRENT DONOR PROFILE
# =========================================================

@app.route("/my-donor", methods=["GET"])
@jwt_required()
def get_my_donor():
    user_id = get_current_user_id()

    if user_id is None:
        return jsonify({"error": "Invalid user identity"}), 401

    user = db.session.get(User, user_id)

    if user is None:
        return jsonify({"error": "User not found"}), 404

    if user.role != "donor":
        return jsonify({"error": "Donor account required"}), 403

    donor = Donor.query.filter_by(user_id=user_id).first()

    if donor is None:
        return jsonify({
            "error": "Donor profile not found. Please complete donor registration."
        }), 404

    # Check and lazily restore eligibility if 90-day cooldown has passed
    donor.check_and_update_eligibility()
    db.session.commit()

    cooldown = donor.cooldown_status

    return jsonify({
        "user_id": user.id,
        "donor_id": donor.id,
        "name": user.name,
        "email": user.email,
        "phone": user.phone or "",
        "blood_group": donor.blood_group,
        "age": donor.age,
        "location": donor.location,
        "availability_status": donor.availability_status,
        "is_available": donor.is_available,
        "days_until_eligible": donor.days_until_eligible,
        "next_eligible_date": donor.next_eligible_date.strftime("%Y-%m-%d") if donor.next_eligible_date else None,
        "last_donation_date": donor.last_donation_date.strftime("%Y-%m-%d") if donor.last_donation_date else None,
        "verification_status": donor.verification_status,
        "total_donations": donor.total_donations or 0,
        "cooldown": cooldown,
    }), 200


# =========================================================
# ADD DONOR
# =========================================================

@app.route("/donor", methods=["POST"])
@jwt_required()
def add_donor():
    data = get_request_payload()
    current_user_id = get_current_user_id()

    if current_user_id is None:
        return jsonify({"error": "Invalid user identity"}), 401

    user = db.session.get(User, current_user_id)

    if user is None:
        return jsonify({"error": "User not found"}), 404

    # A donor can only create a profile for their own account.
    if user.role != "donor":
        return jsonify({"error": "Donor account required"}), 403

    required_fields = ["blood_group", "age", "location"]

    if any(data.get(field) is None for field in required_fields):
        return jsonify({
            "error": "Blood group, age and location are required"
        }), 400

    existing_donor = Donor.query.filter_by(
        user_id=current_user_id
    ).first()

    if existing_donor:
        return jsonify({"error": "Donor profile already exists"}), 409

    try:
        donor = Donor(
            user_id=current_user_id,
            blood_group=data["blood_group"],
            age=data["age"],
            location=data["location"],
            latitude=data.get("latitude"),
            longitude=data.get("longitude"),
            availability_status=data.get(
                "availability_status", "available"
            ),
        )

        db.session.add(donor)
        db.session.commit()

    except Exception:
        db.session.rollback()
        app.logger.exception("Could not add donor")
        return jsonify({"error": "Could not add donor"}), 500

    return jsonify({"message": "Donor added"}), 201


# =========================================================
# GET DONORS
# =========================================================

@app.route("/donors", methods=["GET"])
def get_donors():
    try:
        donors = Donor.query.all()

        return jsonify([
            {
                "id": donor.id,
                "blood_group": donor.blood_group,
                "location": donor.location,
            }
            for donor in donors
        ]), 200

    except Exception:
        app.logger.exception("Could not retrieve donors")
        return jsonify({"error": "Could not retrieve donors"}), 500
# =========================================================
# CREATE BLOOD REQUEST + SMS + VOICE NOTIFICATIONS
# =========================================================

@app.route("/request-blood", methods=["POST"])
@jwt_required()
def request_blood():

    data = get_request_payload()
    current_user_id = get_current_user_id()

    if current_user_id is None:
        return jsonify({"error": "Invalid user identity"}), 401

    user = db.session.get(User, current_user_id)

    if user is None:
        return jsonify({"error": "User not found"}), 404

    blood_group = data.get("blood_group")
    units = data.get("units")
    location = data.get("location")

    if not blood_group or units is None:
        return jsonify({
            "error": "Blood group and units are required"
        }), 400

    clean_bg = str(blood_group).strip().upper()

    if clean_bg not in COMPATIBILITY:
        return jsonify({
            "error": f"Invalid blood group '{clean_bg}'"
        }), 400

    try:
        units = int(units)
    except (TypeError, ValueError):
        return jsonify({
            "error": "Units must be an integer"
        }), 400

    if units <= 0 or units > 20:
        return jsonify({
            "error": "Units must be between 1 and 20"
        }), 400

    # -----------------------------------------------------
    # LOCATION DETAILS
    # -----------------------------------------------------

    country = str(data.get("country") or "India").strip()
    state = str(data.get("state") or "").strip() or None
    city = str(data.get("city") or "").strip() or None
    district = str(data.get("district") or "").strip() or None

    patient_name = str(
        data.get("patient_name") or ""
    ).strip() or None

    hospital_name = str(
        data.get("hospital_name") or data.get("hospital") or ""
    ).strip() or None

    hospital_id = data.get("hospital_id")

    try:
        hospital_id = int(hospital_id) if hospital_id else None
    except (TypeError, ValueError):
        hospital_id = None

    contact_name = str(
        data.get("contact_name") or user.name
    ).strip()

    contact_phone = str(
        data.get("contact_phone") or user.phone or ""
    ).strip() or None

    notes = str(data.get("notes") or "").strip() or None

    # -----------------------------------------------------
    # REQUIRED DATE
    # -----------------------------------------------------

    required_by = None

    if data.get("required_by") or data.get("required_date"):

        req_date_str = str(
            data.get("required_by") or data.get("required_date")
        ).strip()

        try:
            if "T" in req_date_str:
                required_by = datetime.fromisoformat(
                    req_date_str.replace("Z", "+00:00")
                )
            else:
                required_by = datetime.strptime(
                    req_date_str[:10],
                    "%Y-%m-%d"
                )

        except (TypeError, ValueError):
            return jsonify({
                "error": "Invalid required date format"
            }), 400

    # -----------------------------------------------------
    # LOCATION FALLBACK
    # -----------------------------------------------------

    clean_location = str(
        location or f"{city or ''}, {district or state or country}"
    ).strip()

    if not clean_location:
        clean_location = "City Center"

    latitude = data.get("latitude")
    longitude = data.get("longitude")

    try:
        if latitude is not None:
            latitude = float(latitude)

        if longitude is not None:
            longitude = float(longitude)

    except (TypeError, ValueError):
        return jsonify({
            "error": "Latitude and longitude must be numeric"
        }), 400

    # Resolve missing coordinates
    if latitude is None or longitude is None:

        from services.location_service import LocationService

        coords = LocationService.get_city_coordinates(
            country,
            state,
            city
        )

        if coords:
            latitude, longitude, dist_auto = coords

            if not district:
                district = dist_auto

    if latitude is not None and not (-90 <= latitude <= 90):
        return jsonify({"error": "Invalid latitude"}), 400

    if longitude is not None and not (-180 <= longitude <= 180):
        return jsonify({"error": "Invalid longitude"}), 400

    # -----------------------------------------------------
    # CREATE BLOOD REQUEST
    # -----------------------------------------------------

    req = BloodRequest(
        user_id=current_user_id,
        patient_name=patient_name,
        blood_group=clean_bg,
        units=units,
        location=clean_location,
        country=country,
        state=state,
        city=city,
        district=district,
        hospital_id=hospital_id,
        hospital_name=hospital_name,
        required_by=required_by,
        contact_name=contact_name,
        contact_phone=contact_phone,
        notes=notes,
        latitude=latitude,
        longitude=longitude,
        priority=data.get("priority", "normal"),
        search_stage="city",
        search_radius_km=20.0,
    )

    # Save request before sending notifications
    try:
        db.session.add(req)
        db.session.commit()

    except Exception:
        db.session.rollback()
        app.logger.exception("Could not create blood request")

        return jsonify({
            "error": "Could not create blood request"
        }), 500

    # -----------------------------------------------------
    # EMIT REAL-TIME REQUEST EVENT
    # -----------------------------------------------------

    try:
        socketio.emit("new_request", {
            "request_id": req.id,
            "patient_name": req.patient_name,
            "blood_group": req.blood_group,
            "location": req.location,
            "city": req.city,
            "district": req.district,
            "priority": req.priority,
            "units": req.units,
            "required_by": (
                req.required_by.strftime("%Y-%m-%d %H:%M")
                if req.required_by else None
            ),
        })

    except Exception:
        app.logger.exception(
            "Could not emit new_request event"
        )

    # -----------------------------------------------------
    # MATCH DONORS AND SEND NOTIFICATIONS
    # STRICT 25 KM GPS DISTANCE LIMIT
    # -----------------------------------------------------

    MAX_NOTIFICATION_DISTANCE_KM = 25.0

    notified = []
    hierarchical_res = {}

    try:

        hierarchical_res = (
            MatchingService.find_matching_donors_hierarchical(req)
        )

        matches = hierarchical_res.get("matches", [])

        from services.cooldown_service import CooldownService

        for m in matches:

            donor = m.get("donor")
            dist = m.get("distance_km")
            prob = m.get("acceptance_probability", 0)

            try:

                # Skip invalid donor
                if donor is None:
                    continue

                # Require valid GPS distance
                                # GPS distance is optional when hierarchical
                # city/district matching has qualified the donor.
                if dist is not None:
                    try:
                        dist = float(dist)

                    except (TypeError, ValueError):
                        app.logger.warning(
                            "Skipping donor %s: invalid GPS distance",
                            donor.id
                        )
                        continue

                    # Enforce the 25 km limit whenever GPS exists.
                    if (
                        not math.isfinite(dist)
                        or dist < 0
                        or dist > MAX_NOTIFICATION_DISTANCE_KM
                    ):
                        app.logger.info(
                            "Skipping donor %s: outside 25 km limit",
                            donor.id
                        )
                        continue
                else:
                    app.logger.info(
                        "Donor %s qualified through location matching; "
                        "GPS distance unavailable.",
                        donor.id
                    )

                # Send SMS, voice call and dashboard notification
                result = notify_donor(
                    donor,
                    req,
                    distance_km=dist,
                    probability=prob
                )

                if not isinstance(result, dict):
                    app.logger.warning(
                        "Invalid notification result for donor %s",
                        donor.id
                    )
                    continue

                sms_status = result.get(
                    "sms_status",
                    "NOT_ATTEMPTED"
                )

                voice_status = result.get(
                    "voice_status",
                    "NOT_ATTEMPTED"
                )

                push_status = result.get(
                    "push_status",
                    "NOT_ATTEMPTED"
                )

                                # Include donor if at least one channel succeeded
                if result.get("status") == "SENT":

                    notified.append({
                        "id": donor.id,
                        "donor_reference": f"Candidate #{donor.id}",
                        "distance_km": (
                            round(dist, 2) if dist is not None else None
                        ),
                        "acceptance_probability": prob,
                        "sms_status": sms_status,
                        "voice_status": voice_status,
                        "push_status": push_status
                    })

                distance_label = (
                    f"{dist:.2f} km"
                    if dist is not None
                    else "GPS unavailable (location match)"
                )

                app.logger.info(
                    "Donor %s | Request %s | Distance %s | "
                    "STATUS=%s | SMS=%s | VOICE=%s | PUSH=%s",
                    donor.id,
                    req.id,
                    distance_label,
                    result.get("status"),
                    sms_status,
                    voice_status,
                    push_status
                )

            except Exception:
                app.logger.exception(
                    "Notification failed for donor %s, request %s",
                    donor.id if donor else "Unknown",
                    req.id
                )

    except Exception:
        app.logger.exception(
            "Request %s saved, but donor matching or notification failed",
            req.id
        )

    # -----------------------------------------------------
    # FINAL API RESPONSE
    # -----------------------------------------------------

    return jsonify({
        "message": "Blood request created successfully",
        "request_id": req.id,
        "search_scope": hierarchical_res.get(
            "search_scope", "city"
        ),
        "search_radius_km": hierarchical_res.get(
            "search_radius_km", 20.0
        ),
        "expansion_message": hierarchical_res.get(
            "expansion_message",
            "City level search"
        ),
        "donors_notified": len(notified),
        "donors": notified,
    }), 201


# =========================================================
# GET PENDING REQUESTS
# Public endpoint used for request discovery.
# It is NOT the private request-history endpoint.
# =========================================================

@app.route("/requests", methods=["GET"])
def get_requests():
    try:
        pending_requests = (
            BloodRequest.query
            .filter_by(status="pending")
            .order_by(BloodRequest.id.desc())
            .all()
        )

        result = [{
            "id": item.id,
            "blood_group": item.blood_group,
            "units": item.units,
            "location": item.location or "Location unavailable",
            "priority": item.priority or "normal",
            "status": item.status,
        } for item in pending_requests]

        return jsonify(result), 200

    except Exception:
        app.logger.exception("Could not retrieve pending requests")
        return jsonify({
            "error": "Could not retrieve pending requests"
        }), 500

@app.route("/my-request-history", methods=["GET"])
@jwt_required()
def my_request_history():
    current_user_id = get_current_user_id()

    if current_user_id is None:
        return jsonify({"error": "Invalid user identity"}), 401

    try:
        requests_list = (
            BloodRequest.query
            .filter_by(user_id=current_user_id)
            .order_by(BloodRequest.id.desc())
            .all()
        )

        request_data = []

        for item in requests_list:
            accepted_donor = None

            # Use the donor actually assigned to this request.
            if item.matched_donor_id:
                donor = db.session.get(
                    Donor,
                    item.matched_donor_id
                )

                if donor:
                    donor_user = db.session.get(
                        User,
                        donor.user_id
                    )

                    donation = (
                        DonationHistory.query
                        .filter_by(
                            request_id=item.id,
                            donor_id=donor.id
                        )
                        .order_by(DonationHistory.id.desc())
                        .first()
                    )

                    accepted_donor = {
                        "donation_id": donation.id if donation else None,
                        "donor_id": donor.id,
                        "donor_name": (
                            donor_user.name if donor_user else "Assigned Donor"
                        ),
                        "phone": (
                            donor_user.phone if donor_user else ""
                        ),
                        "blood_group": donor.blood_group,
                        "status": (
                            donation.status if donation else "accepted"
                        )
                    }

            request_data.append({
                "id": item.id,
                "blood_group": item.blood_group,
                "units": item.units,
                "location": item.location,
                "priority": item.priority,
                "status": item.status,
                "accepted_donor": accepted_donor,
                "created_at": (
                    item.created_at.strftime("%Y-%m-%d %H:%M")
                    if item.created_at else None
                ),
                "completed_at": (
                    item.completed_at.strftime("%Y-%m-%d %H:%M")
                    if item.completed_at else None
                )
            })

        return jsonify({"requests": request_data}), 200

    except Exception:
        db.session.rollback()
        app.logger.exception(
            "Could not retrieve personal request history"
        )
        return jsonify({
            "error": "Could not retrieve request history"
        }), 500



# =========================================================
# DISTANCE / DONOR SCORING
# =========================================================

@app.route("/match-donors/<int:request_id>", methods=["GET"])
def match_donors(request_id):
    blood_request = db.session.get(BloodRequest, request_id)

    if blood_request is None:
        return jsonify({"error": "Request not found"}), 404

    compatible_donors = get_compatible_donors(
        blood_request.blood_group
    )

    donors = [
        donor for donor in compatible_donors
        if donor.availability_status == "available"
    ]

    result = []

    for donor in donors:
        if (
            blood_request.latitude is not None
            and blood_request.longitude is not None
            and donor.latitude is not None
            and donor.longitude is not None
        ):
            distance = calculate_distance(
                blood_request.latitude,
                blood_request.longitude,
                donor.latitude,
                donor.longitude,
            )
        else:
            distance = None

        # Do not run distance-dependent predictions when
        # the coordinates needed for distance are unavailable.
        if distance is None:
            probability = 0
            ai_score = 0
        else:
            probability = predict_acceptance(
                donor.age,
                distance,
                donor.last_donation_days,
            )
            ai_score = probability - (distance * 2)

        result.append({
            "donor_id": donor.id,
            "location": donor.location,
            "distance": round(distance, 2) if distance is not None else None,
            "acceptance_probability": probability,
            "ai_score": round(ai_score, 2),
        })

    result.sort(
        key=lambda item: item["ai_score"],
        reverse=True,
    )

    return jsonify(result), 200


# =========================================================
# EMERGENCY PROCESSING
# =========================================================

@app.route("/emergency/<int:request_id>", methods=["GET"])
def emergency(request_id):
    request_data = db.session.get(BloodRequest, request_id)

    if request_data is None:
        return jsonify({"error": "Request not found"}), 404

    result = EmergencyService.process_request(request_data)
    return jsonify(result), 200


# =========================================================
# BLOOD COMPATIBILITY
# =========================================================

@app.route("/compatibility/<blood_group>", methods=["GET"])
def compatibility(blood_group):
    groups = COMPATIBILITY.get(blood_group)

    if groups is None:
        return jsonify({"error": "Unknown blood group"}), 404

    return jsonify({
        "recipient": blood_group,
        "compatible_donors": groups,
    }), 200


# =========================================================
# DASHBOARD STATISTICS
# =========================================================

@app.route("/dashboard", methods=["GET"])
def dashboard():
    return jsonify({
        "total_users": User.query.count(),
        "total_donors": Donor.query.count(),
        "available_donors": Donor.query.filter_by(
            availability_status="available"
        ).count(),
        "blood_requests": BloodRequest.query.count(),
        "pending_requests": BloodRequest.query.filter_by(
            status="pending"
        ).count(),
        "blood_banks": BloodBank.query.count(),
        "inventory_records": BloodInventory.query.count(),
        "hospitals": Hospital.query.count(),
    }), 200


# =========================================================
# DONOR RESPONSE
# =========================================================

@app.route("/donor-response", methods=["POST"])
@jwt_required()
def donor_response():
    data = get_request_payload()

    donor_id = data.get("donor_id")
    request_id = data.get("request_id")
    response_value = data.get("response")

    if donor_id is None or request_id is None:
        return jsonify({
            "error": "donor_id and request_id are required"
        }), 400

    if not isinstance(response_value, str):
        return jsonify({
            "error": "Response must be accepted or rejected"
        }), 400

    response_value = response_value.strip().lower()

    if response_value not in ("accepted", "rejected"):
        return jsonify({
            "error": "Response must be accepted or rejected"
        }), 400

    try:
        donor_id = int(donor_id)
        request_id = int(request_id)
    except (TypeError, ValueError):
        return jsonify({
            "error": "IDs must be integers"
        }), 400

    # Concurrency & row-level locking: Acquire exclusive lock on BloodRequest
    blood_request = (
        BloodRequest.query
        .filter_by(id=request_id)
        .with_for_update()
        .first()
    )
    if blood_request is None:
        return jsonify({"error": "Blood request not found"}), 404

    # Concurrency & row-level locking: Acquire exclusive lock on Donor
    donor = (
        Donor.query
        .filter_by(id=donor_id)
        .with_for_update()
        .first()
    )
    if donor is None:
        return jsonify({"error": "Donor not found"}), 404

    current_user_id = get_current_user_id()

    if current_user_id is None:
        return jsonify({"error": "Invalid user identity"}), 401

    # JWT identity is User.id, not Donor.id.
    if donor.user_id != current_user_id:
        return jsonify({
            "error": "Not authorized to respond for this donor"
        }), 403

    if blood_request.status != "pending":
        return jsonify({
            "error": "This blood request is no longer pending"
        }), 409

    if response_value == "accepted":
        donor.check_and_update_eligibility()
        if not donor.is_available:
            return jsonify({
                "error": "Donor is currently unavailable for donation (e.g. 90-day cooldown active or account inactive)."
            }), 409

        existing_acceptance = DonationHistory.query.filter_by(
            donor_id=donor.id,
            request_id=blood_request.id,
            status="accepted"
        ).first()

        if existing_acceptance:
            return jsonify({
                "error": "You have already accepted this blood request."
            }), 409

        active_commitment = DonationHistory.query.filter_by(
            donor_id=donor.id,
            status="accepted"
        ).first()
        if active_commitment:
            return jsonify({
                "error": "You already have an active donation commitment in progress."
            }), 409

    try:
        history = DonationHistory(
            donor_id=donor.id,
            request_id=blood_request.id,
            status=response_value,
        )

        db.session.add(history)

        if response_value == "accepted":
            donor.availability_status = "unavailable"
            blood_request.status = "matched"
            blood_request.matched_donor_id = donor.id
            blood_request.matched_at = datetime.utcnow()

        db.session.commit()

    except Exception:
        db.session.rollback()
        app.logger.exception("Failed to save donor response")
        return jsonify({
            "error": "Could not save donor response"
        }), 500

    return jsonify({
        "message": "Donor response recorded successfully",
        "response": response_value,
        "donor_id": donor.id,
        "request_id": blood_request.id,
    }), 200


# =========================================================
# DEMAND FORECAST
# =========================================================

@app.route("/forecast/<int:day>", methods=["GET"])
def forecast(day):
    prediction = predict_demand(
        day_of_week=day % 7,
        month=9,
        blood_group="A+",
        location="Bangalore",
        normal_requests=2,
        high_requests=1,
        emergency_requests=1,
        total_requests=4,
        units_requested=8,
        previous_day_demand=6,
    )

    return jsonify({
        "day": day,
        "predicted_next_day_demand": prediction,
        "model": "ML Demand Prediction",
    }), 200


# =========================================================
# BLOOD SHORTAGE
# =========================================================

@app.route("/blood-shortage", methods=["GET"])
def blood_shortage():
    low_stock_threshold = 10
    inventory = BloodInventory.query.all()
    shortage = []

    for item in inventory:
        # Retains the inventory field used in your original
        # shortage and inventory-health routes.
        available_units = getattr(
            item, "units_available",
            getattr(item, "units", 0)
        )

        if available_units < low_stock_threshold:
            bank = db.session.get(BloodBank, item.blood_bank_id)

            shortage.append({
                "blood_bank": bank.name if bank else "Unknown",
                "blood_group": item.blood_group,
                "available_units": available_units,
                "status": "LOW STOCK",
            })

    return jsonify(shortage), 200


# =========================================================
# INVENTORY HEALTH
# =========================================================

@app.route("/inventory-health", methods=["GET"])
def inventory_health():
    inventory = BloodInventory.query.all()

    healthy = 0
    warning = 0
    critical = 0

    for item in inventory:
        units = getattr(
            item, "units_available",
            getattr(item, "units", 0)
        )

        if units >= 20:
            healthy += 1
        elif units >= 10:
            warning += 1
        else:
            critical += 1

    return jsonify({
        "healthy": healthy,
        "warning": warning,
        "critical": critical,
    }), 200


# =========================================================
# BLOOD GROUP STATISTICS
# =========================================================

@app.route("/blood-statistics", methods=["GET"])
def blood_statistics():
    inventory = BloodInventory.query.all()
    stats = {}

    for item in inventory:
        units = getattr(
            item, "units_available",
            getattr(item, "units", 0)
        )
        stats[item.blood_group] = (
            stats.get(item.blood_group, 0) + units
        )

    return jsonify(stats), 200


# =========================================================
# PUBLIC COMMUNITY LEADERBOARD & CAMPS (PRIVACY PROTECTED)
# =========================================================

@app.route("/api/public/leaderboard", methods=["GET"])
def get_public_leaderboard():
    """
    Returns monthly top-donor leaderboard.
    Strictly filters donors where public_leaderboard_consent == True.
    Includes badges, life impact score, and appreciation highlights.
    """
    consenting_donors = Donor.query.filter_by(public_leaderboard_consent=True).all()
    results = []

    for d in consenting_donors:
        if not d.user:
            continue
        donations_count = DonationHistory.query.filter_by(
            donor_id=d.id,
            status="completed"
        ).count()

        # Parse badges
        badges = []
        if d.badges:
            try:
                import json
                badges = json.loads(d.badges)
            except Exception:
                badges = [b.strip() for b in d.badges.split(",") if b.strip()]
        if not badges and donations_count > 0:
            badges = ["Pioneer Donor"]

        # Parse appreciation messages
        appreciation = []
        if d.appreciation_messages:
            try:
                import json
                appreciation = json.loads(d.appreciation_messages)
            except Exception:
                appreciation = [d.appreciation_messages]

        # Display name formatting with privacy protection
        name_parts = (d.user.name or "Anonymous Donor").split()
        display_name = f"{name_parts[0]} {name_parts[1][0]}." if len(name_parts) > 1 else name_parts[0]

        results.append({
            "donor_id": d.id,
            "display_name": display_name,
            "blood_group": d.blood_group,
            "city": d.city or (d.location.split(",")[0] if d.location else "Regional"),
            "district": d.district or "Regional Center",
            "donations_count": donations_count,
            "lives_impacted": donations_count * 3,
            "badges": badges,
            "appreciation_highlight": appreciation[-1] if appreciation else "Thank you for answering the call!"
        })

    # Sort by completed donations descending
    results.sort(key=lambda x: (x["donations_count"], x["lives_impacted"]), reverse=True)
    return jsonify(results[:10]), 200


@app.route("/api/public/camps", methods=["GET"])
def get_public_camps():
    """Returns scheduled blood donation camps for community participation."""
    camps = BloodCamp.query.filter(
        BloodCamp.status.in_(["scheduled", "ongoing"])
    ).order_by(BloodCamp.start_date.asc()).limit(8).all()

    return jsonify([
        {
            "id": c.id,
            "name": c.name,
            "organizer": c.organizer,
            "location": c.location,
            "district": c.district,
            "city": c.city,
            "start_date": c.start_date.isoformat() if c.start_date else None,
            "end_date": c.end_date.isoformat() if c.end_date else None,
            "target_units": c.target_units,
            "collected_units": c.collected_units,
            "contact_phone": c.contact_phone,
            "status": c.status
        }
        for c in camps
    ]), 200


# =========================================================
# ROUTE BETWEEN DONOR AND REQUEST
# =========================================================

@app.route("/route/<int:donor_id>/<int:request_id>", methods=["GET"])
def route(donor_id, request_id):
    donor = db.session.get(Donor, donor_id)
    request_data = db.session.get(BloodRequest, request_id)

    if donor is None or request_data is None:
        return jsonify({
            "donor_found": donor is not None,
            "request_found": request_data is not None,
        }), 404

    if (
        donor.latitude is None
        or donor.longitude is None
        or request_data.latitude is None
        or request_data.longitude is None
    ):
        return jsonify({"error": "Coordinates missing"}), 400

    result = get_route(
        donor.latitude,
        donor.longitude,
        request_data.latitude,
        request_data.longitude,
    )

    if result is None:
        return jsonify({"error": "Route not found"}), 404

    return jsonify(result), 200


# =========================================================
# NOTIFY DONOR
# =========================================================

@app.route("/notify/<int:donor_id>/<int:request_id>", methods=["GET"])
def notify(donor_id, request_id):
    donor = db.session.get(Donor, donor_id)
    blood_request = db.session.get(BloodRequest, request_id)

    if donor is None:
        return jsonify({"error": "Donor not found"}), 404

    if blood_request is None:
        return jsonify({"error": "Request not found"}), 404

    result = notify_donor(donor, blood_request)
    return jsonify(result), 200


# =========================================================
# CALL DONOR
# =========================================================

@app.route("/call/<int:donor_id>/<int:request_id>", methods=["POST"])
def make_call(donor_id, request_id):
    donor = db.session.get(Donor, donor_id)
    blood_request = db.session.get(BloodRequest, request_id)

    if donor is None or blood_request is None:
        return jsonify({"error": "Donor or request not found"}), 404

    result = call_donor(donor, blood_request)
    return jsonify(result), 200


# =========================================================
# UPDATE DONOR LOCATION
# =========================================================

@app.route("/update-location/<int:donor_id>", methods=["POST"])
def update_location(donor_id):
    donor = db.session.get(Donor, donor_id)

    if donor is None:
        return jsonify({"error": "Donor not found"}), 404

    data = get_request_payload()

    if data.get("latitude") is None or data.get("longitude") is None:
        return jsonify({
            "error": "Latitude and longitude are required"
        }), 400

    try:
        latitude = float(data["latitude"])
        longitude = float(data["longitude"])
    except (TypeError, ValueError):
        return jsonify({
            "error": "Latitude and longitude must be numeric"
        }), 400

    if not (-90 <= latitude <= 90):
        return jsonify({"error": "Invalid latitude"}), 400

    if not (-180 <= longitude <= 180):
        return jsonify({"error": "Invalid longitude"}), 400

    try:
        donor.latitude = latitude
        donor.longitude = longitude
        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception("Could not update donor location")
        return jsonify({
            "error": "Could not update donor location"
        }), 500

    socketio.emit("location_updated", {
        "donor_id": donor.id,
        "latitude": donor.latitude,
        "longitude": donor.longitude,
    })

    return jsonify({
        "message": "Location updated successfully"
    }), 200


# =========================================================
# GET DONOR LOCATION
# =========================================================

@app.route("/donor-location/<int:donor_id>", methods=["GET"])
def donor_location(donor_id):
    donor = db.session.get(Donor, donor_id)

    if donor is None:
        return jsonify({"error": "Donor not found"}), 404

    return jsonify({
        "donor_id": donor.id,
        "latitude": donor.latitude,
        "longitude": donor.longitude,
    }), 200


# =========================================================
# GET ALL AVAILABLE DONOR LOCATIONS
# =========================================================

@app.route("/donor-locations", methods=["GET"])
def donor_locations():
    donors = Donor.query.filter_by(
        availability_status="available"
    ).all()

    result = []

    for donor in donors:
        if donor.latitude is not None and donor.longitude is not None:
            result.append({
                "id": donor.id,
                "name": donor.user.name if donor.user else "Unknown",
                "blood_group": donor.blood_group,
                "latitude": donor.latitude,
                "longitude": donor.longitude,
            })

    return jsonify(result), 200


# =========================================================
# MAP LOCATION APIs
# =========================================================

@app.route("/request-locations", methods=["GET"])
def request_locations():
    requests_list = BloodRequest.query.all()

    return jsonify([
        {
            "id": item.id,
            "blood_group": item.blood_group,
            "location": item.location,
            "latitude": item.latitude,
            "longitude": item.longitude,
            "priority": item.priority,
        }
        for item in requests_list
    ]), 200


@app.route("/hospital-locations", methods=["GET"])
def hospital_locations():
    city = request.args.get("city", "").strip()
    district = request.args.get("district", "").strip()
    state = request.args.get("state", "").strip()

    query = Hospital.query.filter(
        Hospital.status == "active"
    )

    if city:
        query = query.filter(Hospital.city.ilike(city))

    if district:
        query = query.filter(Hospital.district.ilike(district))

    if state:
        query = query.filter(Hospital.state.ilike(state))

    hospitals = query.order_by(Hospital.name.asc()).all()

    return jsonify([
        {
            "id": hospital.id,
            "name": hospital.name,
            "city": hospital.city,
            "district": hospital.district,
            "state": hospital.state,
            "latitude": hospital.latitude,
            "longitude": hospital.longitude,
        }
        for hospital in hospitals
    ]), 200


@app.route("/blood-bank-locations", methods=["GET"])
def blood_bank_locations():
    banks = BloodBank.query.all()

    return jsonify([
        {
            "id": bank.id,
            "name": bank.name,
            "latitude": bank.latitude,
            "longitude": bank.longitude,
        }
        for bank in banks
    ]), 200


# =========================================================
# MAP ROUTE API
# =========================================================

@app.route("/route", methods=["GET"])
def get_route_api():
    try:
        origin_lat = float(request.args["start_lat"])
        origin_lng = float(request.args["start_lng"])
        dest_lat = float(request.args["end_lat"])
        dest_lng = float(request.args["end_lng"])
    except (KeyError, TypeError, ValueError):
        return jsonify({
            "error": "Valid start_lat, start_lng, end_lat and end_lng are required"
        }), 400

    route_result = get_route(
        origin_lat,
        origin_lng,
        dest_lat,
        dest_lng,
    )

    if route_result is None:
        return jsonify({"error": "Unable to get route"}), 400

    return jsonify(route_result), 200


# =========================================================
# CLOUD NETWORK / INVENTORY
# =========================================================

@app.route("/cloud/network", methods=["GET"])
def cloud_network():
    return jsonify(CloudService.get_network_status()), 200


@app.route("/cloud/live-inventory", methods=["GET"])
def cloud_inventory():
    return jsonify(CloudService.get_live_inventory()), 200


# =========================================================
# CLOUD BLOOD ALLOCATION
# =========================================================

@app.route("/cloud/allocate", methods=["GET"])
def cloud_allocate():
    blood_group = request.args.get("blood_group")
    units_value = request.args.get("units")

    if not blood_group or not units_value:
        return jsonify({
            "error": "blood_group and units are required"
        }), 400

    try:
        units = int(units_value)
    except ValueError:
        return jsonify({"error": "units must be an integer"}), 400

    if units <= 0:
        return jsonify({"error": "units must be greater than zero"}), 400

    result = AllocationService.allocate_blood(blood_group, units)
    return jsonify(result), 200


# =========================================================
# SMART CLOUD AI ALLOCATION
# =========================================================

@app.route("/cloud/smart-allocation/<int:request_id>", methods=["GET"])
def smart_allocation(request_id):
    result = CloudAIService.smart_allocate(request_id)
    return jsonify(result), 200


# =========================================================
# NOTIFICATION HISTORY
# =========================================================

@app.route("/notifications", methods=["GET"])
def notification_history():
    return jsonify(NotificationService.get_notifications()), 200


# =========================================================
# HTML PAGES
# =========================================================

@app.route("/live-tracking", methods=["GET"])
def live_tracking():
    return render_template("live_tracking.html")


@app.route("/dashboard-map", methods=["GET"])
def dashboard_map():
    return render_template("dashboard_map.html")


@app.route("/donor-dashboard", methods=["GET"])
def donor_dashboard():
    return render_template("donor_dashboard.html")


@app.route("/user-dashboard", methods=["GET"])
def user_dashboard():
    return render_template("user_dashboard.html")


@app.route("/request-history", methods=["GET"])
def request_history_page():
    template = app.jinja_env.get_template("request_history.html")
    print("ACTUAL TEMPLATE FILE:", template.filename)
    return render_template("request_history.html")


@app.route("/hospital-dashboard", methods=["GET"])
def hospital_dashboard():
    return render_template("hospital_dashboard.html")


@app.route("/blood-bank-dashboard", methods=["GET"])
def blood_bank_dashboard():
    return render_template("blood_bank_dashboard.html")


# =========================================================
# RUN SERVER
# =========================================================

if __name__ == "__main__":
    # Start the persistent request-escalation worker only once.
    from services.escalation_service import run_escalation_worker

    socketio.start_background_task(
        run_escalation_worker,
        app,
        socketio,
    )

    socketio.run(
        app,
        host="127.0.0.1",
        port=5002,
        debug=False,
        allow_unsafe_werkzeug=True,
    )