import os
import joblib
import pandas as pd


MODEL_PATH = os.path.join(
    os.path.dirname(__file__),
    "models",
    "demand_prediction_model.pkl"
)


def predict_demand(
    day_of_week,
    month,
    blood_group,
    location,
    normal_requests,
    high_requests,
    emergency_requests,
    total_requests,
    units_requested,
    previous_day_demand
):

    if not os.path.exists(MODEL_PATH):
        raise FileNotFoundError(
            "Demand prediction model not found."
        )

    model = joblib.load(MODEL_PATH)

    input_data = pd.DataFrame([{
        "day_of_week": day_of_week,
        "month": month,
        "blood_group": blood_group,
        "location": location,
        "normal_requests": normal_requests,
        "high_requests": high_requests,
        "emergency_requests": emergency_requests,
        "total_requests": total_requests,
        "units_requested": units_requested,
        "previous_day_demand": previous_day_demand
    }])

    prediction = model.predict(input_data)[0]

    return max(0, round(float(prediction), 2))