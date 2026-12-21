import pandas as pd
from sklearn.linear_model import LinearRegression
import joblib

# Example training data
data = pd.DataFrame({
    "day": [1,2,3,4,5,6,7,8,9,10],
    "requests": [12,15,13,18,20,22,24,23,26,28]
})

X = data[["day"]]
y = data["requests"]

model = LinearRegression()
model.fit(X, y)

joblib.dump(model, "ml/demand_model.pkl")

print("Demand model trained.")