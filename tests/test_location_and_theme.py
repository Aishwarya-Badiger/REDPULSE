"""
REDPULSE — Automated Regression & Verification Tests:
Location Hierarchy, Theme Contract, Zero Email Enumeration, and City/District Matching
"""

import unittest
from unittest.mock import Mock, patch
from app import app
from models import db, User, Donor, BloodRequest, Hospital
from services.location_service import LocationService
from services.matching_services import MatchingService
from utils.blood_compatibility import get_compatible_donors


class TestLocationThemeAndLoginFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config["TESTING"] = True
        app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        cls.client = app.test_client()

        with app.app_context():
            emails = ["admin_test@redpulse.org", "donor_test@redpulse.org", "user_test@redpulse.org"]
            existing_users = {u.email: u for u in User.query.filter(User.email.in_(emails)).all()}

            from flask_bcrypt import generate_password_hash
            hashed_pwd = generate_password_hash("password123").decode("utf-8")

            admin_u = existing_users.get("admin_test@redpulse.org")
            if not admin_u:
                admin_u = User(name="Admin User", email="admin_test@redpulse.org", password=hashed_pwd, role="admin")
                db.session.add(admin_u)

            donor_u = existing_users.get("donor_test@redpulse.org")
            if not donor_u:
                donor_u = User(name="Donor Test", email="donor_test@redpulse.org", password=hashed_pwd, role="donor", phone="+91 9876500001")
                db.session.add(donor_u)

            user_u = existing_users.get("user_test@redpulse.org")
            if not user_u:
                user_u = User(name="Recipient Test", email="user_test@redpulse.org", password=hashed_pwd, role="user", phone="+91 9876500002")
                db.session.add(user_u)

            db.session.commit()

            donor = Donor.query.filter_by(user_id=donor_u.id).first()
            if not donor:
                donor = Donor(
                    user_id=donor_u.id,
                    blood_group="A+",
                    age=27,
                    country="India",
                    state="Karnataka",
                    district="Bengaluru Urban",
                    city="Bangalore",
                    location="Bangalore, Bangalore Urban, Karnataka",
                    latitude=12.9716,
                    longitude=77.5946,
                    availability_status="available",
                    verification_status="verified",
                    last_donation_days=180
                )
                db.session.add(donor)
                db.session.commit()

            hosp = Hospital.query.filter_by(name="City Central Hospital").first()
            if not hosp:
                hosp = Hospital(
                    name="City Central Hospital",
                    city="Bangalore",
                    district="Bengaluru Urban",
                    location="Central Road, Bangalore",
                    latitude=12.9720,
                    longitude=77.5950,
                    status="active"
                )
                db.session.add(hosp)
                db.session.commit()

            cls.admin_user_id = admin_u.id
            cls.donor_user_id = donor_u.id
            cls.recipient_user_id = user_u.id

    def test_01_location_hierarchy_service(self):
        """Verify LocationService returns valid hierarchy and resolves coordinates."""
        countries = LocationService.get_countries()
        self.assertIn("India", countries)

        states = LocationService.get_states("India")
        self.assertTrue(any((s.get("name") if isinstance(s, dict) else s) == "Karnataka" for s in states))
        self.assertTrue(any((s.get("name") if isinstance(s, dict) else s) == "Maharashtra" for s in states))

        districts = LocationService.get_districts("Karnataka", "India")
        self.assertTrue(any((d.get("name") if isinstance(d, dict) else d) == "Bengaluru Urban" for d in districts))

        # Mock external OSM lookup so this test is deterministic and offline.
        with patch.object(
            LocationService,
            "_fetch_osm_cities",
            return_value=[{"name": "Bengaluru", "code": None}],
        ):
            cities = LocationService.get_cities("Karnataka", "Bengaluru Urban")
        city_names = [c["name"] for c in cities]
        self.assertIn("Bengaluru", city_names)

        # Mock Nominatim coordinate lookup.
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = [{"lat": "12.9716", "lon": "77.5946"}]

        with patch.object(LocationService.SESSION, "get", return_value=response):
            coords = LocationService.get_city_coordinates(
                "Bengaluru", "Karnataka", "Bengaluru Urban"
            )

        self.assertIsNotNone(coords)
        self.assertAlmostEqual(coords["lat"], 12.9716, places=3)
        self.assertAlmostEqual(coords["lng"], 77.5946, places=3)

    def test_02_email_enumeration_prevention(self):
        """Verify non-existent and wrong-password logins return identical error without enumeration."""
        # Non-existent email
        res1 = self.client.post("/login", json={
            "email": "completely_fake_random_99999@redpulse.org",
            "password": "wrong_password"
        })
        # Existing email with wrong password
        res2 = self.client.post("/login", json={
            "email": "donor_test@redpulse.org",
            "password": "wrong_password"
        })

        self.assertEqual(res1.status_code, 401)
        self.assertEqual(res2.status_code, 401)
        self.assertEqual(res1.get_json()["error"], res2.get_json()["error"])
        self.assertEqual(res1.get_json()["error"], "Invalid credentials")

    def test_03_login_and_role_redirects(self):
        """Verify successful login returns valid JWT token and correct dashboard routing."""
        roles = [
            ("admin_test@redpulse.org", "admin"),
            ("donor_test@redpulse.org", "donor"),
            ("user_test@redpulse.org", "user")
        ]
        for email, expected_role in roles:
            res = self.client.post("/login", json={"email": email, "password": "password123"})
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data.get("access_token") or data.get("token"))
            self.assertEqual(data.get("role"), expected_role)

    def test_04_city_and_district_donor_matching(self):
        """Verify hierarchical matching prioritizes city matches, then escalates to district."""
        with app.app_context():
            req = BloodRequest(
                user_id=self.recipient_user_id,
                patient_name="Hierarchical Test",
                blood_group="A+",
                units=1,
                priority="normal",
                location="Bangalore",
                city="Bangalore",
                district="Bengaluru Urban",
                state="Karnataka",
                latitude=12.9716,
                longitude=77.5946,
                status="pending"
            )
            db.session.add(req)
            db.session.commit()

            res = MatchingService.find_matching_donors_hierarchical(req)
            self.assertIn("search_scope", res)
            self.assertIn(res["search_scope"], ["city", "district", "regional"])
            self.assertTrue(res["matches_count"] >= 1)

    def test_05_privacy_protection_unauthorized_donor_contact(self):
        """Verify callers cannot view accepted donors unless they own the request or are admin."""
        # Login as donor
        login_res = self.client.post("/login", json={"email": "donor_test@redpulse.org", "password": "password123"})
        donor_token = login_res.get_json()["access_token"]

        with app.app_context():
            req = BloodRequest.query.filter_by(user_id=self.recipient_user_id).first()
            req_id = req.id

        # Donor tries to view recipient's request accepted donor list
        unauth_res = self.client.get(
            f"/api/request/{req_id}/accepted-donors",
            headers={"Authorization": f"Bearer {donor_token}"}
        )
        self.assertEqual(unauth_res.status_code, 403)


if __name__ == "__main__":
    unittest.main()
