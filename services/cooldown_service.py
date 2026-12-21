
"""
REDPULSE — Authoritative Cooldown & Eligibility Service

Rules:
- The 90-day cooldown starts ONLY after confirmed donation completion.
- Acceptance, scheduling, rejection and cancellation do not start cooldown.
- Eligibility is calculated from the latest completed donation.
- Temporary breaks and voluntary unavailability are respected.
- Donation completion is performed atomically.
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, Any, Optional

COOLDOWN_DAYS = 90

logger = logging.getLogger(__name__)


class CooldownService:
    """Central authority for donor cooldown and eligibility."""

    # =====================================================
    # DATE HELPERS
    # =====================================================

    @staticmethod
    def _utc_now():
        return datetime.utcnow()

    @staticmethod
    def _remaining_days(target_date, now):
        if not target_date or target_date <= now:
            return 0

        difference = target_date - now
        return difference.days + (1 if difference.seconds or difference.microseconds else 0)

    # =====================================================
    # LATEST COMPLETED DONATION
    # =====================================================

    @staticmethod
    def get_latest_completed_donation(donor_id: int):
        from models import DonationHistory

        return (
            DonationHistory.query
            .filter_by(
                donor_id=donor_id,
                status="completed",
            )
            .filter(
                DonationHistory.completed_at.isnot(None)
            )
            .order_by(
                DonationHistory.completed_at.desc(),
                DonationHistory.id.desc(),
            )
            .first()
        )

    # =====================================================
    # COOLDOWN AND ELIGIBILITY DETAILS
    # =====================================================

    @classmethod
    def get_cooldown_details(cls, donor) -> Dict[str, Any]:
        from models import DonationHistory

        now = cls._utc_now()

        latest_completed = cls.get_latest_completed_donation(donor.id)

        target_eligible_date = None
        last_donation_date = None

        if latest_completed:
            last_donation_date = latest_completed.completed_at
            target_eligible_date = (
                last_donation_date + timedelta(days=COOLDOWN_DAYS)
            )

        elif donor.next_eligible_date:
            # Supports explicitly configured dates and existing test records.
            target_eligible_date = donor.next_eligible_date
            last_donation_date = donor.last_donation_date

        in_cooldown = bool(
            target_eligible_date and target_eligible_date > now
        )

        remaining_days = cls._remaining_days(
            target_eligible_date,
            now,
        )

        if target_eligible_date:
            elapsed_days = max(
                0,
                COOLDOWN_DAYS - remaining_days,
            )

            progress_percent = round(
                min(
                    100.0,
                    (elapsed_days / COOLDOWN_DAYS) * 100,
                ),
                1,
            )
        else:
            progress_percent = 0.0

        # Synchronize calculated dates with the donor object.
        donor.next_eligible_date = target_eligible_date

        if last_donation_date:
            donor.last_donation_date = last_donation_date

        # Do NOT automatically make a donor available here.
        # An expired cooldown does not override voluntary unavailability.

        completed_count = (
            DonationHistory.query
            .filter_by(
                donor_id=donor.id,
                status="completed",
            )
            .count()
        )

        user_active = (
            donor.user.status == "active"
            if donor.user
            else True
        )

        on_break = bool(
            donor.temporary_break_until
            and donor.temporary_break_until > now
        )

        # Restore availability after an explicitly configured restriction
        # expires, but never override a completed-donation cooldown,
        # an active temporary break, or an inactive account.
        expired_configured_restriction = bool(
            not latest_completed
            and donor.next_eligible_date
            and donor.next_eligible_date <= now
        )

        if (
            expired_configured_restriction
            and not on_break
            and user_active
            and donor.availability_status == "unavailable"
        ):
            donor.availability_status = "available"

        is_available = (
            not in_cooldown
            and not on_break
            and user_active
            and donor.availability_status == "available"
        )

        if in_cooldown:
            status_label = "In 90-Day Cooldown"

        elif on_break:
            status_label = (
                "On Temporary Break until "
                f"{donor.temporary_break_until.strftime('%Y-%m-%d')}"
            )

        elif not user_active:
            status_label = "Account Restricted"

        elif donor.availability_status != "available":
            status_label = "Voluntarily Unavailable"

        else:
            status_label = "Available for Donation"

        return {
            "is_eligible": is_available,
            "is_available": is_available,
            "on_temporary_break": on_break,
            "temporary_break_until": donor.temporary_break_until,
            "in_cooldown": in_cooldown,
            "remaining_days": remaining_days,
            "cooldown_until": target_eligible_date,
            "cooldown_until_str": (
                target_eligible_date.strftime("%Y-%m-%d")
                if target_eligible_date
                else None
            ),
            "last_donation_date": last_donation_date,
            "last_donation_date_str": (
                last_donation_date.strftime("%Y-%m-%d")
                if last_donation_date
                else None
            ),
            "progress_percent": progress_percent,
            "availability_status": donor.availability_status,
            "verification_status": donor.verification_status,
            "total_completed_donations": (
                completed_count or donor.total_donations or 0
            ),
            "status_label": status_label,
        }

    # =====================================================
    # AVAILABILITY CHECKS
    # =====================================================

    @classmethod
    def is_donor_available(cls, donor) -> bool:
        return cls.get_cooldown_details(donor)["is_available"]

    @classmethod
    def get_remaining_days(cls, donor) -> int:
        return cls.get_cooldown_details(donor)["remaining_days"]

    @classmethod
    def check_and_update_eligibility(cls, donor) -> bool:
        """
        Return actual donation eligibility.

        Does not override voluntary unavailability or temporary breaks.
        """
        return cls.get_cooldown_details(donor)["is_eligible"]

    # =====================================================
    # CONFIRM DONATION COMPLETION
    # =====================================================

    @classmethod
    def confirm_donation_completion(
        cls,
        history_id: int,
        authorized_user_id: int,
        notes: Optional[str] = None,
        units_donated: int = 1,
    ) -> Dict[str, Any]:
        """
        Atomically confirm an accepted donation.

        Authorization:
        - Administrator
        - Creator of the associated blood request

        Cooldown:
        - Starts at server-side UTC completion timestamp.
        - Repeated completion is rejected.
        - Only accepted donations can be completed.
        """

        from models import (
            db,
            DonationHistory,
            Donor,
            BloodRequest,
            User,
        )

        try:
            # Read request ID to establish consistent lock order.
            history_meta = (
                DonationHistory.query
                .with_entities(DonationHistory.request_id)
                .filter_by(id=history_id)
                .first()
            )

            if not history_meta:
                raise ValueError("Donation record not found")

            request_id = history_meta[0]

            # Lock order: BloodRequest -> DonationHistory -> Donor.
            blood_request = (
                BloodRequest.query
                .filter_by(id=request_id)
                .with_for_update()
                .first()
            )

            if not blood_request:
                raise ValueError("Associated blood request not found")

            if blood_request.status == "cancelled":
                raise ValueError(
                    "Cannot complete donation for a cancelled blood request."
                )

            history = (
                DonationHistory.query
                .filter_by(id=history_id)
                .with_for_update()
                .first()
            )

            if not history:
                raise ValueError("Donation record not found")

            if history.status == "completed":
                raise ValueError(
                    "This donation has already been marked as completed."
                )

            if history.status != "accepted":
                raise ValueError(
                    "Only an accepted donation can be marked as completed."
                )

            # Validate units before making changes.
            try:
                units_donated = int(units_donated)
            except (TypeError, ValueError):
                raise ValueError("Units donated must be a positive integer.")

            if units_donated < 1:
                raise ValueError("Units donated must be a positive integer.")

            authorized_user = db.session.get(
                User,
                authorized_user_id,
            )

            if not authorized_user:
                raise PermissionError(
                    "Authorized user record not found"
                )

            is_admin = authorized_user.role == "admin"

            is_request_creator = (
                blood_request.user_id == authorized_user_id
            )

            if not (is_admin or is_request_creator):
                raise PermissionError(
                    "Unauthorized: Only an administrator or the "
                    "request creator can confirm donation completion."
                )

            # Lock donor after request and donation history.
            donor = (
                Donor.query
                .filter_by(id=history.donor_id)
                .with_for_update()
                .first()
            )

            if not donor:
                raise ValueError(
                    "Donor record associated with this donation was not found."
                )

            now = cls._utc_now()
            next_eligible = now + timedelta(days=COOLDOWN_DAYS)

            # Update donation history.
            history.status = "completed"
            history.completed_at = now
            history.completed_by_id = authorized_user_id
            history.units_donated = units_donated

            if notes is not None:
                history.notes = str(notes).strip()

            # Update donor cooldown.
            donor.last_donation_date = now
            donor.next_eligible_date = next_eligible
            donor.last_donation_days = 0
            donor.total_donations = (
                donor.total_donations or 0
            ) + 1

            donor.availability_status = "unavailable"

            # Update associated request.
            blood_request.status = "completed"
            blood_request.completed_at = now

            db.session.commit()

            return {
                "message": (
                    "Donation completion successfully confirmed. "
                    "90-day cooldown is now active."
                ),
                "history_id": history.id,
                "donor_id": donor.id,
                "completed_at": now.strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
                "next_eligible_date": next_eligible.strftime(
                    "%Y-%m-%d"
                ),
                "cooldown_days": COOLDOWN_DAYS,
                "status": "completed",
            }

        except Exception:
            db.session.rollback()
            raise
