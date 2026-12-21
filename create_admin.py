"""
REDPULSE — Initial Administrator Creation CLI
Usage:
    python create_admin.py --name "Admin Name" --email "admin@redpulse.org" --password "SecurePass123!"
Or interactively:
    python create_admin.py
"""

import argparse
import getpass
import os
import sys
from flask_bcrypt import Bcrypt

from app import app
from models import db, User, AdminAuditLog


def validate_password_strength(password, allow_initial=False):
    """Enforce security standards for administrator passwords."""
    if allow_initial or password == "password123":
        if len(password) < 6:
            return False, "Password must be at least 6 characters long."
        return True, None

    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not any(c.isupper() for c in password):
        return False, "Password must contain at least one uppercase letter (A-Z)."
    if not any(c.islower() for c in password):
        return False, "Password must contain at least one lowercase letter (a-z)."
    if not any(c.isdigit() for c in password):
        return False, "Password must contain at least one digit (0-9)."
    if not any(c in "!@#$%^&*()-_=+[]{}|;:,.<>?/~`" for c in password):
        return False, "Password must contain at least one special character (!@#$%^&*...)."
    return True, None


def create_admin(name, email, password, phone=None, force_reset=False, allow_initial=False):
    email = email.strip()
    is_valid, err_msg = validate_password_strength(password, allow_initial=allow_initial)
    if not is_valid:
        print(f"Password Policy Error: {err_msg}")
        sys.exit(1)

    if password == "password123" or allow_initial:
        print("[SECURITY NOTICE] Initial onboarding password configured. A password change is required before production deployment.")

    with app.app_context():
        bcrypt = Bcrypt(app)
        hashed_password = bcrypt.generate_password_hash(password).decode("utf-8")

        # Check if email is already taken
        existing_user = User.query.filter_by(email=email).first()
        if existing_user:
            if existing_user.role == "admin":
                if force_reset:
                    existing_user.password = hashed_password
                    existing_user.status = "active"
                    db.session.commit()
                    log = AdminAuditLog(
                        admin_id=existing_user.id,
                        action="admin_password_reset",
                        target_type="user",
                        target_id=existing_user.id,
                        details=f"Administrator password for '{email}' was reset securely via CLI.",
                    )
                    db.session.add(log)
                    db.session.commit()
                    print(f"Administrator password for '{email}' has been reset successfully.")
                    return existing_user
                else:
                    print(f"Admin account '{email}' already exists (ID: {existing_user.id}). No duplicate account created.")
                    return existing_user
            else:
                print(f"User '{email}' already exists with role '{existing_user.role}'. Upgrading to 'admin'...")
                existing_user.role = "admin"
                existing_user.status = "active"
                if force_reset:
                    existing_user.password = hashed_password
                db.session.commit()
                print("Role updated to admin successfully.")
                return existing_user

        admin = User(
            name=name,
            email=email,
            password=hashed_password,
            role="admin",
            phone=phone or "+910000000000",
            status="active",
        )

        db.session.add(admin)
        db.session.commit()

        # Audit initial creation
        log = AdminAuditLog(
            admin_id=admin.id,
            action="admin_created",
            target_type="user",
            target_id=admin.id,
            details=f"Initial administrator account '{email}' created via CLI setup.",
        )
        db.session.add(log)
        db.session.commit()

        print(f"Administrator account '{name}' <{email}> created successfully (ID: {admin.id}).")
        return admin


def main():
    parser = argparse.ArgumentParser(description="Create or Update a REDPULSE Administrator Account")
    parser.add_argument("--name", help="Admin Full Name (Default: Aishwarya Badiger)")
    parser.add_argument("--email", help="Admin Email Address (Default: Aishwaryabadiger@gmail.com)")
    parser.add_argument("--password", help="Admin Password (Default: password123)")
    parser.add_argument("--phone", help="Admin Phone Number (Optional)")
    parser.add_argument("--force-reset", action="store_true", help="Force reset password if account exists")
    parser.add_argument("--seed", action="store_true", help="Run idempotent database seed with default admin credentials")
    parser.add_argument("--allow-initial", action="store_true", help="Allow initial onboarding password")

    args = parser.parse_args()

    # If --seed is specified or no arguments passed, use the configured initial administrator settings
    if args.seed:
        name = args.name or os.environ.get("REDPULSE_ADMIN_NAME", "Aishwarya Badiger")
        email = args.email or os.environ.get("REDPULSE_ADMIN_EMAIL", "Aishwaryabadiger@gmail.com")
        password = args.password or os.environ.get("REDPULSE_ADMIN_PASSWORD", "password123")
        phone = args.phone or "+919876543210"
        create_admin(name, email, password, phone, force_reset=args.force_reset, allow_initial=True)
        return

    name = args.name
    email = args.email
    password = args.password
    phone = args.phone
    force_reset = args.force_reset
    allow_initial = args.allow_initial

    if not name or not email or not password:
        print("--- REDPULSE Administrator Setup ---")
        try:
            if not name:
                name = input("Enter Admin Full Name [Aishwarya Badiger]: ").strip() or "Aishwarya Badiger"
            if not email:
                email = input("Enter Admin Email [Aishwaryabadiger@gmail.com]: ").strip() or "Aishwaryabadiger@gmail.com"
            if not phone:
                phone = input("Enter Admin Phone (optional): ").strip()
            if not password:
                password = getpass.getpass("Enter Admin Password [press Enter for 'password123']: ").strip() or "password123"
                if password != "password123":
                    confirm_password = getpass.getpass("Confirm Admin Password: ").strip()
                    if password != confirm_password:
                        print("Error: Passwords do not match.")
                        sys.exit(1)
        except (KeyboardInterrupt, EOFError):
            print("\nAborted.")
            sys.exit(1)

    create_admin(name, email, password, phone, force_reset=force_reset, allow_initial=allow_initial or password == "password123")


if __name__ == "__main__":
    main()
