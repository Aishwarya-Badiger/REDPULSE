import joblib
import pandas as pd

model = joblib.load("ml/demand_model.pkl")

def predict_demand(day):
    df = pd.DataFrame([{"day": day}])
    prediction = model.predict(df)[0]
    return round(float(prediction), 2)