from predict_demand import predict_demand


prediction = predict_demand(
    day_of_week=1,
    month=9,
    blood_group="A+",
    location="Bangalore",
    normal_requests=2,
    high_requests=1,
    emergency_requests=1,
    total_requests=4,
    units_requested=8,
    previous_day_demand=6
)

print("Predicted next-day demand:", prediction)