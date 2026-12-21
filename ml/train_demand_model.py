import os
import joblib
import pandas as pd

from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder


# ---------------------------------------------------------
# Paths
# ---------------------------------------------------------

DATA_FILE = "ml/data/blood_demand_dataset.csv"
MODEL_DIR = "ml/models"

os.makedirs(MODEL_DIR, exist_ok=True)


# ---------------------------------------------------------
# Load dataset
# ---------------------------------------------------------

df = pd.read_csv(DATA_FILE)

print("\nDataset loaded successfully.")
print("Shape:", df.shape)


# ---------------------------------------------------------
# Features and target
# ---------------------------------------------------------

FEATURES = [
    "day_of_week",
    "month",
    "blood_group",
    "location",
    "normal_requests",
    "high_requests",
    "emergency_requests",
    "total_requests",
    "units_requested",
    "previous_day_demand"
]

TARGET = "next_day_demand"

X = df[FEATURES]
y = df[TARGET]


# ---------------------------------------------------------
# Train/test split
# ---------------------------------------------------------

X_train, X_test, y_train, y_test = train_test_split(
    X,
    y,
    test_size=0.20,
    random_state=42
)


# ---------------------------------------------------------
# Preprocessing
# ---------------------------------------------------------

categorical_features = [
    "blood_group",
    "location"
]

numeric_features = [
    "day_of_week",
    "month",
    "normal_requests",
    "high_requests",
    "emergency_requests",
    "total_requests",
    "units_requested",
    "previous_day_demand"
]

preprocessor = ColumnTransformer(
    transformers=[
        (
            "categorical",
            OneHotEncoder(
                handle_unknown="ignore"
            ),
            categorical_features
        ),
        (
            "numeric",
            "passthrough",
            numeric_features
        )
    ]
)


# ---------------------------------------------------------
# Model 1 — Linear Regression
# ---------------------------------------------------------

linear_model = Pipeline(
    steps=[
        (
            "preprocessor",
            preprocessor
        ),
        (
            "model",
            LinearRegression()
        )
    ]
)


# ---------------------------------------------------------
# Model 2 — Random Forest
# ---------------------------------------------------------

random_forest_model = Pipeline(
    steps=[
        (
            "preprocessor",
            preprocessor
        ),
        (
            "model",
            RandomForestRegressor(
                n_estimators=200,
                max_depth=15,
                random_state=42,
                n_jobs=-1
            )
        )
    ]
)


# ---------------------------------------------------------
# Evaluation function
# ---------------------------------------------------------

def evaluate_model(name, model):

    model.fit(
        X_train,
        y_train
    )

    predictions = model.predict(
        X_test
    )

    mae = mean_absolute_error(
        y_test,
        predictions
    )

    rmse = mean_squared_error(
        y_test,
        predictions
    ) ** 0.5

    r2 = r2_score(
        y_test,
        predictions
    )

    print("\n--------------------------------")
    print(name)
    print("--------------------------------")

    print(
        f"MAE  : {mae:.4f}"
    )

    print(
        f"RMSE : {rmse:.4f}"
    )

    print(
        f"R2   : {r2:.4f}"
    )

    return model, mae, rmse, r2


# ---------------------------------------------------------
# Train models
# ---------------------------------------------------------

linear_model, linear_mae, linear_rmse, linear_r2 = (
    evaluate_model(
        "Linear Regression",
        linear_model
    )
)

random_forest_model, rf_mae, rf_rmse, rf_r2 = (
    evaluate_model(
        "Random Forest Regressor",
        random_forest_model
    )
)


# ---------------------------------------------------------
# Select model
# ---------------------------------------------------------

# For regression:
# Lower MAE/RMSE is better.
# Higher R2 is better.

if (
    rf_rmse < linear_rmse
    and rf_mae < linear_mae
):
    best_model = random_forest_model
    best_name = "Random Forest Regressor"
else:
    best_model = linear_model
    best_name = "Linear Regression"


# ---------------------------------------------------------
# Save model
# ---------------------------------------------------------

model_path = os.path.join(
    MODEL_DIR,
    "demand_prediction_model.pkl"
)

joblib.dump(
    best_model,
    model_path
)


# ---------------------------------------------------------
# Final output
# ---------------------------------------------------------

print("\n================================")
print("MODEL TRAINING COMPLETED")
print("================================")

print(
    "Selected model:",
    best_name
)

print(
    "Saved model:",
    model_path
)