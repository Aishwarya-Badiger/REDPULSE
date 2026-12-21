import os
import joblib
import pandas as pd

from sklearn.model_selection import train_test_split
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder
from sklearn.pipeline import Pipeline

from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import RandomForestClassifier

from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score
)


DATA_PATH = os.path.join(
    "ml",
    "data",
    "blood_shortage_dataset.csv"
)

MODEL_DIR = os.path.join(
    "ml",
    "models"
)

MODEL_PATH = os.path.join(
    MODEL_DIR,
    "shortage_prediction_model.pkl"
)


FEATURES = [
    "blood_group",
    "location",
    "current_inventory",
    "predicted_demand",
    "previous_day_demand",
    "normal_requests",
    "high_requests",
    "emergency_requests",
    "total_requests"
]

TARGET = "shortage_risk"


def main():

    os.makedirs(MODEL_DIR, exist_ok=True)

    df = pd.read_csv(DATA_PATH)

    print("\nDataset loaded successfully.")
    print("Rows:", len(df))

    X = df[FEATURES]
    y = df[TARGET]

    categorical_features = [
        "blood_group",
        "location"
    ]

    numeric_features = [
        "current_inventory",
        "predicted_demand",
        "previous_day_demand",
        "normal_requests",
        "high_requests",
        "emergency_requests",
        "total_requests"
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

    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y,
        test_size=0.20,
        random_state=42,
        stratify=y
    )

    models = {

        "Logistic Regression":
            LogisticRegression(
                max_iter=1000
            ),

        "Random Forest Classifier":
            RandomForestClassifier(
                n_estimators=200,
                max_depth=15,
                random_state=42,
                n_jobs=-1
            )
    }

    results = {}

    for name, model in models.items():

        pipeline = Pipeline(
            steps=[
                (
                    "preprocessor",
                    preprocessor
                ),
                (
                    "model",
                    model
                )
            ]
        )

        pipeline.fit(
            X_train,
            y_train
        )

        predictions = pipeline.predict(
            X_test
        )

        accuracy = accuracy_score(
            y_test,
            predictions
        )

        precision = precision_score(
            y_test,
            predictions,
            zero_division=0
        )

        recall = recall_score(
            y_test,
            predictions,
            zero_division=0
        )

        f1 = f1_score(
            y_test,
            predictions,
            zero_division=0
        )

        results[name] = {
            "pipeline": pipeline,
            "accuracy": accuracy,
            "precision": precision,
            "recall": recall,
            "f1": f1
        }

        print("\n" + "=" * 45)
        print(name)
        print("=" * 45)

        print(
            f"Accuracy : {accuracy:.4f}"
        )

        print(
            f"Precision: {precision:.4f}"
        )

        print(
            f"Recall   : {recall:.4f}"
        )

        print(
            f"F1 Score : {f1:.4f}"
        )

    # Select model using F1 score
    selected_name = max(
        results,
        key=lambda name: results[name]["f1"]
    )

    selected_model = results[
        selected_name
    ]["pipeline"]

    joblib.dump(
        selected_model,
        MODEL_PATH
    )

    print("\n" + "=" * 45)
    print("SELECTED MODEL")
    print("=" * 45)

    print(selected_name)

    print(
        f"\nModel saved to:\n{MODEL_PATH}"
    )


if __name__ == "__main__":
    main()