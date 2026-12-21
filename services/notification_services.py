
import logging
from datetime import datetime

from config import Config
from models import db, DonorNotification, NotificationPreference
import services.socket_service as socket_service

logger = logging.getLogger("redpulse.notifications")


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

        logger.info("Twilio notification client initialized.")

except Exception:
    logger.exception("Twilio client initialization failed")


# ---------------------------------------------------------
# DONOR NOTIFICATION SERVICE
# ---------------------------------------------------------

def notify_donor(donor, request, distance_km=None, probability=None):
    """
    Send three independent notification channels:
    1. Dashboard notification
    2. SMS through Twilio
    3. Automated voice call through Twilio

    A previously sent dashboard notification must NOT prevent
    SMS or voice notifications from being attempted.
    """

    donor_name = donor.user.name if donor.user else "Donor"
    donor_phone = donor.user.phone if donor.user else None

    # -----------------------------------------------------
    # 1. CHECK REQUEST STATUS
    # -----------------------------------------------------

    if getattr(request, "status", "pending") in (
        "cancelled",
        "completed"
    ):
        return {
            "status": "REQUEST_INACTIVE_SKIPPED",
            "donor_id": donor.id,
            "request_id": request.id
        }

    # -----------------------------------------------------
    # 2. CHECK DONOR AVAILABILITY
    # -----------------------------------------------------

    from services.cooldown_service import CooldownService

    if not CooldownService.is_donor_available(donor):
        return {
            "status": "UNAVAILABLE_SKIPPED",
            "donor_id": donor.id,
            "request_id": request.id
        }

    # -----------------------------------------------------
    # 3. CHECK DONOR ACCOUNT
    # -----------------------------------------------------

    if (
        donor.user
        and getattr(donor.user, "status", "active") != "active"
    ):
        return {
            "status": "UNAVAILABLE_SKIPPED",
            "donor_id": donor.id,
            "request_id": request.id
        }

    # -----------------------------------------------------
    # 4. ATOMIC DISPATCH RESERVATION
    # -----------------------------------------------------

    from sqlalchemy.exc import IntegrityError

    dispatch_record = DonorNotification.query.filter_by(
        donor_id=donor.id,
        request_id=request.id,
        notification_type="dispatch"
    ).first()

    now = datetime.utcnow()

    if dispatch_record:
        # A real successful delivery must never be dispatched again.
        if dispatch_record.delivery_status in (
            "sent", "delivered"
        ):
            return {
                "status": "DUPLICATE_SKIPPED",
                "donor_id": donor.id,
                "request_id": request.id
            }

        # Block every recent attempt, including failed/mock attempts.
        # This prevents repeated calls when Twilio rejects a request.
        last_attempt = dispatch_record.sent_at or now

        if (now - last_attempt).total_seconds() < 300:
            return {
                "status": "DUPLICATE_SKIPPED",
                "donor_id": donor.id,
                "request_id": request.id
            }

        dispatch_record.delivery_status = "dispatching"
        dispatch_record.sent_at = now
        dispatch_record.error_message = None

    else:
        dispatch_record = DonorNotification(
            donor_id=donor.id,
            request_id=request.id,
            notification_type="dispatch",
            delivery_status="dispatching",
            sent_at=now,
            distance_km=distance_km,
            acceptance_probability=probability
        )
        db.session.add(dispatch_record)

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return {
            "status": "DUPLICATE_SKIPPED",
            "donor_id": donor.id,
            "request_id": request.id
        }
    except Exception:
        db.session.rollback()
        logger.exception("Could not reserve notification dispatch")
        return {
            "status": "DISPATCH_RESERVATION_FAILED",
            "donor_id": donor.id,
            "request_id": request.id
        }

    # -----------------------------------------------------
    # 5. GET NOTIFICATION PREFERENCES
    # -----------------------------------------------------

    preference = None

    if donor.user_id:
        preference = NotificationPreference.query.filter_by(
            user_id=donor.user_id
        ).first()

    # If no preference exists, all channels are enabled.
    sms_enabled = preference.sms_enabled if preference else True
    voice_enabled = preference.voice_enabled if preference else True
    push_enabled = preference.push_enabled if preference else True

    # -----------------------------------------------------
    # 5. GET REQUEST DETAILS
    # -----------------------------------------------------

    blood_group = request.blood_group or "Unknown"
    location = request.location or "Unknown"

    # Calculate distance if not provided.
    if distance_km is None:
        if (
            request.latitude is not None
            and request.longitude is not None
            and donor.latitude is not None
            and donor.longitude is not None
        ):
            from utils.distance import calculate_distance

            distance_km = round(
                calculate_distance(
                    request.latitude,
                    request.longitude,
                    donor.latitude,
                    donor.longitude
                ),
                2
            )

    # -----------------------------------------------------
    # 6. PREPARE DASHBOARD NOTIFICATION
    # -----------------------------------------------------

    notification = {
        "status": "PENDING",
        "donor_id": donor.id,
        "donor_name": donor_name,
        "blood_group": blood_group,
        "request_id": request.id,
        "request_location": location,
        "distance_km": distance_km,
        "acceptance_probability": probability
    }

    # -----------------------------------------------------
    # 7. DASHBOARD NOTIFICATION

    push_status = "Skipped"

    if not push_enabled:
        push_status = "OPTED_OUT"

    elif socket_service.socketio:
        try:
            socket_service.socketio.emit(
                "new_notification",
                notification
            )
            push_status = "Sent"

            logger.info(
                "Dashboard notification sent | Donor=%s | Request=%s",
                donor.id,
                request.id
            )

        except Exception as exc:
            push_status = "Failed"
            logger.exception(
                "Dashboard notification failed | Donor=%s | Request=%s",
                donor.id,
                request.id
            )
            notification["push_error"] = str(exc)

    # 8. PREPARE SMS
    # -----------------------------------------------------

    sms_status = "Skipped"
    sms_error = None
    sms_sid = None

    distance_text = (
        f"{distance_km:.1f} km away"
        if distance_km is not None
        else "distance unavailable"
    )

    sms_text = (
        f"RedPulse Emergency: {blood_group} blood needed at {location}. "
        f"Distance: {distance_text}. Request ID: {request.id}. "
        f"Hello {donor_name}, please donate if available. "
        "Please respond through the RedPulse application."
    )

    # -----------------------------------------------------
    # 9. SEND SMS THROUGH TWILIO
    # -----------------------------------------------------

    if not donor_phone:

        sms_status = "NO_PHONE"

    elif not sms_enabled:

        sms_status = "OPTED_OUT"

    elif Config.TWILIO_MOCK_MODE:

        sms_status = "SMS_MOCKED"

        logger.info(
            "[SMS MOCK] Donor=%s | Request=%s",
            donor.id,
            request.id
        )

    elif client is None or not Config.TWILIO_PHONE_NUMBER:

        sms_status = "NOT_CONFIGURED"
        sms_error = "Twilio client or sender number is missing."

    else:

        try:
            sms = client.messages.create(
                body=sms_text,
                from_=Config.TWILIO_PHONE_NUMBER,
                to=donor_phone
            )

            sms_status = "SMS_ACCEPTED"
            sms_sid = sms.sid

            logger.info(
                "SMS accepted by Twilio | Donor=%s | Request=%s | SID=%s",
                donor.id,
                request.id,
                sms_sid
            )

        except Exception as exc:

            sms_status = "FAILED"
            sms_error = str(exc)

            logger.exception(
                "Twilio SMS failed | Donor=%s | Request=%s",
                donor.id,
                request.id
            )

    # -----------------------------------------------------
    # 10. AUTOMATED VOICE CALL
    # -----------------------------------------------------

    voice_result = {
        "status": "NOT_ATTEMPTED",
        "call_sid": None
    }

    if not voice_enabled:

        voice_result = {
            "status": "OPTED_OUT_SKIPPED",
            "call_sid": None
        }

    elif not donor_phone:

        voice_result = {
            "status": "NO_PHONE_SKIPPED",
            "call_sid": None
        }

    else:

        try:
            from services.voice_service import make_voice_call

            voice_result = make_voice_call(
                donor=donor,
                blood_request=request,
                mock_mode=Config.TWILIO_MOCK_MODE,
                notification_record=dispatch_record
            )

            logger.info(
                "Voice result | Donor=%s | Request=%s | Status=%s",
                donor.id,
                request.id,
                voice_result.get("status")
            )

        except Exception as exc:

            logger.exception(
                "Voice notification failed | Donor=%s | Request=%s",
                donor.id,
                request.id
            )

            voice_result = {
                "status": "FAILED",
                "call_sid": None,
                "error": str(exc)
            }

    # -----------------------------------------------------
    # 11. DETERMINE CHANNEL RESULTS
    # -----------------------------------------------------

    # Only real Twilio acceptance counts as external delivery.
    # Mock SMS and mock voice calls must never mark dispatch as sent.
    sms_success = sms_status == "SMS_ACCEPTED"

    voice_success = (
        voice_result.get("status") in ("DELIVERED", "SENT")
        and not voice_result.get("mock", False)
    )

    push_success = push_status in (
        "Sent",
        "Already Sent"
    )

    # Overall result can include a dashboard notification.
    overall_success = (
        sms_success
        or voice_success
        or push_success
    )

    # The shared dispatch lock must represent real Twilio acceptance,
    # otherwise a dashboard event could block a later SMS/call retry.
    twilio_success = sms_success or voice_success

    notification["sms_status"] = sms_status
    notification["voice_status"] = voice_result.get("status")
    notification["push_status"] = push_status

    notification["voice_call_sid"] = voice_result.get("call_sid")

    if sms_sid:
        notification["sms_sid"] = sms_sid

    if sms_error:
        notification["sms_error"] = sms_error

    if voice_result.get("error"):
        notification["voice_error"] = voice_result["error"]

    notification["status"] = (
        "SENT" if overall_success else "FAILED"
    )

    # Update the single dispatch record after all channels finish.
    try:
        dispatch_record.delivery_status = (
            "sent" if twilio_success else "failed"
        )
        if twilio_success:
            dispatch_record.error_message = None
        else:
            channel_errors = []

            if sms_error:
                channel_errors.append(f"SMS: {sms_error}")

            voice_error = voice_result.get("error")
            if voice_error:
                channel_errors.append(f"Voice: {voice_error}")

            dispatch_record.error_message = (
                " | ".join(channel_errors)
                if channel_errors
                else "No real Twilio SMS or voice call was accepted."
            )
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception("Could not save final dispatch status")

    # -----------------------------------------------------
    # 12. FINAL LOG
    # -----------------------------------------------------

    logger.info(
        "NOTIFICATION SUMMARY | Donor=%s | Request=%s | "
        "SMS=%s | VOICE=%s | PUSH=%s",
        donor.id,
        request.id,
        sms_status,
        voice_result.get("status"),
        push_status
    )

    return notification
