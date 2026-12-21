"""
REDPULSE — Intelligent Emergency Donor Matching & Allocation Service

Strict Two-Stage Matching Process

STAGE A: Mandatory Hard Eligibility Filtering
1. Blood group biological compatibility.
2. Donor must be verified.
3. Donor must be marked available.
4. Authoritative 90-day cooldown enforcement.
5. Donor account must be active and not suspended.
6. Donor must not be on a temporary break.
7. Distance must be within the configured radius when coordinates exist.
8. Donors who already responded or were notified are excluded.

STAGE B: Explainable Multi-Factor Ranking
1. Estimated acceptance probability.
2. Geographic proximity.
3. Verification status.
4. Privacy preservation.

AI prediction never overrides Stage A.
"""

import logging
from typing import List, Dict, Any, Optional

from models import (
    db,
    DonorNotification,
    DonationHistory,
    BloodRequest,
)

from utils.blood_compatibility import (
    get_compatible_donors,
    is_compatible,
    COMPATIBILITY,
)

from utils.distance import calculate_distance
from ml.donor_prediction import predict_acceptance_details

logger = logging.getLogger("redpulse.matching")


class MatchingService:

    # =========================================================
    # INTERNAL VALIDATION HELPERS
    # =========================================================

    @staticmethod
    def _get_donor_distance(request, donor):
        """
        Calculate straight-line distance when both locations
        have valid coordinates.

        Returns None when coordinates are unavailable.
        """
        if (
            request.latitude is None
            or request.longitude is None
            or donor.latitude is None
            or donor.longitude is None
        ):
            return None

        try:
            return calculate_distance(
                request.latitude,
                request.longitude,
                donor.latitude,
                donor.longitude,
            )
        except Exception:
            logger.exception(
                "Distance calculation failed for donor #%s",
                donor.id,
            )
            return None

    @staticmethod
    def _is_active_account(donor):
        """Check that the donor has an active user account."""
        user = getattr(donor, "user", None)

        if user is None:
            return False

        return getattr(user, "status", None) == "active"

    @staticmethod
    def _is_verified(donor):
        """Only approved and verified donors can be matched."""
        return (
            getattr(donor, "verification_status", None)
            == "verified"
        )

    @staticmethod
    def _is_biologically_compatible(donor, required_group):
        """Recheck biological compatibility before matching."""
        donor_group = (
            getattr(donor, "blood_group", "") or ""
        ).strip().upper()

        try:
            return is_compatible(
                donor_group,
                required_group,
            )
        except Exception:
            logger.exception(
                "Compatibility check failed for donor #%s",
                getattr(donor, "id", None),
            )
            return False

    @staticmethod
    def _is_authoritatively_available(donor):
        """
        Apply the authoritative CooldownService eligibility check.

        If the service fails, exclude the donor rather than
        accidentally matching an ineligible donor.
        """
        try:
            from services.cooldown_service import CooldownService

            return bool(
                CooldownService.is_donor_available(donor)
            )

        except Exception:
            logger.exception(
                "Eligibility check failed for donor #%s. "
                "Donor excluded from matching.",
                getattr(donor, "id", None),
            )
            return False

    @staticmethod
    def _get_excluded_donor_ids(
        request,
        exclude_already_notified=True,
    ):
        """
        Retrieve donors who have already been notified or
        have an existing response for this request.
        """
        already_notified_ids = set()
        responded_ids = set()

        if not getattr(request, "id", None):
            return already_notified_ids, responded_ids

        if exclude_already_notified:
            notifications = (
                DonorNotification.query
                .with_entities(DonorNotification.donor_id)
                .filter(
                    DonorNotification.request_id == request.id
                )
                .filter(
                    DonorNotification.notification_type.in_(
                        ["dispatch", "sms", "call"]
                    )
                )
                .filter(
                    DonorNotification.delivery_status.in_(
                        ["sent", "delivered"]
                    )
                )
                .all()
            )

            already_notified_ids = {
                row[0] for row in notifications
            }

        histories = (
            DonationHistory.query
            .with_entities(DonationHistory.donor_id)
            .filter(
                DonationHistory.request_id == request.id
            )
            .filter(
                DonationHistory.status.in_([
                    "accepted",
                    "rejected",
                    "completed",
                    "cancelled",
                ])
            )
            .all()
        )

        responded_ids = {
            row[0] for row in histories
        }

        return already_notified_ids, responded_ids

    # =========================================================
    # MAIN MATCHING METHOD
    # =========================================================

    @classmethod
    def find_matching_donors(
        cls,
        request: BloodRequest,
        max_distance_km: float = 25.0,
        exclude_already_notified: bool = True,
        limit: Optional[int] = None,
        search_scope: Optional[str] = None,
        require_coordinates: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Find eligible donors and rank them.

        Stage A:
            Hard eligibility filters.

        Stage B:
            Multi-factor ranking of eligible donors only.
        """

        # =====================================================
        # STAGE A — HARD ELIGIBILITY FILTERING
        # =====================================================

        # 1. Validate request status.
        request_status = getattr(request, "status", None)

        if request_status not in ("pending", "matched"):
            logger.info(
                "Matching aborted: Request #%s has inactive "
                "status '%s'.",
                getattr(request, "id", None),
                request_status,
            )
            return []

        # 2. Validate requested blood group.
        req_blood_group = (
            getattr(request, "blood_group", "") or ""
        ).strip().upper()

        if req_blood_group not in COMPATIBILITY:
            logger.warning(
                "Matching aborted: Invalid blood group '%s'.",
                req_blood_group,
            )
            return []

        # 3. Validate distance radius.
        if max_distance_km is not None and max_distance_km < 0:
            logger.warning(
                "Matching aborted: Invalid distance radius."
            )
            return []

        # 4. Retrieve biologically compatible candidates.
        try:
            candidate_donors = get_compatible_donors(
                required_group=req_blood_group,
                request_lat=request.latitude,
                request_lon=request.longitude,
                max_distance=max_distance_km,
                city=getattr(request, "city", None),
                district=getattr(request, "district", None),
                state=getattr(request, "state", None),
                search_scope=search_scope,
            ) or []

        except Exception:
            logger.exception(
                "Failed to retrieve compatible donors "
                "for request #%s.",
                getattr(request, "id", None),
            )
            return []

        if not candidate_donors:
            return []

        # 5. Batch notification and donation-history exclusions.
        try:
            already_notified_ids, responded_ids = (
                cls._get_excluded_donor_ids(
                    request=request,
                    exclude_already_notified=exclude_already_notified,
                )
            )
        except Exception:
            logger.exception(
                "Failed to retrieve donor exclusions "
                "for request #%s. Matching aborted.",
                getattr(request, "id", None),
            )
            return []

        # 6. Apply all mandatory eligibility checks.
        stage_a_passed = []

        for donor in candidate_donors:

            # Avoid invalid donor records.
            if donor is None or getattr(donor, "id", None) is None:
                continue

            # Exclude donors who already responded.
            if donor.id in responded_ids:
                continue

            # Exclude donors who have already been notified.
            if (
                exclude_already_notified
                and donor.id in already_notified_ids
            ):
                continue

            # Blood group compatibility.
            if not cls._is_biologically_compatible(
                donor,
                req_blood_group,
            ):
                continue

            # Donor verification is mandatory.
            if not cls._is_verified(donor):
                continue

            # User account must be active.
            if not cls._is_active_account(donor):
                continue

            # Availability, temporary break and cooldown.
            if not cls._is_authoritatively_available(donor):
                continue

            # Final geographic distance validation.
            distance = cls._get_donor_distance(
                request,
                donor,
            )

            if max_distance_km is not None:
                if require_coordinates and distance is None:
                    continue
                if distance is not None and distance > max_distance_km:
                    continue

            stage_a_passed.append({
                "donor": donor,
                "distance_km": distance,
            })

        if not stage_a_passed:
            logger.info(
                "No eligible donors found for request #%s.",
                getattr(request, "id", None),
            )
            return []

        # =====================================================
        # STAGE B — MULTI-FACTOR RANKING
        # =====================================================

        ranked_matches = []

        for candidate in stage_a_passed:

            donor = candidate["donor"]
            distance = candidate["distance_km"]

            # Prepare model features.
            distance_for_inference = (
                distance if distance is not None else 5.0
            )

            age_for_inference = (
                donor.age if donor.age else 30
            )

            days_for_inference = (
                donor.last_donation_days
                if donor.last_donation_days is not None
                else 180.0
            )

            # Predict acceptance probability.
            try:
                prediction = predict_acceptance_details(
                    age=age_for_inference,
                    distance=distance_for_inference,
                    last_donation_days=days_for_inference,
                )

                acceptance_probability = float(
                    prediction.get(
                        "acceptance_probability",
                        0.0,
                    )
                )

                is_ml_predicted = bool(
                    prediction.get(
                        "is_ml_predicted",
                        False,
                    )
                )

                prediction_method = prediction.get(
                    "method",
                    "unknown",
                )

            except Exception:
                logger.exception(
                    "Acceptance prediction failed for donor #%s.",
                    donor.id,
                )

                # Deterministic proximity fallback.
                if distance is not None:
                    acceptance_probability = max(
                        0.0,
                        min(
                            100.0,
                            100.0 - (distance * 2.0),
                        ),
                    )
                else:
                    acceptance_probability = 50.0

                is_ml_predicted = False
                prediction_method = "proximity_fallback"

            # Keep probability within valid bounds.
            acceptance_probability = max(
                0.0,
                min(100.0, acceptance_probability),
            )

            # All donors reaching Stage B are verified.
            verification_bonus = 5.0

            composite_score = round(
                min(
                    100.0,
                    acceptance_probability + verification_bonus,
                ),
                1,
            )

            ranked_matches.append({
                "donor": donor,
                "donor_id": donor.id,
                "blood_group": donor.blood_group,
                "distance_km": distance,

                "distance_label": (
                    f"{distance:.1f} km (approx. straight-line)"
                    if distance is not None
                    else "Local area"
                ),

                "acceptance_probability": round(
                    acceptance_probability,
                    1,
                ),

                "composite_rank_score": composite_score,
                "is_ml_predicted": is_ml_predicted,
                "prediction_method": prediction_method,

                "verification_status": donor.verification_status,

                "privacy_notice": (
                    "Contact details shielded until donor "
                    "accepts request."
                ),
            })

        # Higher score first; shorter distance breaks ties.
        ranked_matches.sort(
            key=lambda item: (
                -item["composite_rank_score"],
                (
                    item["distance_km"]
                    if item["distance_km"] is not None
                    else float("inf")
                ),
            )
        )

        if limit is not None and limit > 0:
            ranked_matches = ranked_matches[:limit]

        return ranked_matches

    # =========================================================
    # HIERARCHICAL MATCHING
    # =========================================================

    @classmethod
    def find_matching_donors_hierarchical(
        cls,
        request: BloodRequest,
        city_radius_km: float = 20.0,
        district_radius_km: float = 50.0,
        regional_radius_km: float = 100.0,
        exclude_already_notified: bool = True,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Hierarchical donor search:

        Tier 1: City / local search.
        Tier 2: District expansion.
        Tier 3: Regional expansion for high/emergency requests.

        Returns search scope, radius, expansion message and matches.
        """

        req_units = getattr(request, "units", 1) or 1
        priority = (
            getattr(request, "priority", "normal") or "normal"
        ).lower()

        # Validate radius configuration.
        if (
            city_radius_km < 0
            or district_radius_km < 0
            or regional_radius_km < 0
        ):
            logger.warning(
                "Invalid hierarchical search radius."
            )

            return {
                "search_scope": "city",
                "search_radius_km": city_radius_km,
                "expansion_message": "Invalid search radius.",
                "matches_count": 0,
                "matches": [],
            }

        # =====================================================
        # TIER 1 — CITY
        # =====================================================

        scope = "city"
        active_radius = city_radius_km

        matches = cls.find_matching_donors(
            request=request,
            max_distance_km=city_radius_km,
            exclude_already_notified=exclude_already_notified,
            limit=limit,
            search_scope="city",
        )

        expansion_message = (
            "Found eligible donors within the immediate city radius."
        )

        required_match_count = max(
            2,
            req_units,
        )

        # =====================================================
        # TIER 2 — DISTRICT
        # =====================================================

        if len(matches) < required_match_count:

            scope = "district"
            active_radius = district_radius_km

            expansion_message = (
                f"City search yielded {len(matches)} candidate(s); "
                f"expanding search to district level "
                f"({district_radius_km} km)."
            )

            district_matches = cls.find_matching_donors(
                request=request,
                max_distance_km=district_radius_km,
                exclude_already_notified=exclude_already_notified,
                limit=limit,
                search_scope="district",
            )

            if len(district_matches) > len(matches):
                matches = district_matches

        # =====================================================
        # TIER 3 — REGIONAL
        # =====================================================

        if (
            priority in ("high", "emergency")
            and len(matches) < required_match_count
        ):

            scope = "regional"
            active_radius = regional_radius_km

            expansion_message = (
                "Emergency priority: expanding search "
                f"to regional level ({regional_radius_km} km)."
            )

            regional_matches = cls.find_matching_donors(
                request=request,
                max_distance_km=regional_radius_km,
                exclude_already_notified=exclude_already_notified,
                limit=limit,
                search_scope="regional",
            )

            if len(regional_matches) > len(matches):
                matches = regional_matches

        # =====================================================
        # UPDATE SEARCH METADATA
        # =====================================================

        if request and getattr(request, "id", None):

            try:
                request.search_stage = scope
                request.search_radius_km = active_radius

                db.session.commit()

            except Exception:
                db.session.rollback()

                logger.exception(
                    "Failed to update search metadata "
                    "for request #%s.",
                    request.id,
                )

        return {
            "search_scope": scope,
            "search_radius_km": active_radius,
            "expansion_message": expansion_message,
            "matches_count": len(matches),
            "matches": matches,
        }