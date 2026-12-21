"""
REDPULSE - Automated Voice Call Notification Service

Features:
- Automatic donor voice notifications
- Duplicate-call prevention
- Safe retry handling
- Donor availability and preference checks
- Twilio mock mode
"""

import logging
from datetime import datetime

from config import Config
from models import db, DonorNotification, NotificationPreference

logger = logging.getLogger("redpulse.voice")


# ---------------------------------------------------------
# TWILIO INITIALIZATION
# ---------------------------------------------------------

client = None

try:
    if Config.TWILIO_ACCOUNT_SID and Config.TWILIO_AUTH_TOKEN:
        from twilio.rest import Client

        client = Client(
            Config.TWILIO_ACCOUNT_SID,
            Config.TWILIO_AUTH_TOKEN
        )

except Exception:
    logger.exception("Twilio client initialization failed")


# ---------------------------------------------------------
# AUTOMATED VOICE CALL
# ---------------------------------------------------------

def make_voice_call(
    donor,
    blood_request,
    mock_mode=None,
    notification_record=None,
    require_status_callback=False
):

    if mock_mode is None:
        mock_mode = Config.TWILIO_MOCK_MODE

    # 1. Check request status
    if getattr(blood_request, "status", "pending") in (
        "cancelled",
        "completed"
    ):
        return {
            "status": "REQUEST_INACTIVE_SKIPPED",
            "call_sid": None
        }

    # 2. Check donor availability
    from services.cooldown_service import CooldownService

    if not CooldownService.is_donor_available(donor):
        return {
            "status": "UNAVAILABLE_SKIPPED",
            "call_sid": None
        }

    # 3. Check donor account status
    if donor.user and getattr(donor.user, "status", "active") != "active":
        return {
            "status": "UNAVAILABLE_SKIPPED",
            "call_sid": None
        }

    # 4. Check voice notification preference
    preference = None

    if donor.user_id:
        preference = NotificationPreference.query.filter_by(
            user_id=donor.user_id
        ).first()

    if preference and not preference.voice_enabled:
        return {
            "status": "OPTED_OUT_SKIPPED",
            "call_sid": None
        }

    # 5. Get donor phone number
    donor_phone = donor.user.phone if donor.user else None

    if not donor_phone:
        return {
            "status": "NO_PHONE_SKIPPED",
            "call_sid": None
        }

    # 6. Use the shared dispatch record when supplied.
    # Standalone voice calls retain their own reservation behavior.

    shared_record = notification_record is not None

    if shared_record:
        notif_record = notification_record

    else:
        existing_call = DonorNotification.query.filter_by(
            donor_id=donor.id,
            request_id=blood_request.id,
            notification_type="call"
        ).first()

        now = datetime.utcnow()

        if existing_call:
            if existing_call.delivery_status in ("sent", "delivered"):
                return {
                    "status": "DUPLICATE_SKIPPED",
                    "call_sid": None
                }

            if existing_call.delivery_status == "dispatching":
                last_attempt = existing_call.sent_at or now
                if (now - last_attempt).total_seconds() < 300:
                    return {
                        "status": "DUPLICATE_SKIPPED",
                        "call_sid": None
                    }

            notif_record = existing_call
            notif_record.delivery_status = "dispatching"
            notif_record.sent_at = now
            notif_record.error_message = None

        else:
            notif_record = DonorNotification(
                donor_id=donor.id,
                request_id=blood_request.id,
                notification_type="call",
                delivery_status="dispatching",
                sent_at=now
            )
            db.session.add(notif_record)

        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            logger.exception(
                "Could not reserve voice notification for donor %s",
                donor.id
            )
            return {
                "status": "DUPLICATE_SKIPPED",
                "call_sid": None
            }

    # 7. MOCK VOICE CALL
    # -----------------------------------------------------

    if mock_mode:

        call_sid = (
            f"CA_MOCK_{donor.id}_{blood_request.id}_"
            f"{int(datetime.utcnow().timestamp())}"
        )

        if not shared_record:
            try:
                notif_record.delivery_status = "mocked"
                notif_record.error_message = "Mock voice call only; no real call was placed."
                notif_record.call_sid = call_sid
                notif_record.call_status = "mocked"
                notif_record.call_answered = False
                db.session.commit()

            except Exception:
                db.session.rollback()

                logger.exception("Could not save mock voice-call result")

                return {
                    "status": "FAILED",
                    "call_sid": None,
                    "error": "Could not save mock call result."
                }

        logger.info(
            "[VOICE MOCK] Donor %s | Request %s | Phone %s",
            donor.id,
            blood_request.id,
            donor_phone
        )

        return {
            "status": "MOCKED",
            "call_sid": call_sid,
            "mock": True,
            "message": "Automated voice alert simulated successfully. No real call was placed."
        }

    if not client:
        error = "Twilio client is not initialized; real voice call cannot be placed."

        if not shared_record:
            try:
                notif_record.delivery_status = "failed"
                notif_record.error_message = error
                db.session.commit()
            except Exception:
                db.session.rollback()
                logger.exception("Could not save unavailable voice-call result")

        return {
            "status": "NOT_CONFIGURED",
            "call_sid": None,
            "error": error
        }

    # -----------------------------------------------------
    # 8. REAL TWILIO VOICE CALL
    # -----------------------------------------------------

    if not Config.TWILIO_PHONE_NUMBER:

        if not shared_record:
            notif_record.delivery_status = "failed"
            notif_record.error_message = "Twilio sender number is missing."

            try:
                db.session.commit()
            except Exception:
                db.session.rollback()

        return {
            "status": "FAILED",
            "call_sid": None,
            "error": "Twilio sender number is missing."
        }

    if require_status_callback and not Config.TWILIO_PUBLIC_BASE_URL:
        error = (
            "Public HTTPS callback URL is not configured. "
            "A live manual call cannot be tracked."
        )

        if not shared_record:
            try:
                notif_record.delivery_status = "failed"
                notif_record.error_message = error
                db.session.commit()
            except Exception:
                db.session.rollback()
                logger.exception("Could not save missing callback URL result")

        return {
            "status": "NOT_CONFIGURED",
            "call_sid": None,
            "error": error
        }

    try:

        blood_group = blood_request.blood_group or "Unknown"
        location = blood_request.location or "Unknown"

        twiml = (
            "<Response><Say voice='alice'>"
            "Urgent alert from Red Pulse. "
            f"An emergency transfusion of blood group {blood_group} "
            f"is needed at {location}. "
            "Please open your Red Pulse application "
            "to review and respond. Thank you."
            "</Say></Response>"
        )

        call_options = {}

        if require_status_callback:
            callback_base = Config.TWILIO_PUBLIC_BASE_URL.rstrip("/")
            call_options = {
                "status_callback": (
                    callback_base + "/api/hospital/twilio/voice-status"
                ),
                "status_callback_method": "POST",
                "status_callback_event": [
                    "initiated",
                    "ringing",
                    "answered",
                    "completed"
                ]
            }

        call = client.calls.create(
            to=donor_phone,
            from_=Config.TWILIO_PHONE_NUMBER,
            twiml=twiml,
            **call_options
        )

        if not shared_record:
            notif_record.delivery_status = "sent"
            notif_record.error_message = None

            if require_status_callback:
                notif_record.call_sid = call.sid
                notif_record.call_status = "queued"
                notif_record.call_answered = False

            db.session.commit()

        logger.info(
            "Voice call accepted by Twilio for donor %s, request %s",
            donor.id,
            blood_request.id
        )

        return {
            "status": "SENT",
            "call_sid": call.sid,
            "mock": False
        }

    except Exception as exc:

        db.session.rollback()

        logger.exception(
            "Voice call failed for donor %s",
            donor.id
        )

        if not shared_record:
            try:
                notif_record = DonorNotification.query.filter_by(
                    donor_id=donor.id,
                    request_id=blood_request.id,
                    notification_type="call"
                ).first()

                if notif_record:
                    notif_record.delivery_status = "failed"
                    notif_record.error_message = str(exc)
                    db.session.commit()

            except Exception:
                db.session.rollback()
                logger.exception("Could not update failed voice-call record")

        return {
            "status": "FAILED",
            "error": str(exc),
            "call_sid": None
        }