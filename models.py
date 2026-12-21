from datetime import datetime, timedelta
import json
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class BaseModel(db.Model):
    __abstract__ = True

    def __init__(self, **kwargs):
        super().__init__(**kwargs)


# ==========================
# USER TABLE
# ==========================
class User(BaseModel):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    phone = db.Column(db.String(25))
    password = db.Column(db.String(255), nullable=False)
    role = db.Column(
        db.String(20),
        nullable=False,
    )  # 'user', 'donor', 'hospital', 'blood_bank', 'admin'

    status = db.Column(
        db.String(20),
        default="active",
        nullable=False,
    )  # 'active', 'suspended'

    suspension_reason = db.Column(db.Text, nullable=True)
    mfa_enabled = db.Column(db.Boolean, default=False)
    mfa_secret = db.Column(db.String(64), nullable=True)
    mfa_recovery_codes = db.Column(db.Text, nullable=True)
    mfa_failed_attempts = db.Column(db.Integer, default=0)
    mfa_locked_until = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    donor = db.relationship(
        "Donor",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )

    @property
    def is_suspended(self):
        return self.status == "suspended"


# ==========================
# DONOR TABLE
# ==========================
class Donor(BaseModel):
    __tablename__ = "donors"

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        unique=True,
        nullable=False,
    )

    user = db.relationship(
        "User",
        back_populates="donor",
    )

    blood_group = db.Column(db.String(5), nullable=False)
    age = db.Column(db.Integer)
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    location = db.Column(db.String(100))
    country = db.Column(db.String(100), default="India")
    state = db.Column(db.String(100), nullable=True)
    city = db.Column(db.String(100), nullable=True)
    district = db.Column(db.String(100), nullable=True)

    last_donation_days = db.Column(db.Integer, default=180)

    availability_status = db.Column(
        db.String(20),
        default="available",
    )  # 'available', 'unavailable'

    temporary_break_until = db.Column(
        db.DateTime,
        nullable=True,
    )

    verification_status = db.Column(
        db.String(20),
        default="pending",
        nullable=False,
    )  # 'pending', 'verified', 'rejected'

    public_leaderboard_consent = db.Column(
        db.Boolean,
        default=True,
    )

    live_tracking_consent = db.Column(
        db.Boolean,
        default=False,
    )

    badges = db.Column(db.Text, nullable=True)
    appreciation_messages = db.Column(db.Text, nullable=True)

    last_donation_date = db.Column(
        db.DateTime,
        nullable=True,
    )

    next_eligible_date = db.Column(
        db.DateTime,
        nullable=True,
    )

    total_donations = db.Column(
        db.Integer,
        default=0,
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    # --------------------------
    # BADGES
    # --------------------------
    def get_badges_list(self):
        if not self.badges:
            earned = []

            if (self.total_donations or 0) >= 1:
                earned.append({
                    "id": "first_drop",
                    "title": "First Pulse",
                    "desc": "Saved first life",
                    "icon": "🩸",
                })

            if (self.total_donations or 0) >= 3:
                earned.append({
                    "id": "bronze_hero",
                    "title": "Bronze Savior",
                    "desc": "3 donations",
                    "icon": "🥉",
                })

            if (self.total_donations or 0) >= 5:
                earned.append({
                    "id": "silver_hero",
                    "title": "Silver Guardian",
                    "desc": "5 donations",
                    "icon": "🥈",
                })

            if (self.total_donations or 0) >= 10:
                earned.append({
                    "id": "gold_champion",
                    "title": "Gold Life Champion",
                    "desc": "10+ donations",
                    "icon": "🥇",
                })

            return earned

        try:
            return json.loads(self.badges)
        except (TypeError, ValueError):
            return []

    # --------------------------
    # APPRECIATION MESSAGES
    # --------------------------
    def get_appreciation_messages_list(self):
        if not self.appreciation_messages:
            return []

        try:
            return json.loads(self.appreciation_messages)
        except (TypeError, ValueError):
            return []

    # --------------------------
    # DONOR RELATIONSHIPS
    # --------------------------
    documents = db.relationship(
        "DonorDocument",
        back_populates="donor",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )

    donations = db.relationship(
        "DonationHistory",
        back_populates="donor",
        lazy="dynamic",
    )

    notifications = db.relationship(
        "DonorNotification",
        back_populates="donor",
        lazy="dynamic",
    )

    # --------------------------
    # AVAILABILITY
    # --------------------------
    @property
    def is_available(self):
        """
        Return actual donor availability.

        CooldownService checks:
        - 90-day donation cooldown
        - Donor account status
        - Temporary break
        - Voluntary availability status
        """
        from services.cooldown_service import CooldownService

        return CooldownService.is_donor_available(self)

    # --------------------------
    # REMAINING COOLDOWN DAYS
    # --------------------------
    @property
    def days_until_eligible(self):
        """
        Return the remaining number of calendar days
        before the donor completes the cooldown period.
        """
        from services.cooldown_service import CooldownService

        return CooldownService.get_remaining_days(self)

    # --------------------------
    # CHECK ELIGIBILITY
    # --------------------------
    def check_and_update_eligibility(self):
        """
        Delegate eligibility checking to CooldownService.

        This method does not automatically change a donor's
        voluntary availability status.
        """
        from services.cooldown_service import CooldownService

        return CooldownService.check_and_update_eligibility(self)

    # --------------------------
    # COOLDOWN DETAILS
    # --------------------------
    @property
    def cooldown_status(self):
        """
        Return authoritative cooldown metadata.
        """
        from services.cooldown_service import CooldownService

        return CooldownService.get_cooldown_details(self)


# ==========================
# BLOOD REQUEST TABLE
# ==========================
class BloodRequest(BaseModel):
    __tablename__ = "blood_requests"

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
    )

    patient_name = db.Column(db.String(100), nullable=True)
    blood_group = db.Column(db.String(5), nullable=False)
    units = db.Column(db.Integer, nullable=False)

    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    location = db.Column(db.String(100))

    country = db.Column(db.String(100), default="India")
    state = db.Column(db.String(100), nullable=True)
    city = db.Column(db.String(100), nullable=True)
    district = db.Column(db.String(100), nullable=True)

    hospital_id = db.Column(
        db.Integer,
        db.ForeignKey("hospitals.id"),
        nullable=True,
    )

    hospital_name = db.Column(db.String(150), nullable=True)
    required_by = db.Column(db.DateTime, nullable=True)
    contact_name = db.Column(db.String(100), nullable=True)
    contact_phone = db.Column(db.String(25), nullable=True)

    priority = db.Column(
        db.String(20),
        default="normal",
    )  # 'normal', 'high', 'emergency'

    status = db.Column(
        db.String(20),
        default="pending",
    )  # 'pending', 'matched', 'completed', 'cancelled'

    search_radius_km = db.Column(db.Float, default=15.0)

    search_stage = db.Column(
        db.String(30),
        default="city",
    )  # 'city', 'district', 'extended'

    notes = db.Column(db.Text, nullable=True)

    matched_donor_id = db.Column(
        db.Integer,
        db.ForeignKey("donors.id"),
        nullable=True,
    )

    matched_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    cancelled_at = db.Column(db.DateTime, nullable=True)
    cancellation_reason = db.Column(db.Text, nullable=True)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    requester = db.relationship(
        "User",
        foreign_keys=[user_id],
    )

    matched_donor = db.relationship(
        "Donor",
        foreign_keys=[matched_donor_id],
    )

    hospital = db.relationship(
        "Hospital",
        foreign_keys=[hospital_id],
    )

    donations = db.relationship(
        "DonationHistory",
        back_populates="blood_request",
        lazy="dynamic",
    )

    notifications = db.relationship(
        "DonorNotification",
        back_populates="blood_request",
        lazy="dynamic",
    )


# ==========================
# BLOOD BANK TABLE
# ==========================
class BloodBank(BaseModel):
    __tablename__ = "blood_banks"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    location = db.Column(db.String(500))

    country = db.Column(db.String(100), default="India")
    state = db.Column(db.String(100), nullable=True)
    city = db.Column(db.String(100), nullable=True)
    district = db.Column(db.String(100), nullable=True)

    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    contact = db.Column(db.String(25))

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
    )

    status = db.Column(
        db.String(20),
        default="active",
        nullable=False,
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    inventories = db.relationship(
        "BloodInventory",
        backref="blood_bank",
        lazy="dynamic",
    )

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
    )


# ==========================
# BLOOD BANK REQUEST ACCEPTANCE
# ==========================
class BloodBankRequestAcceptance(BaseModel):
    __tablename__ = "blood_bank_request_acceptances"

    id = db.Column(db.Integer, primary_key=True)

    blood_request_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_requests.id", ondelete="CASCADE"),
        nullable=False,
    )

    blood_bank_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_banks.id", ondelete="CASCADE"),
        nullable=False,
    )

    accepted_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False,
    )

    __table_args__ = (
        db.UniqueConstraint(
            "blood_request_id",
            "blood_bank_id",
            name="uq_bank_request_acceptance",
        ),
    )


# ==========================
# BLOOD INVENTORY TABLE
# ==========================
class BloodInventory(BaseModel):
    __tablename__ = "blood_inventory"

    id = db.Column(db.Integer, primary_key=True)

    blood_bank_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_banks.id"),
        nullable=False,
    )

    hospital_id = db.Column(
        db.Integer,
        db.ForeignKey("hospitals.id"),
        nullable=True,
    )

    blood_group = db.Column(db.String(10), nullable=False)

    component = db.Column(
        db.String(50),
        default="Whole Blood",
    )  # 'Whole Blood', 'RBC', 'Platelets', 'Plasma'

    units = db.Column(db.Integer, default=0)
    reserved_units = db.Column(db.Integer, default=0)
    issued_units = db.Column(db.Integer, default=0)
    expired_units = db.Column(db.Integer, default=0)

    updated_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )


# ==========================
# HOSPITAL TABLE
# ==========================
class Hospital(BaseModel):
    __tablename__ = "hospitals"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    location = db.Column(db.String(500))

    country = db.Column(db.String(100), default="India")
    state = db.Column(db.String(100), nullable=True)
    city = db.Column(db.String(100), nullable=True)
    district = db.Column(db.String(100), nullable=True)

    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    contact = db.Column(db.String(25))

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
    )

    status = db.Column(
        db.String(20),
        default="active",
        nullable=False,
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
    )


# ==========================
# DONATION HISTORY
# ==========================
class DonationHistory(BaseModel):
    __tablename__ = "donation_history"

    id = db.Column(db.Integer, primary_key=True)

    donor_id = db.Column(
        db.Integer,
        db.ForeignKey("donors.id"),
        nullable=False,
    )

    request_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_requests.id"),
        nullable=False,
    )

    status = db.Column(
        db.String(20),
        default="accepted",
    )  # 'accepted', 'rejected', 'completed', 'cancelled'

    donated_at = db.Column(
        db.DateTime,
        server_default=db.func.now(),
    )

    completed_at = db.Column(
        db.DateTime,
        nullable=True,
    )

    completed_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
    )

    units_donated = db.Column(
        db.Integer,
        default=1,
    )

    notes = db.Column(
        db.Text,
        nullable=True,
    )

    donor = db.relationship(
        "Donor",
        back_populates="donations",
    )

    blood_request = db.relationship(
        "BloodRequest",
        back_populates="donations",
    )

    completed_by = db.relationship(
        "User",
        foreign_keys=[completed_by_id],
    )


# ==========================
# DONOR DOCUMENT (IDENTITY & MEDICAL)
# ==========================
class DonorDocument(BaseModel):
    __tablename__ = "donor_documents"

    id = db.Column(db.Integer, primary_key=True)

    donor_id = db.Column(
        db.Integer,
        db.ForeignKey("donors.id"),
        nullable=False,
    )

    document_type = db.Column(
        db.String(30),
        nullable=False,
    )  # 'identity', 'medical'

    document_category = db.Column(
        db.String(50),
        nullable=True,
    )  # 'aadhaar', 'driving_license', 'passport', 'blood_test_report', 'medical_fitness'

    filename = db.Column(db.String(255), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    file_path = db.Column(db.String(500), nullable=False)
    file_size = db.Column(db.Integer, nullable=False)
    mime_type = db.Column(db.String(100), nullable=False)

    review_status = db.Column(
        db.String(30),
        default="pending_review",
        nullable=False,
    )  # 'pending_review', 'processing', 'needs_human_review', 'approved', 'rejected'

    ocr_text = db.Column(db.Text, nullable=True)
    extracted_data = db.Column(
        db.Text,
        nullable=True,
    )  # JSON-encoded dictionary of extracted fields

    ai_confidence = db.Column(db.Float, nullable=True)
    ai_flags = db.Column(
        db.Text,
        nullable=True,
    )  # JSON-encoded list of warning/anomaly strings

    reviewer_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
    )

    reviewed_at = db.Column(db.DateTime, nullable=True)
    rejection_reason = db.Column(db.Text, nullable=True)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    donor = db.relationship(
        "Donor",
        back_populates="documents",
    )

    reviewer = db.relationship(
        "User",
        foreign_keys=[reviewer_id],
    )

    def get_extracted_data(self):
        if not self.extracted_data:
            return {}

        try:
            return json.loads(self.extracted_data)
        except (TypeError, ValueError):
            return {}

    def get_ai_flags(self):
        if not self.ai_flags:
            return []

        try:
            return json.loads(self.ai_flags)
        except (TypeError, ValueError):
            return []


# ==========================
# DONOR NOTIFICATION LOG
# ==========================
class DonorNotification(BaseModel):
    __tablename__ = "donor_notifications"

    id = db.Column(db.Integer, primary_key=True)

    donor_id = db.Column(
        db.Integer,
        db.ForeignKey("donors.id"),
        nullable=False,
    )

    request_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_requests.id"),
        nullable=False,
    )

    notification_type = db.Column(
        db.String(20),
        default="push",
        nullable=False,
    )  # 'push', 'sms', 'call'

    delivery_status = db.Column(
        db.String(20),
        default="sent",
        nullable=False,
    )  # 'sent', 'delivered', 'failed', 'retry'

    distance_km = db.Column(db.Float, nullable=True)
    acceptance_probability = db.Column(db.Float, nullable=True)

    sent_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    read_at = db.Column(db.DateTime, nullable=True)
    error_message = db.Column(db.Text, nullable=True)

    # Twilio voice-call tracking
    call_sid = db.Column(
        db.String(64),
        nullable=True,
        index=True,
    )

    call_status = db.Column(
        db.String(50),
        nullable=True,
    )

    call_answered = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
    )

    __table_args__ = (
        db.UniqueConstraint(
            "donor_id",
            "request_id",
            "notification_type",
            name="uq_donor_req_notif",
        ),
    )

    donor = db.relationship(
        "Donor",
        back_populates="notifications",
    )

    blood_request = db.relationship(
        "BloodRequest",
        back_populates="notifications",
    )


# ==========================
# ADMIN AUDIT LOG
# ==========================
class AdminAuditLog(BaseModel):
    __tablename__ = "admin_audit_logs"

    id = db.Column(db.Integer, primary_key=True)

    admin_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
    )

    action = db.Column(db.String(100), nullable=False)

    target_type = db.Column(
        db.String(50),
        nullable=False,
    )  # 'user', 'donor', 'document', 'request', 'hospital', 'blood_bank', 'donation'

    target_id = db.Column(db.Integer, nullable=False)
    details = db.Column(db.Text, nullable=True)
    ip_address = db.Column(db.String(50), nullable=True)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    admin = db.relationship(
        "User",
        foreign_keys=[admin_id],
    )


# ==========================
# EMERGENCY LOG
# ==========================
class EmergencyLog(BaseModel):
    __tablename__ = "emergency_logs"

    id = db.Column(db.Integer, primary_key=True)

    request_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_requests.id"),
    )

    stage = db.Column(db.String(100))
    status = db.Column(db.String(50))

    timestamp = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )


# ==========================
# ==========================
# REQUEST ESCALATION SCHEDULE
# ==========================
class RequestEscalation(BaseModel):
    __tablename__ = "request_escalations"

    id = db.Column(db.Integer, primary_key=True)

    request_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_requests.id"),
        nullable=False,
        unique=True,
        index=True,
    )

    stage1_due_at = db.Column(db.DateTime, nullable=False)
    stage1_status = db.Column(
        db.String(20),
        nullable=False,
        default="pending",
    )
    stage1_claimed_at = db.Column(db.DateTime, nullable=True)
    stage1_processed_at = db.Column(db.DateTime, nullable=True)
    stage1_notified_count = db.Column(
        db.Integer,
        nullable=False,
        default=0,
    )

    stage2_due_at = db.Column(db.DateTime, nullable=True)
    stage2_status = db.Column(
        db.String(20),
        nullable=False,
        default="waiting",
    )
    stage2_claimed_at = db.Column(db.DateTime, nullable=True)
    stage2_processed_at = db.Column(db.DateTime, nullable=True)

    last_error = db.Column(db.Text, nullable=True)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False,
    )
    updated_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False,
    )

    request = db.relationship(
        "BloodRequest",
        foreign_keys=[request_id],
    )


# BLOOD CAMP TABLE
# ==========================
class BloodCamp(BaseModel):
    __tablename__ = "blood_camps"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    organizer = db.Column(db.String(150), nullable=False)

    organizer_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
    )

    hospital_id = db.Column(
        db.Integer,
        db.ForeignKey("hospitals.id"),
        nullable=True,
    )

    blood_bank_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_banks.id"),
        nullable=True,
    )

    location = db.Column(db.String(255), nullable=False)
    district = db.Column(db.String(100), nullable=True)
    city = db.Column(db.String(100), nullable=True)
    state = db.Column(db.String(100), nullable=True)
    country = db.Column(db.String(100), default="India")

    start_date = db.Column(db.DateTime, nullable=False)
    end_date = db.Column(db.DateTime, nullable=False)

    target_units = db.Column(db.Integer, default=50)
    collected_units = db.Column(db.Integer, default=0)

    contact_person = db.Column(db.String(100), nullable=True)
    contact_phone = db.Column(db.String(25), nullable=True)

    status = db.Column(
        db.String(30),
        default="scheduled",
    )  # 'scheduled', 'ongoing', 'completed', 'cancelled'

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    organizer_user = db.relationship(
        "User",
        foreign_keys=[organizer_id],
    )

    hospital = db.relationship(
        "Hospital",
        foreign_keys=[hospital_id],
    )

    blood_bank = db.relationship(
        "BloodBank",
        foreign_keys=[blood_bank_id],
    )


# ==========================
# STOCK MOVEMENT TABLE
# ==========================
class StockMovement(BaseModel):
    __tablename__ = "stock_movements"

    id = db.Column(db.Integer, primary_key=True)

    blood_bank_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_banks.id"),
        nullable=True,
    )

    hospital_id = db.Column(
        db.Integer,
        db.ForeignKey("hospitals.id"),
        nullable=True,
    )

    blood_group = db.Column(db.String(10), nullable=False)
    component = db.Column(db.String(50), default="Whole Blood")

    movement_type = db.Column(
        db.String(30),
        nullable=False,
    )  # 'inflow', 'outflow', 'reserved', 'issued', 'expired', 'replenished'

    units = db.Column(db.Integer, nullable=False)

    reference_type = db.Column(
        db.String(50),
        nullable=True,
    )  # 'donation', 'request_fulfillment', 'camp_collection', 'expiry', 'transfer'

    reference_id = db.Column(db.Integer, nullable=True)

    performed_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
    )

    notes = db.Column(db.Text, nullable=True)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    blood_bank = db.relationship(
        "BloodBank",
        foreign_keys=[blood_bank_id],
    )

    hospital = db.relationship(
        "Hospital",
        foreign_keys=[hospital_id],
    )

    performed_by = db.relationship(
        "User",
        foreign_keys=[performed_by_id],
    )


# ==========================
# LIVE TRACKING SESSION TABLE
# ==========================
class LiveTrackingSession(BaseModel):
    __tablename__ = "live_tracking_sessions"

    id = db.Column(db.Integer, primary_key=True)

    request_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_requests.id"),
        nullable=False,
    )

    donor_id = db.Column(
        db.Integer,
        db.ForeignKey("donors.id"),
        nullable=False,
    )

    is_active = db.Column(db.Boolean, default=True)
    donor_consent = db.Column(db.Boolean, default=False)
    requester_consent = db.Column(db.Boolean, default=False)

    current_latitude = db.Column(db.Float, nullable=True)
    current_longitude = db.Column(db.Float, nullable=True)
    estimated_arrival_minutes = db.Column(db.Integer, nullable=True)

    started_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )

    ended_at = db.Column(db.DateTime, nullable=True)

    updated_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    blood_request = db.relationship(
        "BloodRequest",
        foreign_keys=[request_id],
    )

    donor = db.relationship(
        "Donor",
        foreign_keys=[donor_id],
    )


# ==========================
# GEOCODING CACHE TABLE
# ==========================
class GeocodingCache(BaseModel):
    __tablename__ = "geocoding_cache"

    id = db.Column(db.Integer, primary_key=True)
    query_hash = db.Column(db.String(64), unique=True, nullable=False)
    query_text = db.Column(db.String(255), nullable=False)

    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)

    display_name = db.Column(db.String(500), nullable=True)
    country = db.Column(db.String(100), nullable=True)
    state = db.Column(db.String(100), nullable=True)
    city = db.Column(db.String(100), nullable=True)
    district = db.Column(db.String(100), nullable=True)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
    )


# ==========================
# HOSPITAL SEARCH CACHE TABLE
# ==========================
class HospitalSearchCache(BaseModel):
    __tablename__ = "hospital_search_cache"

    id = db.Column(db.Integer, primary_key=True)
    location_key = db.Column(
        db.String(500),
        unique=True,
        nullable=False,
    )

    country = db.Column(db.String(100), nullable=True)
    state = db.Column(db.String(100), nullable=True)
    district = db.Column(db.String(100), nullable=True)
    city = db.Column(db.String(100), nullable=True)

    hospitals_json = db.Column(db.Text, nullable=False)

    fetched_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False,
    )


# ==========================
# NOTIFICATION PREFERENCES TABLE
# ==========================
class NotificationPreference(BaseModel):
    __tablename__ = "notification_preferences"

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        unique=True,
        nullable=False,
    )

    sms_enabled = db.Column(db.Boolean, default=True)
    voice_enabled = db.Column(db.Boolean, default=True)
    push_enabled = db.Column(db.Boolean, default=True)
    max_alerts_per_day = db.Column(db.Integer, default=5)

    updated_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
    )