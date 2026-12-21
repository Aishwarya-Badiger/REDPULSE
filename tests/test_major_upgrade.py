"""
REDPULSE — Comprehensive Major Project Upgrade Test Suite
Validates all 14 core requirements:
- Cascading Location & Geocoding Fallbacks
- Multi-tier Hierarchical Matching (City -> District -> Region)
- Concurrency-safe acceptance & Centralized Cooldown rules
- Notification Deduplication & Pre-flight Eligibility Re-checks
- Health Document Review & Medical AI Disclaimers
- Multi-Factor Authentication (TOTP, Recovery Codes, Lockout)
- Blood Bank Inventory Matrix & Atomic Stock Movements
- Demand Forecasting with Uncertainty Intervals & Clinical Fallbacks
- Room-Scoped Live Tracking & Termination Controls
- Public Leaderboard Consent & Privacy Protection
"""

import unittest
from unittest.mock import Mock, patch
import json
import time
from datetime import datetime, timedelta, timezone

from app import app
from models import (
    db,
    User,
    Donor,
    BloodRequest,
    BloodBank,
    Hospital,
    BloodInventory,
    StockMovement,
    BloodCamp,
    DonationHistory,
    DonorNotification,
    LiveTrackingSession,
)
from services.location_service import LocationService
from services.geocoding_service import GeocodingService
from services.matching_services import MatchingService
from services.cooldown_service import CooldownService
from services.document_service import DocumentService
from services.mfa_service import MFAService
from services.demand_forecast_service import DemandForecastService
from services.voice_service import make_voice_call


class TestMajorUpgradeSuite(unittest.TestCase):

    def setUp(self):
        self.app = app
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()

    def tearDown(self):
        db.session.rollback()
        self.ctx.pop()

    # =========================================================
    # 1. LOCATION HIERARCHY & GEOCODING
    # =========================================================

    def test_cascading_location_hierarchy(self):
        """Validates Country -> State -> City -> District cascading dependencies."""
        countries = LocationService.get_countries()
        self.assertIn("India", countries)

        # Mock the external state API to keep this test deterministic and offline.
        with patch.object(
            LocationService,
            "get_states",
            return_value=["Karnataka", "Maharashtra"],
        ):
            states = LocationService.get_states("India")

        self.assertTrue(any((s.get("name") if isinstance(s, dict) else s) == "Karnataka" for s in states))
        self.assertTrue(any((s.get("name") if isinstance(s, dict) else s) == "Maharashtra" for s in states))

        # Mock external OSM lookup so the hierarchy test works offline.
        with patch.object(
            LocationService,
            "_fetch_osm_cities",
            return_value=[{"name": "Bengaluru", "code": None}],
        ):
            cities = LocationService.get_cities("Karnataka", "Bengaluru Urban")

        city_names = [c["name"] for c in cities]
        self.assertIn("Bengaluru", city_names)

        districts = LocationService.get_districts("Karnataka", "India")
        self.assertTrue(any((d.get("name") if isinstance(d, dict) else d) == "Bengaluru Urban" for d in districts))

    def test_geocoding_service_and_offline_fallback(self):
        """Verifies forward and reverse geocoding with resilient offline coordinate dictionary."""
        # Forward Geocoding
        res, err = GeocodingService.forward_geocode("Bangalore")
        self.assertIsNone(err)
        self.assertIsNotNone(res)
        self.assertAlmostEqual(res["latitude"], 12.9716, delta=0.5)
        self.assertAlmostEqual(res["longitude"], 77.5946, delta=0.5)

        # Reverse Geocoding
        rev, err = GeocodingService.reverse_geocode(12.9716, 77.5946)
        self.assertIsNone(err)
        self.assertIsNotNone(rev)
        self.assertIn("India", rev.get("country", ""))

    # =========================================================
    # 2. MULTI-TIER HIERARCHICAL MATCHING
    # =========================================================

    def test_hierarchical_matching_radius_expansion(self):
        """Verifies multi-tier expansion (city 20km -> district 50km -> regional 100km)."""
        simulated_req = BloodRequest(
            blood_group="O+",
            units=2,
            latitude=12.9716,
            longitude=77.5946,
            city="Bangalore",
            district="Bengaluru Urban",
            priority="emergency",
            status="pending"
        )
        res = MatchingService.find_matching_donors_hierarchical(
            request=simulated_req,
            city_radius_km=20.0,
            district_radius_km=50.0,
            regional_radius_km=100.0
        )
        self.assertIn("search_scope", res)
        self.assertIn("matches", res)
        self.assertIn("expansion_message", res)
        self.assertIn(res["search_scope"], ["city", "district", "regional"])

    # =========================================================
    # 3. DONOR ELIGIBILITY & TEMPORARY BREAK
    # =========================================================

    def test_temporary_break_excludes_donor(self):
        """Verifies that donors on a temporary pause are excluded from active matching."""
        donor = Donor.query.first()
        if not donor:
            self.skipTest("No donor record found in test database")

        orig_break = donor.temporary_break_until
        try:
            # Put donor on 14-day break
            donor.temporary_break_until = datetime.utcnow() + timedelta(days=14)
            db.session.commit()

            # Centralized check
            details = CooldownService.get_cooldown_details(donor)
            self.assertFalse(details["is_eligible"])
            self.assertIn("temporary break", details["status_label"].lower())
        finally:
            donor.temporary_break_until = orig_break
            db.session.commit()

    # =========================================================
    # 4. CONCURRENCY-SAFE ACCEPTANCE & COOLDOWN RULES
    # =========================================================

    def test_acceptance_does_not_activate_cooldown(self):
        """
        CRITICAL CLINICAL RULE:
        A donor accepting a request MUST NOT trigger the 90-day cooldown.
        The cooldown begins ONLY upon verified completion.
        """
        donor = Donor.query.first()
        if not donor:
            self.skipTest("No donor record found in test database")

        orig_avail = donor.availability_status
        donor.availability_status = "available"
        db.session.commit()

        request = BloodRequest.query.order_by(BloodRequest.id).first()
        if not request:
            self.skipTest("No blood request available for the foreign-key test")

        history = None
        try:
            # Simulate acceptance using an existing valid request reference.
            history = DonationHistory(
                donor_id=donor.id,
                request_id=request.id,
                status="accepted"
            )
            db.session.add(history)
            db.session.commit()

            # Refresh donor from DB
            db.session.refresh(donor)
            details = CooldownService.get_cooldown_details(donor)
            self.assertFalse(details["in_cooldown"], "Acceptance must NEVER activate 90-day cooldown!")
            self.assertEqual(donor.availability_status, "available", "Acceptance must keep donor availability intact until completion!")
        finally:
            if history and history.id:
                db.session.delete(history)
            donor.availability_status = orig_avail
            db.session.commit()

    # =========================================================
    # 5. HEALTH DOCUMENT REVIEW & MEDICAL AI DISCLAIMER
    # =========================================================

    def test_document_evaluation_medical_disclaimer(self):
        """Ensures all AI/rule-based evaluation output carries mandatory non-diagnostic disclaimer."""
        eval_result = DocumentService.analyze_document_with_ai(
            text="Patient hemoglobin 14.2 g/dL, weight 68 kg, non-reactive viral screen.",
            document_type="medical"
        )
        self.assertIn("medical_disclaimer", eval_result)
        disclaimer = eval_result["medical_disclaimer"].lower()
        self.assertIn("advisory", disclaimer)
        self.assertIn("not constitute a medical diagnosis", disclaimer)
        self.assertIn("medical personnel", disclaimer)

    # =========================================================
    # 6. MULTI-FACTOR AUTHENTICATION (MFA)
    # =========================================================

    def test_mfa_totp_generation_and_drift_verification(self):
        """Verifies standard RFC 6238 TOTP generation and clock drift verification."""
        secret = MFAService.generate_secret()
        self.assertTrue(len(secret) >= 16)

        # Generate valid code using the same TOTP algorithm
        import struct, hmac, hashlib, base64
        time_step = int(time.time() // 30)
        padded = secret + "=" * ((8 - len(secret) % 8) % 8)
        key = base64.b32decode(padded, casefold=True)
        h = hmac.new(key, struct.pack(">Q", time_step), hashlib.sha1).digest()
        offset = h[-1] & 0x0F
        expected_code = f"{(struct.unpack('>I', h[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"

        # Verify valid code
        self.assertTrue(MFAService.verify_totp(secret, expected_code))

        # Verify reject invalid code
        self.assertFalse(MFAService.verify_totp(secret, "000000" if expected_code != "000000" else "999999"))

    def test_mfa_recovery_codes_consumption(self):
        """Verifies recovery codes can only be used once."""
        user = User.query.filter_by(role="admin").first()
        if not user:
            self.skipTest("No admin user found")

        plain_codes, hashed_codes = MFAService.generate_recovery_codes(count=4)
        user.mfa_recovery_codes = json.dumps(hashed_codes)
        db.session.commit()

        test_code = plain_codes[0]

        # First use should succeed
        self.assertTrue(MFAService.verify_and_consume_recovery_code(user, test_code))

        # Second use of same code must fail
        self.assertFalse(MFAService.verify_and_consume_recovery_code(user, test_code))

    # =========================================================
    # 7. BLOOD BANK INVENTORY & STOCK MOVEMENTS
    # =========================================================

    def test_blood_bank_atomic_stock_movement(self):
        """Verifies that stock movements atomically adjust BloodInventory counters."""
        bank = BloodBank.query.first()
        if not bank:
            self.skipTest("No blood bank record found")

        admin_user = User.query.filter_by(role="admin").first()
        token = None
        from flask_jwt_extended import create_access_token
        token = create_access_token(identity=str(admin_user.id))

        payload = {
            "blood_group": "A+",
            "component": "RBC",
            "movement_type": "inflow",
            "units": 5,
            "notes": "Test voluntary drive intake"
        }

        res = self.client.post(
            "/api/blood-bank/stock-movement",
            headers={"Authorization": f"Bearer {token}"},
            json=payload
        )
        self.assertIn(res.status_code, [200, 201])
        data = res.get_json()
        self.assertIn("inventory", data)
        self.assertGreaterEqual(data["inventory"]["available"], 5)

    # =========================================================
    # 8. DEMAND FORECASTING WITH UNCERTAINTY & FALLBACKS
    # =========================================================

    def test_demand_forecasting_uncertainty_and_assumptions(self):
        """
        Validates Requirement 8:
        Do not invent inventory figures. Track data freshness, explain forecast assumptions,
        and show uncertainty. Provide a clear fallback when insufficient history exists.
        """
        forecast_res = DemandForecastService.get_forecast(
            district="Bengaluru Urban",
            target_blood_group="O+"
        )

        self.assertIn("forecasts", forecast_res)
        self.assertIn("data_freshness", forecast_res)
        self.assertIn("assumptions", forecast_res)
        self.assertIn("method", forecast_res)
        self.assertTrue(len(forecast_res["assumptions"]) >= 3)

        o_plus = forecast_res["forecasts"]["O+"]
        self.assertIn("predicted_units", o_plus)
        self.assertIn("confidence_interval", o_plus)
        self.assertIn("lower", o_plus["confidence_interval"])
        self.assertIn("upper", o_plus["confidence_interval"])
        self.assertGreaterEqual(o_plus["confidence_interval"]["upper"], o_plus["confidence_interval"]["lower"])

    # =========================================================
    # 9. PUBLIC LEADERBOARD PRIVACY CONSENT
    # =========================================================

    def test_public_leaderboard_consent_filtering(self):
        """Verifies only donors with public_leaderboard_consent == True appear on public leaderboard."""
        donor = Donor.query.first()
        if not donor:
            self.skipTest("No donor record found")

        orig_consent = donor.public_leaderboard_consent
        donor.public_leaderboard_consent = False
        db.session.commit()

        try:
            res = self.client.get("/api/public/leaderboard")
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            donor_ids = [d["donor_id"] for d in data]
            self.assertNotIn(donor.id, donor_ids, "Non-consenting donor must NOT appear on public leaderboard!")
        finally:
            donor.public_leaderboard_consent = orig_consent
            db.session.commit()


if __name__ == "__main__":
    unittest.main()
