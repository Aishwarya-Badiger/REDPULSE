"""
REDPULSE — Authoritative Blood Group Compatibility Utility
Scope: Generic whole-blood and packed red blood cell (RBC) biological compatibility.
Defines mandatory biological suitability rules for donor-to-recipient matching:
- O- is the universal red blood cell donor.
- AB+ is the universal red blood cell recipient.
"""

from typing import List, Optional
from sqlalchemy.orm import joinedload
from models import Donor
from utils.distance import calculate_distance

# Whole-blood / Packed RBC Compatibility Map
# recipient_blood_group -> list of compatible donor blood groups
COMPATIBILITY = {
    "O-": ["O-"],
    "O+": ["O-", "O+"],
    "A-": ["O-", "A-"],
    "A+": ["O-", "O+", "A-", "A+"],
    "B-": ["O-", "B-"],
    "B+": ["O-", "O+", "B-", "B+"],
    "AB-": ["O-", "A-", "B-", "AB-"],
    "AB+": ["O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"]
}


def is_compatible(donor_group: str, recipient_group: str) -> bool:
    """Returns True if donor_group can donate whole blood/RBCs to recipient_group."""
    if not donor_group or not recipient_group:
        return False
    clean_rec = str(recipient_group).strip().upper()
    clean_don = str(donor_group).strip().upper()
    allowed_donors = COMPATIBILITY.get(clean_rec, [])
    return clean_don in allowed_donors


def get_compatible_donors(
    required_group: str,
    request_lat: Optional[float] = None,
    request_lon: Optional[float] = None,
    max_distance: float = 25.0,
    city: Optional[str] = None,
    district: Optional[str] = None,
    state: Optional[str] = None,
    search_scope: Optional[str] = None
) -> List[Donor]:
    """
    Stage A mandatory query: Retrieves donors matching blood compatibility,
    account validity, 90-day cooldown status, geographic proximity, and
    hierarchical city/district coverage.
    Uses eager loading (joinedload) to eliminate N+1 queries.
    """
    if not required_group:
        return []

    clean_group = str(required_group).strip().upper()
    compatible_groups = COMPATIBILITY.get(clean_group, [])
    if not compatible_groups:
        return []

    # Eagerly load User to avoid N+1 queries when evaluating user.status
    candidate_donors = (
        Donor.query
        .options(joinedload(Donor.user))
        .filter(Donor.blood_group.in_(compatible_groups))
        .all()
    )

    from services.cooldown_service import CooldownService

    eligible_nearby = []
    clean_city = str(city).strip().lower() if city else None
    clean_dist = str(district).strip().lower() if district else None

    for donor in candidate_donors:
        # Check automatic eligibility restoration if 90-day cooldown passed
        donor.check_and_update_eligibility()

        # Enforce Stage A mandatory availability & 90-day cooldown
        if not CooldownService.is_donor_available(donor):
            continue

        # If coordinates for both request and donor are available, enforce max_distance
        has_coords = (
            request_lat is not None
            and request_lon is not None
            and donor.latitude is not None
            and donor.longitude is not None
        )

        if has_coords:
            dist = calculate_distance(request_lat, request_lon, donor.latitude, donor.longitude)
            if dist is not None and dist > max_distance:
                continue
        elif search_scope:
            # Fallback to hierarchical administrative location matching when coordinates are absent
            donor_loc_str = str(donor.location or "").lower()
            donor_city_str = str(donor.city or "").lower()
            donor_dist_str = str(donor.district or "").lower()

            if search_scope == "city" and clean_city:
                if donor_city_str != clean_city and clean_city not in donor_loc_str:
                    continue
            elif search_scope == "district" and clean_dist:
                if donor_dist_str != clean_dist and clean_dist not in donor_loc_str and (not clean_city or clean_city not in donor_loc_str):
                    continue

        eligible_nearby.append(donor)

    return eligible_nearby