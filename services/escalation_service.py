"""
REDPULSE ? Persistent automatic request escalation worker.

Stage 1: Expand donor matching from 25 km to 100 km
          two hours after request creation.

Stage 2: Alert the hospital one hour after Stage 1
          if the request remains pending.
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy import or_

from models import (
    db,
    BloodRequest,
    RequestEscalation,
    DonorNotification,
)

from services.matching_services import MatchingService
from services.notification_services import notify_donor
import services.socket_service as socket_service


logger = logging.getLogger("redpulse.escalation")

POLL_INTERVAL_SECONDS = 30
STALE_CLAIM_MINUTES = 10
RETRY_DELAY_SECONDS = 60
BATCH_SIZE = 20


def _request_is_pending(request_id):
    """Read the authoritative request status from the database."""
    request = db.session.get(BloodRequest, request_id)

    if request is None:
        return False

    db.session.refresh(request)
    return request.status == "pending"


def _stop_inactive_schedule(schedule, request):
    """Stop future stages when a request is no longer pending."""
    now = datetime.utcnow()

    schedule.stage1_status = (
        "skipped"
        if schedule.stage1_status not in ("completed", "skipped")
        else schedule.stage1_status
    )

    schedule.stage2_status = "skipped"
    schedule.stage1_claimed_at = None
    schedule.stage2_claimed_at = None
    schedule.last_error = (
        f"Request is no longer pending (status: "
        f"{getattr(request, 'status', 'missing')})."
    )
    schedule.updated_at = now

    db.session.commit()


def _claim_due_stage1(now):
    """Atomically claim one due Stage 1 schedule."""
    stale_before = now - timedelta(
        minutes=STALE_CLAIM_MINUTES
    )

    schedule = (
        RequestEscalation.query
        .filter(
            or_(
                (
                    (RequestEscalation.stage1_status == "pending")
                    & (RequestEscalation.stage1_due_at <= now)
                ),
                (
                    (RequestEscalation.stage1_status == "processing")
                    & (RequestEscalation.stage1_claimed_at <= stale_before)
                ),
            )
        )
        .order_by(RequestEscalation.stage1_due_at.asc())
        .with_for_update()
        .first()
    )

    if schedule is None:
        return None

    schedule.stage1_status = "processing"
    schedule.stage1_claimed_at = now
    db.session.commit()

    return schedule.id


def _claim_due_stage2(now):
    """Atomically claim one due Stage 2 schedule."""
    stale_before = now - timedelta(
        minutes=STALE_CLAIM_MINUTES
    )

    schedule = (
        RequestEscalation.query
        .filter(
            RequestEscalation.stage2_due_at.isnot(None),
            or_(
                (
                    (RequestEscalation.stage2_status == "pending")
                    & (RequestEscalation.stage2_due_at <= now)
                ),
                (
                    (RequestEscalation.stage2_status == "processing")
                    & (RequestEscalation.stage2_claimed_at <= stale_before)
                ),
            ),
        )
        .order_by(RequestEscalation.stage2_due_at.asc())
        .with_for_update()
        .first()
    )

    if schedule is None:
        return None

    schedule.stage2_status = "processing"
    schedule.stage2_claimed_at = now
    db.session.commit()

    return schedule.id


def _process_stage1(schedule_id):
    """Expand matching radius and notify only previously uncontacted donors."""
    schedule = db.session.get(RequestEscalation, schedule_id)

    if schedule is None:
        return

    request = db.session.get(
        BloodRequest,
        schedule.request_id,
    )

    if request is None or request.status != "pending":
        _stop_inactive_schedule(schedule, request)
        return

    try:
        # Find eligible donors using the existing hard eligibility rules.
        matches = MatchingService.find_matching_donors(
            request,
            max_distance_km=100,
            exclude_already_notified=True,
            require_coordinates=True,
        )

        # Exclude every donor with any previous dispatch attempt,
        # including failed and mocked attempts.
        previous_dispatch_ids = {
            row[0]
            for row in (
                db.session.query(DonorNotification.donor_id)
                .filter(
                    DonorNotification.request_id == request.id,
                    DonorNotification.notification_type == "dispatch",
                )
                .all()
            )
        }

        new_matches = [
            match
            for match in matches
            if match["donor_id"] not in previous_dispatch_ids
        ]

        notified_count = 0

        for match in new_matches:
            # Recheck immediately before every notification.
            if not _request_is_pending(request.id):
                break

            result = notify_donor(
                donor=match["donor"],
                request=request,
                distance_km=match["distance_km"],
                probability=match["acceptance_probability"],
            )

            if result and result.get("status") not in (
                "DUPLICATE_SKIPPED",
                "REQUEST_INACTIVE_SKIPPED",
                "UNAVAILABLE_SKIPPED",
                "DISPATCH_RESERVATION_FAILED",
            ):
                notified_count += 1

        # Reload request after notification calls and their commits.
        request = db.session.get(BloodRequest, request.id)
        db.session.refresh(request)

        schedule = db.session.get(
            RequestEscalation,
            schedule_id,
        )

        if request.status != "pending":
            _stop_inactive_schedule(schedule, request)
            return

        now = datetime.utcnow()

        request.search_radius_km = 100.0
        request.search_stage = "extended"

        schedule.stage1_status = "completed"
        schedule.stage1_claimed_at = None
        schedule.stage1_processed_at = now
        schedule.stage1_notified_count = notified_count

        # Stage 2 is scheduled one hour after Stage 1 completes.
        schedule.stage2_status = "pending"
        schedule.stage2_due_at = now + timedelta(hours=1)
        schedule.stage2_claimed_at = None
        schedule.last_error = None
        schedule.updated_at = now

        db.session.commit()

        logger.info(
            "Request #%s expanded to 100 km. "
            "New notification attempts: %s. Hospital alert due: %s.",
            request.id,
            notified_count,
            schedule.stage2_due_at,
        )

    except Exception as exc:
        db.session.rollback()

        schedule = db.session.get(
            RequestEscalation,
            schedule_id,
        )

        if schedule is not None:
            schedule.stage1_status = "pending"
            schedule.stage1_claimed_at = None
            schedule.stage1_due_at = (
                datetime.utcnow()
                + timedelta(seconds=RETRY_DELAY_SECONDS)
            )
            schedule.last_error = str(exc)[:4000]
            db.session.commit()

        logger.exception(
            "Stage 1 escalation failed for schedule #%s",
            schedule_id,
        )


def _process_stage2(schedule_id, socketio):
    """Send one hospital escalation event if the request is still pending."""
    schedule = db.session.get(RequestEscalation, schedule_id)

    if schedule is None:
        return

    request = db.session.get(
        BloodRequest,
        schedule.request_id,
    )

    if request is None or request.status != "pending":
        _stop_inactive_schedule(schedule, request)
        return

    try:
        if socketio is None:
            raise RuntimeError(
                "Socket.IO is unavailable; hospital alert not emitted."
            )

        payload = {
            "request_id": request.id,
            "blood_group": request.blood_group,
            "units": request.units,
            "location": request.location,
            "stage": "hospital_escalation",
            "search_radius_km": 100,
            "elapsed_hours": 3,
            "message": (
                "No donor has accepted this request after the "
                "extended search. Hospital follow-up is required."
            ),
        }

        # Emit only to the hospital account that created the request.
        socketio.emit(
            "hospital_escalation_alert",
            payload,
            room=f"hospital_user_{request.user_id}",
        )

        now = datetime.utcnow()

        schedule = db.session.get(
            RequestEscalation,
            schedule_id,
        )
        schedule.stage2_status = "completed"
        schedule.stage2_claimed_at = None
        schedule.stage2_processed_at = now
        schedule.last_error = None
        schedule.updated_at = now

        db.session.commit()

        logger.info(
            "Hospital escalation event emitted for request #%s",
            request.id,
        )

    except Exception as exc:
        db.session.rollback()

        schedule = db.session.get(
            RequestEscalation,
            schedule_id,
        )

        if schedule is not None:
            schedule.stage2_status = "pending"
            schedule.stage2_claimed_at = None
            schedule.stage2_due_at = (
                datetime.utcnow()
                + timedelta(seconds=RETRY_DELAY_SECONDS)
            )
            schedule.last_error = str(exc)[:4000]
            db.session.commit()

        logger.exception(
            "Stage 2 escalation failed for schedule #%s",
            schedule_id,
        )


def run_escalation_cycle(socketio):
    """Process a bounded batch of due escalation stages."""
    now = datetime.utcnow()

    for _ in range(BATCH_SIZE):
        schedule_id = _claim_due_stage1(now)

        if schedule_id is None:
            break

        _process_stage1(schedule_id)

    for _ in range(BATCH_SIZE):
        schedule_id = _claim_due_stage2(now)

        if schedule_id is None:
            break

        _process_stage2(schedule_id, socketio)


def run_escalation_worker(flask_app, socketio):
    """Persistent Socket.IO background worker."""
    logger.info("REDPULSE escalation worker started.")

    while True:
        try:
            with flask_app.app_context():
                run_escalation_cycle(socketio)

        except Exception:
            logger.exception(
                "Unexpected error in escalation worker cycle."
            )

        socketio.sleep(POLL_INTERVAL_SECONDS)
