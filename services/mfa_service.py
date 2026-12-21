"""
REDPULSE — Multi-Factor Authentication (MFA / 2FA) Service
RFC 6238 standard TOTP implementation using Python standard library:
- Compatible with Google Authenticator, Microsoft Authenticator, Authy, 1Password
- Time-based 30-second window with ±1 step drift tolerance
- Secure recovery codes with SHA-256 hashing
- Brute-force rate limiting and lockout protection
"""

import hmac
import hashlib
import struct
import time
import base64
import secrets
from datetime import datetime, timedelta, timezone
from models import db, User

MAX_MFA_FAILED_ATTEMPTS = 5
MFA_LOCKOUT_MINUTES = 15


class MFAService:
    @staticmethod
    def generate_secret(length=32):
        """Generates a random Base32 encoded TOTP secret key."""
        random_bytes = secrets.token_bytes(20)
        return base64.b32encode(random_bytes).decode("utf-8").replace("=", "")

    @staticmethod
    def get_totp_uri(secret, email, issuer="REDPULSE"):
        """Returns standard otpauth URI compatible with mobile authenticator apps."""
        clean_email = email.replace(":", "")
        return f"otpauth://totp/{issuer}:{clean_email}?secret={secret}&issuer={issuer}&algorithm=SHA1&digits=6&period=30"

    @staticmethod
    def generate_recovery_codes(count=8):
        """Generates plaintext recovery codes and their secure hashes."""
        plain_codes = []
        hashed_codes = []
        for _ in range(count):
            code = f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
            plain_codes.append(code)
            hashed = hashlib.sha256(code.encode("utf-8")).hexdigest()
            hashed_codes.append(hashed)
        return plain_codes, hashed_codes

    @staticmethod
    def verify_totp(secret, code_str, window=1):
        """
        Verifies a 6-digit TOTP code against a Base32 secret.
        Tolerates +/- window (30s each) clock drift.
        """
        if not secret or not code_str:
            return False
        code_str = str(code_str).strip()
        if len(code_str) != 6 or not code_str.isdigit():
            return False

        try:
            # Pad secret to multiple of 8 for base32 decoding
            padded_secret = secret + "=" * ((8 - len(secret) % 8) % 8)
            key = base64.b32decode(padded_secret, casefold=True)
        except Exception:
            return False

        current_time_step = int(time.time() // 30)

        for step_offset in range(-window, window + 1):
            time_step = current_time_step + step_offset
            # Pack time step as 8-byte big-endian integer
            msg = struct.pack(">Q", time_step)
            h = hmac.new(key, msg, hashlib.sha1).digest()
            # Dynamic truncation
            offset = h[-1] & 0x0F
            truncated_hash = struct.unpack(">I", h[offset:offset + 4])[0] & 0x7FFFFFFF
            totp_int = truncated_hash % 1000000
            expected_code = f"{totp_int:06d}"

            if hmac.compare_digest(code_str, expected_code):
                return True

        return False

    @staticmethod
    def verify_and_consume_recovery_code(user, recovery_code):
        """
        Verifies and burns a one-time recovery code for the user.
        """
        if not user.mfa_recovery_codes or not recovery_code:
            return False
        clean_code = recovery_code.strip().upper()
        target_hash = hashlib.sha256(clean_code.encode("utf-8")).hexdigest()

        import json
        try:
            stored_hashes = json.loads(user.mfa_recovery_codes)
        except Exception:
            stored_hashes = [h.strip() for h in user.mfa_recovery_codes.split(",") if h.strip()]

        if target_hash in stored_hashes:
            stored_hashes.remove(target_hash)
            user.mfa_recovery_codes = json.dumps(stored_hashes)
            user.mfa_failed_attempts = 0
            user.mfa_locked_until = None
            db.session.commit()
            return True
        return False

    @staticmethod
    def check_lockout(user):
        """Checks if the user account is locked due to repeated MFA failures."""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if user.mfa_locked_until and user.mfa_locked_until > now:
            remaining_mins = int((user.mfa_locked_until - now).total_seconds() // 60) + 1
            return True, f"MFA authentication temporarily locked. Try again in {remaining_mins} minutes."
        return False, None

    @staticmethod
    def record_attempt(user, success):
        """Updates failure counter and locks account if threshold exceeded."""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if success:
            user.mfa_failed_attempts = 0
            user.mfa_locked_until = None
        else:
            user.mfa_failed_attempts = (user.mfa_failed_attempts or 0) + 1
            if user.mfa_failed_attempts >= MAX_MFA_FAILED_ATTEMPTS:
                user.mfa_locked_until = now + timedelta(minutes=MFA_LOCKOUT_MINUTES)
        db.session.commit()
