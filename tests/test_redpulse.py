"""
REDPULSE Comprehensive Automated Test Suite
Covers all 17 mandatory functional, security, matching, and compliance scenarios.
Uses an isolated in-memory test database to avoid modifying production data.
"""

import os
import unittest
import json
from datetime import datetime, timedelta
from flask_jwt_extended import create_access_token

# Configure test environment before importing app
os.environ["REDPULSE_SECRET_KEY"] = "test-secret-key-12345"
os.environ["REDPULSE_JWT_SECRET_KEY"] = "test-jwt-secret-key-12345"
os.environ["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"

from app import app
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
from services.matching_services import MatchingService
from services.notification_services import notify_donor
from services.document_service import DocumentService
from services.cooldown_service import CooldownService
from ml.donor_prediction import predict_acceptance
from utils.blood_compatibility import get_compatible_donors, COMPATIBILITY


class RedPulseSystemTestCase(unittest.TestCase):

    def setUp(self):
        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool

        app.config["TESTING"] = True
        app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        app.config["JWT_SECRET_KEY"] = "test-jwt-secret-key-12345-secure-32bytes-min"
        app.config["SECRET_KEY"] = "test-secret-key-12345-secure-32bytes-min"

        # Isolate testing completely to in-memory SQLite to prevent touching production MySQL
        sa = app.extensions["sqlalchemy"]
        self.original_engine = sa._app_engines[app][None]
        self.sqlite_engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        sa._app_engines[app][None] = self.sqlite_engine

        self.client = app.test_client()
        self.app_context = app.app_context()
        self.app_context.push()

        db.create_all()

        # Seed standard users
        from flask_bcrypt import Bcrypt
        bcrypt = Bcrypt(app)
        hashed_pwd = bcrypt.generate_password_hash("password123").decode("utf-8")

        # 1. Admin User
        self.admin = User(name="System Admin", email="admin@test.com", password=hashed_pwd, role="admin", phone="+919876543210")
        db.session.add(self.admin)

        # 2. Requester User A
        self.user_a = User(name="Requester Alice", email="alice@test.com", password=hashed_pwd, role="user", phone="+919876543211")
        db.session.add(self.user_a)

        # 3. Requester User B
        self.user_b = User(name="Requester Bob", email="bob@test.com", password=hashed_pwd, role="user", phone="+919876543212")
        db.session.add(self.user_b)

        # 4. Donor 1 (A+)
        self.donor_user_1 = User(name="Donor Dave", email="dave@test.com", password=hashed_pwd, role="donor", phone="+919876543213")
        db.session.add(self.donor_user_1)
        db.session.flush()

        self.donor_1 = Donor(
            user_id=self.donor_user_1.id,
            blood_group="A+",
            age=28,
            location="City Center",
            latitude=12.9716,
            longitude=77.5946,
            availability_status="available",
            verification_status="verified",
            last_donation_days=120,
        )
        db.session.add(self.donor_1)

        # 5. Donor 2 (O-)
        self.donor_user_2 = User(name="Donor Olivia", email="olivia@test.com", password=hashed_pwd, role="donor", phone="+919876543214")
        db.session.add(self.donor_user_2)
        db.session.flush()

        self.donor_2 = Donor(
            user_id=self.donor_user_2.id,
            blood_group="O-",
            age=32,
            location="City Hospital Area",
            latitude=12.9720,
            longitude=77.5950,
            availability_status="available",
            verification_status="verified",
            last_donation_days=200,
        )
        db.session.add(self.donor_2)

        # 6. Donor 3 (B+)
        self.donor_user_3 = User(name="Donor Brian", email="brian@test.com", password=hashed_pwd, role="donor", phone="+919876543215")
        db.session.add(self.donor_user_3)
        db.session.flush()

        self.donor_3 = Donor(
            user_id=self.donor_user_3.id,
            blood_group="B+",
            age=25,
            location="North District",
            latitude=12.9730,
            longitude=77.5960,
            availability_status="available",
            verification_status="verified",
            last_donation_days=150,
        )
        db.session.add(self.donor_3)

        # 7. Hospital User A & Hospital User B
        self.hospital_a = User(name="Apollo Hospital", email="apollo@test.com", password=hashed_pwd, role="hospital", phone="+919876543220")
        db.session.add(self.hospital_a)
        self.hospital_b = User(name="Fortis Hospital", email="fortis@test.com", password=hashed_pwd, role="hospital", phone="+919876543221")
        db.session.add(self.hospital_b)

        db.session.commit()

        # Generate tokens
        from flask_jwt_extended import create_access_token
        self.admin_token = create_access_token(identity=str(self.admin.id))
        self.user_a_token = create_access_token(identity=str(self.user_a.id))
        self.user_b_token = create_access_token(identity=str(self.user_b.id))
        self.donor_1_token = create_access_token(identity=str(self.donor_user_1.id))
        self.donor_2_token = create_access_token(identity=str(self.donor_user_2.id))
        self.donor_3_token = create_access_token(identity=str(self.donor_user_3.id))
        self.hospital_a_token = create_access_token(identity=str(self.hospital_a.id))
        self.hospital_b_token = create_access_token(identity=str(self.hospital_b.id))

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        sa = app.extensions["sqlalchemy"]
        sa._app_engines[app][None] = self.original_engine
        self.app_context.pop()

    # -------------------------------------------------------------
    # 1. Donor acceptance alone does not start the 90-day restriction
    # -------------------------------------------------------------
    def test_01_donor_acceptance_alone_does_not_start_90_day_restriction(self):
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital X", status="pending")
        db.session.add(req)
        db.session.commit()

        # Donor accepts request
        res = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "donor_id": self.donor_1.id,
            "request_id": req.id,
            "response": "accepted"
        })
        self.assertEqual(res.status_code, 200)

        donor = db.session.get(Donor, self.donor_1.id)
        # Next eligible date MUST NOT be set by mere acceptance
        self.assertIsNone(donor.next_eligible_date)
        self.assertEqual(donor.days_until_eligible, 0)
        self.assertEqual(req.status, "matched")

    # -------------------------------------------------------------
    # 2. Confirmed donation completion starts the 90-day restriction
    # -------------------------------------------------------------
    def test_02_confirmed_donation_completion_starts_90_day_restriction(self):
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital X", status="matched")
        db.session.add(req)
        db.session.flush()

        history = DonationHistory(donor_id=self.donor_1.id, request_id=req.id, status="accepted")
        db.session.add(history)
        db.session.commit()

        # Admin or Requester confirms completion
        res = self.client.post(f"/api/admin/donations/{history.id}/complete", headers={"Authorization": f"Bearer {self.admin_token}"}, json={
            "units_donated": 1
        })
        self.assertEqual(res.status_code, 200)

        donor = db.session.get(Donor, self.donor_1.id)
        self.assertIsNotNone(donor.next_eligible_date)
        # Cooldown should be ~90 days in future
        self.assertGreater(donor.next_eligible_date, datetime.utcnow() + timedelta(days=88))
        self.assertGreater(donor.days_until_eligible, 80)
        self.assertEqual(donor.total_donations, 1)

    # -------------------------------------------------------------
    # 3. A donor remains unavailable during the restriction
    # -------------------------------------------------------------
    def test_03_donor_remains_unavailable_during_restriction(self):
        # Manually put donor in active 90-day cooldown
        self.donor_1.next_eligible_date = datetime.utcnow() + timedelta(days=45)
        self.donor_1.availability_status = "unavailable"
        db.session.commit()

        # Check model property
        self.assertFalse(self.donor_1.is_available)
        self.assertGreater(self.donor_1.days_until_eligible, 0)

        # Calling /my-donor should reflect unavailability
        res = self.client.get("/my-donor", headers={"Authorization": f"Bearer {self.donor_1_token}"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertFalse(data["is_available"])
        self.assertEqual(data["days_until_eligible"], 45)

    # -------------------------------------------------------------
    # 4. Eligibility is restored after the restriction expires
    # -------------------------------------------------------------
    def test_04_eligibility_restored_after_restriction_expires(self):
        # Set restriction to yesterday (expired)
        self.donor_1.next_eligible_date = datetime.utcnow() - timedelta(days=1)
        self.donor_1.availability_status = "unavailable"
        db.session.commit()

        # Automatically restored without requiring manual admin reactivation
        self.assertTrue(self.donor_1.is_available)
        self.assertEqual(self.donor_1.days_until_eligible, 0)

        # Profile fetch also restores availability_status to 'available'
        self.donor_1.check_and_update_eligibility()
        self.assertEqual(self.donor_1.availability_status, "available")

    # -------------------------------------------------------------
    # 5. Cancelled or unsuccessful donations do not start restriction
    # -------------------------------------------------------------
    def test_05_cancelled_or_unsuccessful_donations_do_not_start_restriction(self):
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital X", status="matched")
        db.session.add(req)
        db.session.flush()

        history = DonationHistory(donor_id=self.donor_1.id, request_id=req.id, status="accepted")
        db.session.add(history)
        self.donor_1.availability_status = "unavailable"
        db.session.commit()

        # Requester cancels request
        res = self.client.post(f"/api/request/{req.id}/cancel", headers={"Authorization": f"Bearer {self.user_a_token}"}, json={
            "reason": "Patient discharged"
        })
        self.assertEqual(res.status_code, 200)

        donor = db.session.get(Donor, self.donor_1.id)
        self.assertIsNone(donor.next_eligible_date)
        self.assertEqual(donor.availability_status, "available")
        self.assertTrue(donor.is_available)

    # -------------------------------------------------------------
    # 6. Incompatible blood groups are excluded from matching
    # -------------------------------------------------------------
    def test_06_incompatible_blood_groups_excluded_from_matching(self):
        # Request for O- (can ONLY receive O-)
        req_o_neg = BloodRequest(user_id=self.user_a.id, blood_group="O-", units=1, location="City Center", status="pending")
        db.session.add(req_o_neg)
        db.session.commit()

        matches = MatchingService.find_matching_donors(req_o_neg)
        matched_donor_ids = [m["donor"].id for m in matches]

        # Donor 2 is O- (compatible), Donor 1 is A+ (incompatible), Donor 3 is B+ (incompatible)
        self.assertIn(self.donor_2.id, matched_donor_ids)
        self.assertNotIn(self.donor_1.id, matched_donor_ids)
        self.assertNotIn(self.donor_3.id, matched_donor_ids)

    # -------------------------------------------------------------
    # 7. Unavailable donors receive no new invitations
    # -------------------------------------------------------------
    def test_07_unavailable_donors_receive_no_new_invitations(self):
        # Donor 2 is O-, make them unavailable
        self.donor_2.availability_status = "unavailable"
        db.session.commit()

        req_o_neg = BloodRequest(user_id=self.user_a.id, blood_group="O-", units=1, location="City Center", status="pending")
        db.session.add(req_o_neg)
        db.session.commit()

        matches = MatchingService.find_matching_donors(req_o_neg)
        self.assertEqual(len(matches), 0)

    # -------------------------------------------------------------
    # 8. Duplicate notifications are prevented
    # -------------------------------------------------------------
    def test_08_duplicate_notifications_prevented(self):
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="City Center", status="pending")
        db.session.add(req)
        db.session.commit()

        # Send first notification
        res1 = notify_donor(self.donor_1, req)
        self.assertEqual(res1.get("status"), "SENT")

        # Second notification for same donor and request must be skipped
        res2 = notify_donor(self.donor_1, req)
        self.assertEqual(res2.get("status"), "DUPLICATE_SKIPPED")

    # -------------------------------------------------------------
    # 9. Simultaneous acceptance does not create duplicate records
    # -------------------------------------------------------------
    def test_09_simultaneous_acceptance_does_not_create_duplicate_records(self):
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital X", status="pending")
        db.session.add(req)
        db.session.commit()

        # First acceptance
        res1 = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "donor_id": self.donor_1.id,
            "request_id": req.id,
            "response": "accepted"
        })
        self.assertEqual(res1.status_code, 200)

        # Second acceptance by same donor or after status is no longer pending
        res2 = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "donor_id": self.donor_1.id,
            "request_id": req.id,
            "response": "accepted"
        })
        self.assertEqual(res2.status_code, 409)

    # -------------------------------------------------------------
    # 10. A requester cannot access another request's donors
    # -------------------------------------------------------------
    def test_10_requester_cannot_access_another_requests_donors(self):
        # Request created by User A
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital X", status="matched")
        db.session.add(req)
        db.session.flush()

        dh = DonationHistory(donor_id=self.donor_1.id, request_id=req.id, status="accepted")
        db.session.add(dh)
        db.session.commit()

        # User B attempts to view User A's accepted donor details
        res = self.client.get(f"/api/request/{req.id}/accepted-donors", headers={"Authorization": f"Bearer {self.user_b_token}"})
        self.assertEqual(res.status_code, 403)

    # -------------------------------------------------------------
    # 11. Donor details are revealed only after valid acceptance
    # -------------------------------------------------------------
    def test_11_donor_details_revealed_only_after_valid_acceptance(self):
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital X", status="pending")
        db.session.add(req)
        db.session.commit()

        # Before acceptance
        res1 = self.client.get(f"/api/request/{req.id}/accepted-donors", headers={"Authorization": f"Bearer {self.user_a_token}"})
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1.get_json()["accepted_donors_count"], 0)

        # After acceptance
        dh = DonationHistory(donor_id=self.donor_1.id, request_id=req.id, status="accepted")
        req.status = "matched"
        db.session.add(dh)
        db.session.commit()

        res2 = self.client.get(f"/api/request/{req.id}/accepted-donors", headers={"Authorization": f"Bearer {self.user_a_token}"})
        self.assertEqual(res2.status_code, 200)
        donors = res2.get_json()["accepted_donors"]
        self.assertEqual(len(donors), 1)
        self.assertEqual(donors[0]["donor_name"], self.donor_user_1.name)
        self.assertEqual(donors[0]["phone"], self.donor_user_1.phone)

    # -------------------------------------------------------------
    # 12. Medical and identity document access requires authorization
    # -------------------------------------------------------------
    def test_12_medical_and_identity_document_access_requires_authorization(self):
        doc = DonorDocument(
            donor_id=self.donor_1.id,
            document_type="identity",
            filename="donor_1_id.pdf",
            original_filename="aadhaar.pdf",
            file_path="uploads/documents/donor_1_id.pdf",
            file_size=1024,
            mime_type="application/pdf",
            review_status="pending_review",
        )
        db.session.add(doc)
        db.session.commit()

        # Donor 2 attempts to download Donor 1's document
        res_unauth = self.client.get(f"/api/documents/{doc.id}/download", headers={"Authorization": f"Bearer {self.donor_2_token}"})
        self.assertEqual(res_unauth.status_code, 403)

    # -------------------------------------------------------------
    # 13. AI uncertainty or medical report results in human review
    # -------------------------------------------------------------
    def test_13_ai_uncertainty_or_medical_document_results_in_human_review(self):
        # AI Safety Rule: Medical documents must ALWAYS result in 'needs_human_review'
        analysis = DocumentService.analyze_document_with_ai(
            text="Blood test report: Hemoglobin 14.5 g/dl. HIV Negative.",
            document_type="medical",
            donor_blood_group="A+"
        )
        self.assertEqual(analysis["review_status"], "needs_human_review")
        self.assertIn("medical personnel", analysis["ai_flags"].lower())

    # -------------------------------------------------------------
    # 14. Ordinary users cannot access admin routes or APIs
    # -------------------------------------------------------------
    def test_14_ordinary_users_cannot_access_admin_routes(self):
        res = self.client.get("/api/admin/stats", headers={"Authorization": f"Bearer {self.user_a_token}"})
        self.assertEqual(res.status_code, 403)

    # -------------------------------------------------------------
    # 15. Administrators can access functions permitted by role
    # -------------------------------------------------------------
    def test_15_administrators_can_access_functions_permitted_by_role(self):
        res = self.client.get("/api/admin/stats", headers={"Authorization": f"Bearer {self.admin_token}"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("total_users", data)
        self.assertIn("total_donors", data)

    # -------------------------------------------------------------
    # 16. Audit records are created for significant administrative actions
    # -------------------------------------------------------------
    def test_16_audit_records_created_for_administrative_actions(self):
        # Admin suspends user
        res = self.client.post(f"/api/admin/users/{self.user_b.id}/status", headers={"Authorization": f"Bearer {self.admin_token}"}, json={
            "status": "suspended",
            "reason": "Test audit compliance"
        })
        self.assertEqual(res.status_code, 200)

        # Verify audit log was created
        audit_entry = AdminAuditLog.query.filter_by(target_id=self.user_b.id, action="user_suspended").first()
        self.assertIsNotNone(audit_entry)
        self.assertEqual(audit_entry.admin_id, self.admin.id)
        self.assertIn("Test audit compliance", audit_entry.details)

    # -------------------------------------------------------------
    # 17. Existing login, registration, blood requests, and ML work
    # -------------------------------------------------------------
    def test_17_existing_login_registration_requests_and_ml_work(self):
        # 1. Register new user
        reg_res = self.client.post("/register", json={
            "name": "New Person",
            "email": "new@test.com",
            "password": "SecretPassword1!",
            "role": "user",
            "phone": "+919999999999"
        })
        self.assertEqual(reg_res.status_code, 201)

        # 2. Login
        login_res = self.client.post("/login", json={
            "email": "new@test.com",
            "password": "SecretPassword1!"
        })
        self.assertEqual(login_res.status_code, 200)
        token = login_res.get_json()["access_token"]

        # 3. Request blood
        req_res = self.client.post("/request-blood", headers={"Authorization": f"Bearer {token}"}, json={
            "blood_group": "A+",
            "units": 2,
            "location": "St. Johns Hospital",
            "latitude": 12.9716,
            "longitude": 77.5946,
            "priority": "high"
        })
        self.assertEqual(req_res.status_code, 201)

        # 4. ML prediction works
        prob = predict_acceptance(age=25, distance=3.5, last_donation_days=180)
        self.assertIsInstance(prob, float)
        self.assertGreaterEqual(prob, 0.0)
        self.assertLessEqual(prob, 100.0)

    # -------------------------------------------------------------
    # 18. Newly registered donor has no cooldown
    # -------------------------------------------------------------
    def test_18_newly_registered_donor_has_no_cooldown(self):
        donor = db.session.get(Donor, self.donor_1.id)
        self.assertIsNone(donor.next_eligible_date)
        self.assertEqual(donor.days_until_eligible, 0)
        self.assertTrue(donor.is_available)
        cooldown = donor.cooldown_status
        self.assertFalse(cooldown["in_cooldown"])
        self.assertEqual(cooldown["remaining_days"], 0)

    # -------------------------------------------------------------
    # 19. Creating a request does not start a cooldown
    # -------------------------------------------------------------
    def test_19_creating_request_does_not_start_cooldown(self):
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="General Hospital", status="pending")
        db.session.add(req)
        db.session.commit()

        donor = db.session.get(Donor, self.donor_1.id)
        self.assertIsNone(donor.next_eligible_date)
        self.assertEqual(donor.days_until_eligible, 0)
        self.assertTrue(donor.is_available)

    # -------------------------------------------------------------
    # 20. Unauthorized completion attempt is rejected
    # -------------------------------------------------------------
    def test_20_unauthorized_completion_attempt_is_rejected(self):
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital X", status="matched")
        db.session.add(req)
        db.session.flush()

        history = DonationHistory(donor_id=self.donor_1.id, request_id=req.id, status="accepted")
        db.session.add(history)
        db.session.commit()

        # Donor attempts to confirm their own completion -> rejected with 403
        res = self.client.post(f"/api/request/donation/{history.id}/complete", headers={"Authorization": f"Bearer {self.donor_1_token}"})
        self.assertEqual(res.status_code, 403)

        # Unrelated user B attempts to confirm completion -> rejected with 403
        res_b = self.client.post(f"/api/request/donation/{history.id}/complete", headers={"Authorization": f"Bearer {self.user_b_token}"})
        self.assertEqual(res_b.status_code, 403)

    # -------------------------------------------------------------
    # 21. Repeated completion calls do not duplicate or extend cooldown
    # -------------------------------------------------------------
    def test_21_repeated_completion_calls_prevented(self):
        req = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital X", status="matched")
        db.session.add(req)
        db.session.flush()

        history = DonationHistory(donor_id=self.donor_1.id, request_id=req.id, status="accepted")
        db.session.add(history)
        db.session.commit()

        # First completion by admin
        res1 = self.client.post(f"/api/admin/donations/{history.id}/complete", headers={"Authorization": f"Bearer {self.admin_token}"})
        self.assertEqual(res1.status_code, 200)

        donor = db.session.get(Donor, self.donor_1.id)
        first_eligible_date = donor.next_eligible_date
        first_total_donations = donor.total_donations

        # Repeated completion call -> must be rejected with 400
        res2 = self.client.post(f"/api/admin/donations/{history.id}/complete", headers={"Authorization": f"Bearer {self.admin_token}"})
        self.assertEqual(res2.status_code, 400)

        # Verify no extension or duplicate donation counter
        donor_after = db.session.get(Donor, self.donor_1.id)
        self.assertEqual(donor_after.next_eligible_date, first_eligible_date)
        self.assertEqual(donor_after.total_donations, first_total_donations)

    # -------------------------------------------------------------
    # 22. Multiple completed donations use the most recent legitimate completion
    # -------------------------------------------------------------
    def test_22_multiple_completed_donations_use_most_recent(self):
        req1 = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital X", status="completed")
        req2 = BloodRequest(user_id=self.user_a.id, blood_group="A+", units=1, location="Hospital Y", status="completed")
        db.session.add_all([req1, req2])
        db.session.flush()

        # Older completion (100 days ago -> cooldown expired)
        dh1 = DonationHistory(
            donor_id=self.donor_1.id,
            request_id=req1.id,
            status="completed",
            completed_at=datetime.utcnow() - timedelta(days=100),
            completed_by_id=self.admin.id,
            units_donated=1
        )
        # Newer completion (10 days ago -> cooldown active ~80 days remaining)
        dh2 = DonationHistory(
            donor_id=self.donor_1.id,
            request_id=req2.id,
            status="completed",
            completed_at=datetime.utcnow() - timedelta(days=10),
            completed_by_id=self.admin.id,
            units_donated=1
        )
        db.session.add_all([dh1, dh2])
        db.session.commit()

        # CooldownService should calculate based on dh2 (10 days ago)
        cooldown = self.donor_1.cooldown_status
        self.assertTrue(cooldown["in_cooldown"])
        self.assertGreater(cooldown["remaining_days"], 75)
        self.assertLessEqual(cooldown["remaining_days"], 81)

    # -------------------------------------------------------------
    # 23. Donor cannot bypass cooldown through availability API
    # -------------------------------------------------------------
    def test_23_donor_cannot_bypass_cooldown_via_availability_api(self):
        # Put donor in active cooldown
        self.donor_1.next_eligible_date = datetime.utcnow() + timedelta(days=60)
        self.donor_1.availability_status = "unavailable"
        db.session.commit()

        # Attempt to post availability_status = "available"
        res = self.client.post("/api/donor/availability", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "availability_status": "available"
        })
        self.assertEqual(res.status_code, 400)
        data = res.get_json()
        self.assertIn("90-day", data["error"].lower())

        # Verify donor remains unavailable
        donor = db.session.get(Donor, self.donor_1.id)
        self.assertEqual(donor.availability_status, "unavailable")
        self.assertFalse(donor.is_available)

    # -------------------------------------------------------------
    # 24. Donor Dashboard API endpoints function correctly
    # -------------------------------------------------------------
    def test_24_donor_dashboard_api_endpoints(self):
        # 1. Profile retrieval
        prof_res = self.client.get("/api/donor/profile", headers={"Authorization": f"Bearer {self.donor_1_token}"})
        self.assertEqual(prof_res.status_code, 200)
        prof = prof_res.get_json()
        self.assertEqual(prof["donor_id"], self.donor_1.id)
        self.assertEqual(prof["blood_group"], "A+")

        # 2. Profile update (phone & location)
        up_res = self.client.put("/api/donor/profile", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "phone": "+919888877777",
            "location": "Bangalore South",
            "age": 29
        })
        self.assertEqual(up_res.status_code, 200)
        donor = db.session.get(Donor, self.donor_1.id)
        self.assertEqual(donor.location, "Bangalore South")
        self.assertEqual(donor.age, 29)

        # 3. History retrieval
        hist_res = self.client.get("/api/donor/history", headers={"Authorization": f"Bearer {self.donor_1_token}"})
        self.assertEqual(hist_res.status_code, 200)
        hist = hist_res.get_json()
        self.assertIn("history", hist)

        # 4. Requests retrieval
        req_res = self.client.get("/api/donor/requests", headers={"Authorization": f"Bearer {self.donor_1_token}"})
        self.assertEqual(req_res.status_code, 200)

        # 5. Notifications retrieval
        notif_res = self.client.get("/api/donor/notifications", headers={"Authorization": f"Bearer {self.donor_1_token}"})
        self.assertEqual(notif_res.status_code, 200)

        # 6. Unauthorized access (unauthenticated requests rejected with 401)
        unauth_prof = self.client.get("/api/donor/profile")
        self.assertEqual(unauth_prof.status_code, 401)
        unauth_avail = self.client.get("/api/donor/availability")
        self.assertEqual(unauth_avail.status_code, 401)
        unauth_hist = self.client.get("/api/donor/history")
        self.assertEqual(unauth_hist.status_code, 401)
        unauth_req = self.client.get("/api/donor/requests")
        self.assertEqual(unauth_req.status_code, 401)
        unauth_notif = self.client.get("/api/donor/notifications")
        self.assertEqual(unauth_notif.status_code, 401)

    # -------------------------------------------------------------
    # 25. Hospital Dashboard Authorization and RBAC
    # -------------------------------------------------------------
    def test_25_hospital_dashboard_authorization_and_rbac(self):
        # 1. Hospital user allowed
        res = self.client.get("/api/hospital/overview", headers={"Authorization": f"Bearer {self.hospital_a_token}"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["facility_name"], "Apollo Hospital")

        # 2. Admin allowed
        admin_res = self.client.get("/api/hospital/overview", headers={"Authorization": f"Bearer {self.admin_token}"})
        self.assertEqual(admin_res.status_code, 200)

        # 3. Donor rejected (403 Forbidden)
        donor_res = self.client.get("/api/hospital/overview", headers={"Authorization": f"Bearer {self.donor_1_token}"})
        self.assertEqual(donor_res.status_code, 403)

        # 4. Ordinary user rejected (403 Forbidden)
        user_res = self.client.get("/api/hospital/overview", headers={"Authorization": f"Bearer {self.user_a_token}"})
        self.assertEqual(user_res.status_code, 403)

        # 5. Unauthenticated request rejected (401 Unauthorized)
        unauth_res = self.client.get("/api/hospital/overview")
        self.assertEqual(unauth_res.status_code, 401)

    # -------------------------------------------------------------
    # 26. Cross-Hospital Isolation and Ownership Enforcement
    # -------------------------------------------------------------
    def test_26_cross_hospital_isolation_and_ownership_enforcement(self):
        # Hospital A creates request
        create_res = self.client.post("/api/hospital/requests", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={
            "blood_group": "A+",
            "units": 2,
            "priority": "emergency",
            "location": "Apollo Hospital ICU",
            "latitude": 12.9716,
            "longitude": 77.5946
        })
        self.assertEqual(create_res.status_code, 201)
        req_id = create_res.get_json()["request_id"]

        # Hospital A can inspect its own request
        detail_res = self.client.get(f"/api/hospital/requests/{req_id}", headers={"Authorization": f"Bearer {self.hospital_a_token}"})
        self.assertEqual(detail_res.status_code, 200)

        # Hospital B attempts to inspect Hospital A's request -> 403 Forbidden
        hosp_b_detail = self.client.get(f"/api/hospital/requests/{req_id}", headers={"Authorization": f"Bearer {self.hospital_b_token}"})
        self.assertEqual(hosp_b_detail.status_code, 403)

        # Hospital B attempts to cancel Hospital A's request -> 403 Forbidden
        hosp_b_cancel = self.client.post(f"/api/hospital/requests/{req_id}/cancel", headers={"Authorization": f"Bearer {self.hospital_b_token}"}, json={
            "reason": "Unauthorized malicious cancellation attempt"
        })
        self.assertEqual(hosp_b_cancel.status_code, 403)

        # Hospital B list of requests must NOT contain Hospital A's request
        hosp_b_list = self.client.get("/api/hospital/requests", headers={"Authorization": f"Bearer {self.hospital_b_token}"})
        self.assertEqual(hosp_b_list.status_code, 200)
        req_ids_b = [r["id"] for r in hosp_b_list.get_json()["requests"]]
        self.assertNotIn(req_id, req_ids_b)

    # -------------------------------------------------------------
    # 27. Hospital Request Creation Validation, Matching, and Cooldown
    # -------------------------------------------------------------
    def test_27_hospital_request_creation_matching_and_cooldown(self):
        # 1. Validation: invalid blood group
        bad_bg = self.client.post("/api/hospital/requests", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={
            "blood_group": "INVALID",
            "units": 1,
            "location": "Apollo Ward"
        })
        self.assertEqual(bad_bg.status_code, 400)

        # 2. Validation: invalid units
        bad_units = self.client.post("/api/hospital/requests", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={
            "blood_group": "A+",
            "units": 0,
            "location": "Apollo Ward"
        })
        self.assertEqual(bad_units.status_code, 400)

        # 3. Reject incomplete coordinate pairs
        bad_latitude = self.client.post(
            "/api/hospital/requests",
            headers={"Authorization": f"Bearer {self.hospital_a_token}"},
            json={
                "blood_group": "A+",
                "units": 1,
                "location": "Apollo Ward",
                "latitude": 12.9716
            }
        )
        self.assertEqual(bad_latitude.status_code, 400)

        bad_longitude = self.client.post(
            "/api/hospital/requests",
            headers={"Authorization": f"Bearer {self.hospital_a_token}"},
            json={
                "blood_group": "A+",
                "units": 1,
                "location": "Apollo Ward",
                "longitude": 77.5946
            }
        )
        self.assertEqual(bad_longitude.status_code, 400)

        # 4. Create valid emergency request
        res = self.client.post("/api/hospital/requests", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={
            "blood_group": "A+",
            "units": 3,
            "priority": "emergency",
            "location": "Apollo Emergency Room",
            "latitude": 12.9716,
            "longitude": 77.5946
        })
        self.assertEqual(res.status_code, 201)
        req_id = res.get_json()["request_id"]

        # 4. Donor 1 (A+) is eligible and not in cooldown -> matching finds Donor 1
        match_res = self.client.post(f"/api/hospital/requests/{req_id}/match", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={
            "max_distance_km": 30
        })
        self.assertEqual(match_res.status_code, 200)
        candidates = match_res.get_json()["candidates"]
        candidate_ids = [c["donor_id"] for c in candidates]
        self.assertIn(self.donor_1.id, candidate_ids)

        # 5. Place Donor 1 into 90-day cooldown -> matching must now EXCLUDE Donor 1
        self.donor_1.next_eligible_date = datetime.utcnow() + timedelta(days=60)
        self.donor_1.availability_status = "unavailable"
        db.session.commit()

        rematch_res = self.client.post(f"/api/hospital/requests/{req_id}/match", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={
            "max_distance_km": 30
        })
        rematch_candidates = rematch_res.get_json()["candidates"]
        rematch_ids = [c["donor_id"] for c in rematch_candidates]
        self.assertNotIn(self.donor_1.id, rematch_ids)

    # -------------------------------------------------------------
    # 28. Hospital Donation Completion and 90-Day Cooldown Activation
    # -------------------------------------------------------------
    def test_28_hospital_donation_completion_and_cooldown_activation(self):
        # 1. Hospital creates request
        req = BloodRequest(user_id=self.hospital_a.id, blood_group="B+", units=1, location="Apollo Ward 5", status="pending")
        db.session.add(req)
        db.session.commit()

        # 2. Donor 3 (B+) accepts request
        accept_res = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_3_token}"}, json={
            "donor_id": self.donor_3.id,
            "request_id": req.id,
            "response": "accepted"
        })
        self.assertEqual(accept_res.status_code, 200)

        # Get donation history id
        dh = DonationHistory.query.filter_by(request_id=req.id, status="accepted").first()
        self.assertIsNotNone(dh)

        # 3. Hospital B attempts to complete Hospital A's donation -> 403 Forbidden
        hosp_b_complete = self.client.post(f"/api/hospital/donations/{dh.id}/complete", headers={"Authorization": f"Bearer {self.hospital_b_token}"}, json={})
        self.assertEqual(hosp_b_complete.status_code, 403)

        # 4. Hospital A confirms completion -> 200 OK
        hosp_a_complete = self.client.post(f"/api/hospital/donations/{dh.id}/complete", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={
            "notes": "Donation verified and blood safely processed into blood bank storage.",
            "units_donated": 1
        })
        self.assertEqual(hosp_a_complete.status_code, 200)
        data = hosp_a_complete.get_json()
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["cooldown_days"], 90)

        # 5. Verify Donor 3 is immediately in 90-day cooldown
        donor_3_check = db.session.get(Donor, self.donor_3.id)
        self.assertEqual(donor_3_check.availability_status, "unavailable")
        self.assertFalse(donor_3_check.is_available)
        cooldown_details = CooldownService.get_cooldown_details(donor_3_check)
        self.assertTrue(cooldown_details["in_cooldown"])
        self.assertIn(cooldown_details["remaining_days"], [89, 90])

        # 6. Duplicate completion rejected (400 Bad Request)
        dup_complete = self.client.post(f"/api/hospital/donations/{dh.id}/complete", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={})
        self.assertEqual(dup_complete.status_code, 400)

    # -------------------------------------------------------------
    # 29. Two-Stage Matching: Stage A Strict Filtering & Explainable Fallback
    # -------------------------------------------------------------
    def test_29_two_stage_matching_stage_a_strict_filtering_and_fallback(self):
        from ml.donor_prediction import calculate_deterministic_fallback, predict_acceptance_details
        from utils.distance import calculate_distance

        # 1. Geographic distance handles invalid and None coordinates safely
        self.assertIsNone(calculate_distance(None, 77.5946, 12.9716, 77.5946))
        self.assertIsNone(calculate_distance(95.0, 77.5946, 12.9716, 77.5946))  # Invalid latitude > 90
        dist = calculate_distance(12.9716, 77.5946, 12.9720, 77.5950)
        self.assertIsNotNone(dist)
        self.assertTrue(dist < 1.0)  # ~60 meters

        # 2. Deterministic fallback test
        fallback = calculate_deterministic_fallback(age=30, distance=5.0, last_donation_days=180)
        self.assertFalse(fallback["is_ml_predicted"])
        self.assertEqual(fallback["method"], "DeterministicProximityHeuristic")
        self.assertTrue(20.0 <= fallback["acceptance_probability"] <= 100.0)

        # 3. Request with no compatible donors returns an honest empty list
        # O- can only receive from O-. Let's make donor_2 (O-) unavailable
        self.donor_2.availability_status = "unavailable"
        db.session.commit()

        req_o_neg = BloodRequest(user_id=self.hospital_a.id, blood_group="O-", units=1, location="City Center", status="pending")
        db.session.add(req_o_neg)
        db.session.commit()

        matches = MatchingService.find_matching_donors(req_o_neg)
        self.assertEqual(len(matches), 0)

        # Restore donor 2
        self.donor_2.availability_status = "available"
        db.session.commit()

    # -------------------------------------------------------------
    # -------------------------------------------------------------
    # 30. Automatic dispatch requires valid coordinates within radius
    # -------------------------------------------------------------
    def test_30_automatic_matching_requires_coordinates_within_25km(self):
        # Keep only the A+ donor eligible for this isolated test.
        self.donor_2.availability_status = "unavailable"
        db.session.commit()

        req = BloodRequest(
            user_id=self.hospital_a.id,
            blood_group="A+",
            units=1,
            location="City Center",
            latitude=12.9716,
            longitude=77.5946,
            status="pending",
        )
        db.session.add(req)
        db.session.commit()

        def automatic_matches():
            return MatchingService.find_matching_donors(
                req,
                max_distance_km=25,
                require_coordinates=True,
            )

        # A compatible donor with valid coordinates inside 25 km is included.
        matches = automatic_matches()
        self.assertIn(self.donor_1.id, [m["donor"].id for m in matches])

        # A donor outside 25 km is excluded.
        self.donor_1.latitude = 13.5
        self.donor_1.longitude = 77.5946
        db.session.commit()
        matches = automatic_matches()
        self.assertNotIn(self.donor_1.id, [m["donor"].id for m in matches])

        # A donor with missing coordinates is excluded.
        self.donor_1.latitude = None
        self.donor_1.longitude = None
        db.session.commit()
        matches = automatic_matches()
        self.assertNotIn(self.donor_1.id, [m["donor"].id for m in matches])

    # 30. Emergency Dispatch Safety and Inactive Request Protection
    # -------------------------------------------------------------
    def test_30_emergency_dispatch_safety_and_cancelled_request_protection(self):
        # 1. Cancelled request cannot dispatch notifications
        cancelled_req = BloodRequest(user_id=self.hospital_a.id, blood_group="A+", units=1, location="City Center", status="cancelled")
        db.session.add(cancelled_req)
        db.session.commit()

        res_cancelled = notify_donor(self.donor_1, cancelled_req)
        self.assertEqual(res_cancelled.get("status"), "REQUEST_INACTIVE_SKIPPED")

        # 2. Donor placed in 90-day cooldown between match calculation and dispatch is blocked
        active_req = BloodRequest(user_id=self.hospital_a.id, blood_group="A+", units=1, location="City Center", status="pending")
        db.session.add(active_req)
        db.session.commit()

        # Place donor 1 into cooldown
        self.donor_1.next_eligible_date = datetime.utcnow() + timedelta(days=75)
        self.donor_1.availability_status = "unavailable"
        db.session.commit()

        res_cooldown = notify_donor(self.donor_1, active_req)
        self.assertEqual(res_cooldown.get("status"), "UNAVAILABLE_SKIPPED")

        # 3. Privacy: Matching endpoint does NOT expose donor phone or exact coordinates in candidates list
        self.donor_1.next_eligible_date = None
        self.donor_1.availability_status = "available"
        db.session.commit()

        match_res = self.client.post(f"/api/hospital/requests/{active_req.id}/match", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={
            "max_distance_km": 50
        })
        self.assertEqual(match_res.status_code, 200)
        candidates = match_res.get_json()["candidates"]
        self.assertTrue(len(candidates) > 0)
        for c in candidates:
            # Must not contain private personal phone or home latitude/longitude
            self.assertNotIn("phone", c)
            self.assertNotIn("latitude", c)
            self.assertNotIn("longitude", c)
            self.assertIn("contact_status", c)

    # -------------------------------------------------------------
    # 31. Complete blood compatibility matrix (all 64 combinations)
    # -------------------------------------------------------------
    def test_31_complete_blood_compatibility_matrix_all_combinations(self):
        from utils.blood_compatibility import is_compatible, COMPATIBILITY
        all_groups = ["O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"]

        for rec in all_groups:
            allowed = COMPATIBILITY[rec]
            for don in all_groups:
                expected = don in allowed
                self.assertEqual(
                    is_compatible(don, rec),
                    expected,
                    f"Compatibility mismatch for donor {don} -> recipient {rec}"
                )

        # Invalid, malformed, or missing groups safely rejected
        self.assertFalse(is_compatible("INVALID", "O-"))
        self.assertFalse(is_compatible("O-", "UNKNOWN"))
        self.assertFalse(is_compatible(None, "A+"))
        self.assertFalse(is_compatible("B+", None))
        self.assertFalse(is_compatible("", ""))

    # -------------------------------------------------------------
    # 32. Concurrent & double-allocation prevention
    # -------------------------------------------------------------
    def test_32_concurrent_and_double_allocation_prevention(self):
        # Create Request 1 and Request 2
        req1 = BloodRequest(user_id=self.hospital_a.id, blood_group="A+", units=1, location="Clinic 1", status="pending")
        req2 = BloodRequest(user_id=self.hospital_a.id, blood_group="A+", units=1, location="Clinic 2", status="pending")
        db.session.add_all([req1, req2])
        db.session.commit()

        # Donor 1 accepts Request 1
        res1 = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "donor_id": self.donor_1.id,
            "request_id": req1.id,
            "response": "accepted"
        })
        self.assertEqual(res1.status_code, 200)

        # Donor 1 attempts to accept Request 1 again -> 409 Conflict
        res_repeat = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "donor_id": self.donor_1.id,
            "request_id": req1.id,
            "response": "accepted"
        })
        self.assertEqual(res_repeat.status_code, 409)

        # Donor 1 attempts to accept conflicting Request 2 while Request 1 is in progress -> 409 Conflict
        res2 = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "donor_id": self.donor_1.id,
            "request_id": req2.id,
            "response": "accepted"
        })
        self.assertEqual(res2.status_code, 409)

    # -------------------------------------------------------------
    # 33. Pre-acceptance candidate privacy payload audit
    # -------------------------------------------------------------
    def test_33_pre_acceptance_candidate_privacy_payload_audit(self):
        req = BloodRequest(
            user_id=self.hospital_a.id,
            blood_group="A+",
            units=1,
            location="City General",
            latitude=12.9716,
            longitude=77.5946,
            status="pending"
        )
        db.session.add(req)
        db.session.commit()

        # Check hospital matching candidates payload
        match_res = self.client.post(f"/api/hospital/requests/{req.id}/match", headers={"Authorization": f"Bearer {self.hospital_a_token}"})
        self.assertEqual(match_res.status_code, 200)
        candidates = match_res.get_json()["candidates"]

        for cand in candidates:
            # Sensitive fields must NEVER appear in pre-acceptance candidate preview
            self.assertNotIn("name", cand)
            self.assertNotIn("phone", cand)
            self.assertNotIn("email", cand)
            self.assertNotIn("latitude", cand)
            self.assertNotIn("longitude", cand)
            self.assertNotIn("aadhaar_number", cand)
            self.assertIn("composite_rank_score", cand)
            self.assertIn("is_ml_predicted", cand)

    # -------------------------------------------------------------
    # 34. Distance coordinate bounds and invalid input handling
    # -------------------------------------------------------------
    def test_34_distance_coordinate_bounds_and_invalid_inputs(self):
        from utils.distance import calculate_distance

        # Valid coordinates: Bangalore Central to Koramangala (~5.2 km)
        valid_dist = calculate_distance(12.9716, 77.5946, 12.9352, 77.6245)
        self.assertIsNotNone(valid_dist)
        self.assertAlmostEqual(valid_dist, 5.2, delta=1.5)

        # Out-of-bounds latitude (>90 or <-90)
        self.assertIsNone(calculate_distance(91.0, 77.5946, 12.9352, 77.6245))
        self.assertIsNone(calculate_distance(-95.0, 77.5946, 12.9352, 77.6245))

        # Out-of-bounds longitude (>180 or <-180)
        self.assertIsNone(calculate_distance(12.9716, 185.0, 12.9352, 77.6245))
        self.assertIsNone(calculate_distance(12.9716, -190.0, 12.9352, 77.6245))

        # Missing / None values
        self.assertIsNone(calculate_distance(None, 77.5946, 12.9352, 77.6245))
        self.assertIsNone(calculate_distance(12.9716, None, 12.9352, 77.6245))

        # Non-numeric string inputs
        self.assertIsNone(calculate_distance("invalid", 77.5946, 12.9352, 77.6245))

    # -------------------------------------------------------------
    # 35. Duplicate acceptance and concurrent row-locking rejection
    # -------------------------------------------------------------
    def test_35_duplicate_acceptance_concurrent_locking_rejection(self):
        req = BloodRequest(
            user_id=self.hospital_a.id,
            blood_group="A+",
            units=1,
            location="Apollo Hospital",
            status="pending"
        )
        db.session.add(req)
        db.session.commit()

        # Donor 1 accepts the pending request
        res1 = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "donor_id": self.donor_1.id,
            "request_id": req.id,
            "response": "accepted"
        })
        self.assertEqual(res1.status_code, 200)

        # Donor 3 attempts to accept the SAME request concurrently
        # Because request is now in 'matched' status, it must be rejected with 409 Conflict
        res2 = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_3_token}"}, json={
            "donor_id": self.donor_3.id,
            "request_id": req.id,
            "response": "accepted"
        })
        self.assertEqual(res2.status_code, 409)
        self.assertIn("no longer pending", res2.get_json()["error"])

    # -------------------------------------------------------------
    # 36. Conflicting active allocations for same donor rejected
    # -------------------------------------------------------------
    def test_36_conflicting_active_allocations_for_same_donor_rejected(self):
        req1 = BloodRequest(user_id=self.hospital_a.id, blood_group="A+", units=1, location="Ward 1", status="pending")
        req2 = BloodRequest(user_id=self.hospital_a.id, blood_group="A+", units=1, location="Ward 2", status="pending")
        db.session.add_all([req1, req2])
        db.session.commit()

        # Donor 1 accepts Ward 1 request
        res1 = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "donor_id": self.donor_1.id,
            "request_id": req1.id,
            "response": "accepted"
        })
        self.assertEqual(res1.status_code, 200)

        # Donor 1 attempts to accept Ward 2 request while Ward 1 is active -> 409 Conflict
        res2 = self.client.post("/donor-response", headers={"Authorization": f"Bearer {self.donor_1_token}"}, json={
            "donor_id": self.donor_1.id,
            "request_id": req2.id,
            "response": "accepted"
        })
        self.assertEqual(res2.status_code, 409)

    # -------------------------------------------------------------
    # 37. Duplicate donation completion row-locking idempotent
    # -------------------------------------------------------------
    def test_37_duplicate_donation_completion_row_locking_idempotent(self):
        req = BloodRequest(user_id=self.hospital_a.id, blood_group="A+", units=1, location="ICU", status="matched")
        db.session.add(req)
        db.session.flush()

        history = DonationHistory(donor_id=self.donor_1.id, request_id=req.id, status="accepted")
        db.session.add(history)
        db.session.commit()

        initial_donations = self.donor_1.total_donations or 0

        # First completion confirmation
        res1 = self.client.post(f"/api/request/donation/{history.id}/complete", headers={"Authorization": f"Bearer {self.hospital_a_token}"})
        self.assertEqual(res1.status_code, 200)

        donor_after_1 = db.session.get(Donor, self.donor_1.id)
        self.assertEqual(donor_after_1.total_donations, initial_donations + 1)
        self.assertIsNotNone(donor_after_1.next_eligible_date)
        first_cooldown_date = donor_after_1.next_eligible_date

        # Immediate duplicate completion call (simulating concurrent click or double submit)
        res2 = self.client.post(f"/api/request/donation/{history.id}/complete", headers={"Authorization": f"Bearer {self.hospital_a_token}"})
        self.assertEqual(res2.status_code, 400)
        self.assertIn("already been marked as completed", res2.get_json()["error"])

        # State must remain uncorrupted: donation count NOT incremented twice, cooldown date unchanged
        donor_after_2 = db.session.get(Donor, self.donor_1.id)
        self.assertEqual(donor_after_2.total_donations, initial_donations + 1)
        self.assertEqual(donor_after_2.next_eligible_date, first_cooldown_date)

    # -------------------------------------------------------------
    # 38. Cancelled request completion rejected
    # -------------------------------------------------------------
    def test_38_cancelled_request_completion_rejected(self):
        req = BloodRequest(user_id=self.hospital_a.id, blood_group="A+", units=1, location="Clinic", status="matched")
        db.session.add(req)
        db.session.flush()

        history = DonationHistory(donor_id=self.donor_1.id, request_id=req.id, status="accepted")
        db.session.add(history)
        db.session.commit()

        # Cancel request
        cancel_res = self.client.post(f"/api/request/{req.id}/cancel", headers={"Authorization": f"Bearer {self.hospital_a_token}"}, json={
            "reason": "Emergency solved"
        })
        self.assertEqual(cancel_res.status_code, 200)

        # Attempt to confirm donation on cancelled request -> 400 Bad Request
        comp_res = self.client.post(f"/api/request/donation/{history.id}/complete", headers={"Authorization": f"Bearer {self.hospital_a_token}"})
        self.assertEqual(comp_res.status_code, 400)

        # Cooldown must NOT be active
        donor = db.session.get(Donor, self.donor_1.id)
        self.assertEqual(donor.days_until_eligible, 0)

    # -------------------------------------------------------------
    # 39. Notification atomic deduplication reservation
    # -------------------------------------------------------------
    def test_39_notification_atomic_deduplication_reservation(self):
        from services.notification_services import notify_donor
        req = BloodRequest(user_id=self.hospital_a.id, blood_group="A+", units=1, location="City Lab", status="pending")
        db.session.add(req)
        db.session.commit()

        # First dispatch: succeeds
        res1 = notify_donor(self.donor_1, req)
        self.assertEqual(res1.get("status"), "SENT")

        # Second dispatch (concurrent worker or duplicate click): skipped via unique reservation
        res2 = notify_donor(self.donor_1, req)
        self.assertEqual(res2.get("status"), "DUPLICATE_SKIPPED")

        # Database must contain exactly 1 notification record
        count = DonorNotification.query.filter_by(donor_id=self.donor_1.id, request_id=req.id).count()
        self.assertEqual(count, 1)

        # -------------------------------------------------------------
    # 40. Voice service must not modify a shared dispatch record
    # -------------------------------------------------------------
    def test_40_voice_mock_preserves_shared_dispatch_record(self):
        from services.voice_service import make_voice_call

        req = BloodRequest(
            user_id=self.hospital_a.id,
            blood_group="A+",
            units=1,
            location="City Lab",
            status="pending",
        )
        db.session.add(req)
        db.session.flush()

        record = DonorNotification(
            donor_id=self.donor_1.id,
            request_id=req.id,
            notification_type="dispatch",
            delivery_status="dispatching",
            error_message="Preserve this dispatch error",
        )
        db.session.add(record)
        db.session.commit()

        result = make_voice_call(
            donor=self.donor_1,
            blood_request=req,
            mock_mode=True,
            notification_record=record,
        )

        db.session.refresh(record)

        self.assertEqual(result.get("status"), "MOCKED")
        self.assertEqual(record.delivery_status, "dispatching")
        self.assertEqual(
            record.error_message,
            "Preserve this dispatch error",
        )

        # -------------------------------------------------------------
    # 41. Preserve both SMS and voice errors in dispatch record
    # -------------------------------------------------------------
    def test_41_dispatch_preserves_sms_and_voice_errors(self):
        from unittest.mock import patch
        from config import Config

        req = BloodRequest(
            user_id=self.hospital_a.id,
            blood_group="A+",
            units=1,
            location="City Lab",
            status="pending",
        )
        db.session.add(req)
        db.session.commit()

        with (
            patch("services.notification_services.Config.TWILIO_MOCK_MODE", False),
            patch(
                "services.notification_services.client"
            ) as mock_sms_client,
            patch(
                "services.voice_service.make_voice_call",
                create=True,
            ) as mock_voice,
        ):
            mock_sms_client.messages.create.side_effect = Exception(
                "SMS test failure"
            )

            mock_voice.return_value = {
                "status": "FAILED",
                "call_sid": None,
                "error": "Voice test failure",
            }

            result = notify_donor(self.donor_1, req)

        record = DonorNotification.query.filter_by(
            donor_id=self.donor_1.id,
            request_id=req.id,
            notification_type="dispatch",
        ).one()

        self.assertEqual(record.delivery_status, "failed")
        self.assertIn("SMS: SMS test failure", record.error_message)
        self.assertIn("Voice: Voice test failure", record.error_message)
        self.assertEqual(result.get("sms_status"), "FAILED")
        self.assertEqual(result.get("voice_status"), "FAILED")


if __name__ == "__main__":
    unittest.main()


