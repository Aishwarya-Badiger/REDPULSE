"""
REDPULSE — AI Donor Acceptance Prediction Module
Target: Probability (0.0% to 100.0%) that a compatible, eligible donor will accept an emergency request.
Trained on: Age, Travel Distance (km), and Last Donation Days Elapsed.
Includes a transparent, deterministic ranking fallback if the ML model is missing or fails.
"""

import os
import logging
import pandas as pd

logger = logging.getLogger("redpulse.ml")

# Safe Lazy / Path-aware Model Loading
_MODEL = None
_MODEL_LOAD_ATTEMPTED = False
_MODEL_VERSION = "RandomForestClassifier-v1.8"


def _get_model():
    global _MODEL, _MODEL_LOAD_ATTEMPTED
    if not _MODEL_LOAD_ATTEMPTED:
        _MODEL_LOAD_ATTEMPTED = True
        candidate_paths = [
            os.path.join(os.path.dirname(__file__), "donor_model.pkl"),
            "ml/donor_model.pkl",
            os.path.join(os.getcwd(), "ml", "donor_model.pkl"),
        ]
        import joblib
        for path in candidate_paths:
            if os.path.exists(path):
                try:
                    _MODEL = joblib.load(path)
                    logger.info(f"Loaded donor acceptance model from: {path}")
                    break
                except Exception as exc:
                    logger.warning(f"Could not load ML model from {path}: {exc}")
        if _MODEL is None:
            logger.warning("donor_model.pkl not available; deterministic proximity heuristic fallback will be used.")
    return _MODEL


def sanitize_features(age, distance, last_donation_days):
    """Sanitizes inference input features to prevent crashes on missing or anomalous values."""
    try:
        clean_age = int(age) if age is not None else 30
        clean_age = max(18, min(65, clean_age))
    except (ValueError, TypeError):
        clean_age = 30

    try:
        clean_dist = float(distance) if distance is not None else 5.0
        clean_dist = max(0.1, min(100.0, clean_dist))
    except (ValueError, TypeError):
        clean_dist = 5.0

    try:
        clean_days = float(last_donation_days) if last_donation_days is not None else 180.0
        clean_days = max(0.0, min(1000.0, clean_days))
    except (ValueError, TypeError):
        clean_days = 180.0

    return clean_age, clean_dist, clean_days


def calculate_deterministic_fallback(age, distance, last_donation_days):
    """
    Transparent, deterministic ranking fallback for donor acceptance prioritization.
    Prioritizes shorter distance and sufficient biological recovery days (>120 days).
    Always bounded between 20.0% and 92.0%.
    """
    clean_age, clean_dist, clean_days = sanitize_features(age, distance, last_donation_days)

    # 1. Distance factor: up to 60 points (closer = higher)
    distance_score = max(15.0, 60.0 - (clean_dist * 1.5))

    # 2. Rest interval factor: up to 25 points (donors with >= 120 days get full bonus)
    rest_score = min(25.0, (clean_days / 180.0) * 25.0)

    # 3. Age stability factor: up to 10 points
    age_score = max(5.0, 10.0 - (abs(clean_age - 32) * 0.25))

    raw_score = distance_score + rest_score + age_score
    bounded_prob = round(max(20.0, min(92.0, raw_score)), 1)

    return {
        "acceptance_probability": bounded_prob,
        "is_ml_predicted": False,
        "method": "DeterministicProximityHeuristic",
        "model_target": "donor_request_acceptance",
        "model_version": "heuristic-fallback-v1",
    }


def predict_acceptance_details(age, distance, last_donation_days):
    """
    Evaluates donor acceptance probability using the trained ML model,
    falling back safely to the deterministic proximity heuristic if unavailable.
    """
    clean_age, clean_dist, clean_days = sanitize_features(age, distance, last_donation_days)

    model = _get_model()
    if model is not None:
        try:
            input_df = pd.DataFrame([{
                "age": clean_age,
                "distance": clean_dist,
                "last_donation_days": clean_days
            }])
            proba = model.predict_proba(input_df)[0][1]
            if 0.0 <= proba <= 1.0:
                return {
                    "acceptance_probability": round(float(proba) * 100.0, 2),
                    "is_ml_predicted": True,
                    "method": "RandomForestClassifier",
                    "model_target": "donor_request_acceptance",
                    "model_version": _MODEL_VERSION,
                }
        except Exception as exc:
            logger.warning(f"ML inference error: {exc}. Using deterministic fallback.")

    return calculate_deterministic_fallback(age, distance, last_donation_days)


def predict_acceptance(age, distance, last_donation_days):
    """
    Preserves exact backward compatibility with test_ml.py and existing callers.
    Returns float probability between 0.0 and 100.0.
    """
    details = predict_acceptance_details(age, distance, last_donation_days)
    return float(details["acceptance_probability"])