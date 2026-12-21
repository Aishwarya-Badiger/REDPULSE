import os
import random
import pandas as pd


OUTPUT_DIR = "ml/data"
OUTPUT_FILE = os.path.join(
    OUTPUT_DIR,
    "blood_shortage_dataset.csv"
)

BLOOD_GROUPS = [
    "A+", "A-",
    "B+", "B-",
    "AB+", "AB-",
    "O+", "O-"
]

LOCATIONS = [
    "Bangalore",
    "Hubli"
]


def generate_dataset():

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    rows = []

    # Synthetic prototype data.
    # This dataset is generated for ML experimentation
    # and is not real hospital data.

    for _ in range(5000):

        blood_group = random.choice(BLOOD_GROUPS)
        location = random.choice(LOCATIONS)

        current_inventory = random.randint(0, 40)

        predicted_demand = random.randint(1, 30)

        emergency_requests = random.randint(0, 5)

        high_requests = random.randint(0, 6)

        normal_requests = random.randint(0, 10)

        total_requests = (
            emergency_requests
            + high_requests
            + normal_requests
        )

        previous_day_demand = random.randint(1, 30)

        # Demand pressure
        demand_pressure = (
            predicted_demand
            + emergency_requests * 2
            + high_requests
        )

        # Synthetic shortage rule used ONLY
        # to create training labels.
        shortage_score = (
            demand_pressure
            - current_inventory
        )

        if shortage_score >= 5:
            shortage_risk = 1
        else:
            shortage_risk = 0

        rows.append({
            "blood_group": blood_group,
            "location": location,
            "current_inventory": current_inventory,
            "predicted_demand": predicted_demand,
            "previous_day_demand": previous_day_demand,
            "normal_requests": normal_requests,
            "high_requests": high_requests,
            "emergency_requests": emergency_requests,
            "total_requests": total_requests,
            "shortage_risk": shortage_risk
        })

    df = pd.DataFrame(rows)

    df.to_csv(
        OUTPUT_FILE,
        index=False
    )

    print("\nShortage dataset generated successfully.")

    print(
        f"Rows: {len(df)}"
    )

    print(
        f"Saved to: {OUTPUT_FILE}"
    )

    print("\nShortage distribution:")

    print(
        df["shortage_risk"]
        .value_counts()
    )

    print("\nSample records:")

    print(
        df.head(10).to_string(
            index=False
        )
    )


if __name__ == "__main__":
    generate_dataset()