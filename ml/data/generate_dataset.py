import os
import random
from datetime import datetime, timedelta

import pandas as pd


# ---------------------------------------------------------
# Configuration
# ---------------------------------------------------------

NUM_DAYS = 730          # 2 years of historical data
OUTPUT_DIR = "ml/data"
OUTPUT_FILE = os.path.join(
    OUTPUT_DIR,
    "blood_demand_dataset.csv"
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

PRIORITIES = [
    "normal",
    "high",
    "emergency"
]


# Approximate relative demand patterns.
# These are synthetic assumptions for prototype training,
# not medical statistics.
BLOOD_GROUP_WEIGHT = {
    "A+": 1.00,
    "A-": 0.35,
    "B+": 0.90,
    "B-": 0.30,
    "AB+": 0.40,
    "AB-": 0.15,
    "O+": 1.20,
    "O-": 0.45
}


# ---------------------------------------------------------
# Generate historical daily demand
# ---------------------------------------------------------

def generate_dataset():

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    rows = []

    start_date = datetime.now() - timedelta(days=NUM_DAYS)

    for day_number in range(NUM_DAYS):

        current_date = start_date + timedelta(days=day_number)

        day_of_week = current_date.weekday()
        month = current_date.month

        # Weekly variation
        if day_of_week >= 5:
            weekend_factor = 1.15
        else:
            weekend_factor = 1.0

        # Small seasonal variation
        seasonal_factor = 1.0

        if month in [6, 7, 8]:
            seasonal_factor = 1.10
        elif month in [12, 1]:
            seasonal_factor = 1.05

        for blood_group in BLOOD_GROUPS:

            blood_weight = BLOOD_GROUP_WEIGHT[blood_group]

            # Base number of requests
            base_requests = random.randint(1, 5)

            total_requests = max(
                1,
                int(
                    base_requests
                    * blood_weight
                    * weekend_factor
                    * seasonal_factor
                )
            )

            # Priority distribution
            emergency_requests = random.randint(
                0,
                min(2, total_requests)
            )

            remaining = total_requests - emergency_requests

            high_requests = random.randint(
                0,
                min(remaining, 2)
            )

            normal_requests = (
                remaining - high_requests
            )

            # Units requested
            normal_units = normal_requests * random.randint(1, 3)

            high_units = high_requests * random.randint(2, 4)

            emergency_units = (
                emergency_requests * random.randint(2, 5)
            )

            total_units = (
                normal_units
                + high_units
                + emergency_units
            )

            for location in LOCATIONS:

                # Slightly different demand between locations
                location_factor = (
                    1.15 if location == "Bangalore"
                    else 0.75
                )

                location_units = max(
                    1,
                    int(total_units * location_factor)
                )

                rows.append({
                    "date": current_date.strftime("%Y-%m-%d"),
                    "day_of_week": day_of_week,
                    "month": month,
                    "blood_group": blood_group,
                    "location": location,
                    "normal_requests": normal_requests,
                    "high_requests": high_requests,
                    "emergency_requests": emergency_requests,
                    "total_requests": total_requests,
                    "units_requested": location_units
                })

    df = pd.DataFrame(rows)

    # -----------------------------------------------------
    # Create previous-day demand feature
    # -----------------------------------------------------

    df = df.sort_values(
        ["blood_group", "location", "date"]
    ).reset_index(drop=True)

    df["previous_day_demand"] = (
        df.groupby(
            ["blood_group", "location"]
        )["units_requested"]
        .shift(1)
    )

    # First day's previous demand is unavailable.
    # Replace it with zero.
    df["previous_day_demand"] = (
        df["previous_day_demand"]
        .fillna(0)
    )

    # -----------------------------------------------------
    # Create target: next-day demand
    # -----------------------------------------------------

    df["next_day_demand"] = (
        df.groupby(
            ["blood_group", "location"]
        )["units_requested"]
        .shift(-1)
    )

    # Last day has no next-day target.
    df = df.dropna(
        subset=["next_day_demand"]
    )

    df["next_day_demand"] = (
        df["next_day_demand"]
        .astype(int)
    )

    # -----------------------------------------------------
    # Save dataset
    # -----------------------------------------------------

    df.to_csv(
        OUTPUT_FILE,
        index=False
    )

    print("\nDataset generated successfully.")
    print(
        f"Rows: {len(df)}"
    )
    print(
        f"Saved to: {OUTPUT_FILE}"
    )

    print("\nBlood groups:")
    print(
        df["blood_group"]
        .value_counts()
    )

    print("\nSample records:")
    print(
        df.head(10).to_string(
            index=False
        )
    )


# ---------------------------------------------------------
# Main
# ---------------------------------------------------------

if __name__ == "__main__":
    generate_dataset()