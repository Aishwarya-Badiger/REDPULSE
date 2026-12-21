import os
import joblib
import pandas as pd


MODEL_PATH = os.path.join(
    os.path.dirname(__file__),
    "models",
    "shortage_prediction_model.pkl"
)


def predict_shortage(
    blood_group,
    location,
    current_inventory,
    predicted_demand,
    previous_day_demand,
    normal_requests,
    high_requests,
    emergency_requests,
    total_requests
):

    if not os.path.exists(MODEL_PATH):
        raise FileNotFoundError(
            "Shortage prediction model not found."
        )

    model = joblib.load(MODEL_PATH)

    input_data = pd.DataFrame([{
        "blood_group": blood_group,
        "location": location,
        "current_inventory": current_inventory,
        "predicted_demand": predicted_demand,
        "previous_day_demand": previous_day_demand,
        "normal_requests": normal_requests,
        "high_requests": high_requests,
        "emergency_requests": emergency_requests,
        "total_requests": total_requests
    }])

    prediction = model.predict(input_data)[0]

    probability = model.predict_proba(
        input_data
    )[0][1]

    return {
        "shortage_risk": int(prediction),
        "risk_probability": round(
            float(probability),
            4
        )
    }