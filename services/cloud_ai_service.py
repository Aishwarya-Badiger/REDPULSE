
from datetime import date

from models import BloodRequest, BloodInventory
from services.allocation_service import AllocationService
from services.notification_service import NotificationService
from services.matching_services import MatchingService
import services.socket_service as socket_service

from ml.predict_demand import predict_demand
from ml.predict_shortage import predict_shortage


class CloudAIService:

    @staticmethod
    def smart_allocate(request_id):

        # 1. Retrieve the blood request
        request = BloodRequest.query.get(request_id)

        if not request:
            return {
                "status": "ERROR",
                "message": "Request not found"
            }

        # 2. Calculate current inventory for the requested blood group
        inventories = BloodInventory.query.filter_by(
            blood_group=request.blood_group
        ).all()

        current_inventory = sum(
            max(0, int(item.units or 0))
            for item in inventories
        )

        # 3. Calculate request statistics
        requests = BloodRequest.query.filter_by(
            blood_group=request.blood_group
        ).all()

        total_requests = len(requests)

        normal_requests = sum(
            1 for item in requests
            if (item.priority or "normal").lower() == "normal"
        )

        high_requests = sum(
            1 for item in requests
            if (item.priority or "").lower() == "high"
        )

        emergency_requests = sum(
            1 for item in requests
            if (item.priority or "").lower() in (
                "emergency", "critical"
            )
        )

        units_requested = sum(
            max(0, int(item.units or 0))
            for item in requests
        )

        location = request.location or "Unknown"
        today = date.today()

        # Fallback because the request model has no request timestamp
        previous_day_demand = float(units_requested)

        # 4. Predict blood demand
        predicted_demand = None
        demand_error = None

        try:
            predicted_demand = predict_demand(
                day_of_week=today.weekday(),
                month=today.month,
                blood_group=request.blood_group,
                location=location,
                normal_requests=normal_requests,
                high_requests=high_requests,
                emergency_requests=emergency_requests,
                total_requests=total_requests,
                units_requested=units_requested,
                previous_day_demand=previous_day_demand
            )
        except Exception as exc:
            demand_error = str(exc)

        # 5. Predict blood shortage risk
        shortage_result = None
        shortage_error = None

        if predicted_demand is not None:
            try:
                shortage_result = predict_shortage(
                    blood_group=request.blood_group,
                    location=location,
                    current_inventory=current_inventory,
                    predicted_demand=predicted_demand,
                    previous_day_demand=previous_day_demand,
                    normal_requests=normal_requests,
                    high_requests=high_requests,
                    emergency_requests=emergency_requests,
                    total_requests=total_requests
                )
            except Exception as exc:
                shortage_error = str(exc)

        # 6. Preserve the existing blood-bank allocation algorithm
        allocation = AllocationService.allocate_blood(
            request.blood_group,
            request.units
        )

        ai_analysis = {
            "current_inventory": current_inventory,
            "predicted_demand": predicted_demand,
            "demand_model_status": (
                "SUCCESS"
                if predicted_demand is not None
                else "ERROR"
            ),
            "shortage_model_status": (
                "SUCCESS"
                if shortage_result is not None
                else "ERROR"
            ),
            "shortage_risk": (
                shortage_result.get("shortage_risk")
                if shortage_result else None
            ),
            "shortage_probability": (
                shortage_result.get("risk_probability")
                if shortage_result else None
            )
        }

        if demand_error:
            ai_analysis["demand_model_error"] = demand_error

        if shortage_error:
            ai_analysis["shortage_model_error"] = shortage_error

        # 7. Allocate from a blood bank if stock is available
        if allocation.get("status") == "AVAILABLE":
            allocation["decision"] = "ALLOCATE_FROM_BANK"

            return {
                "status": "SUCCESS",
                "request_id": request.id,
                "decision": "ALLOCATE_FROM_BANK",
                "blood_bank": allocation,
                "ai_analysis": ai_analysis
            }

        # 8. Find compatible donors within 10 km
        try:
            matching_donors = MatchingService.find_matching_donors(
                request,
                max_distance_km=10
            )
        except Exception as exc:
            return {
                "status": "ERROR",
                "request_id": request.id,
                "message": "Donor matching failed",
                "error": str(exc),
                "blood_bank": allocation,
                "ai_analysis": ai_analysis
            }

        donor_notifications = []
        notification_errors = []

        # 9. Notify matching donors
        for match in matching_donors:
            donor = match["donor"]
            distance_km = match.get("distance_km")

            try:
                notification = NotificationService.send_notification(
                    donor,
                    request
                )

                # Ensure the notification payload includes distance
                if isinstance(notification, dict):
                    notification = {
                        **notification,
                        "blood_group": request.blood_group,
                        "request_id": request.id,
                        "distance_km": distance_km
                    }
                else:
                    notification = {
                        "status": "SENT",
                        "donor_id": getattr(donor, "id", None),
                        "blood_group": request.blood_group,
                        "request_id": request.id,
                        "distance_km": distance_km,
                        "result": str(notification)
                    }

                # Emit the real-time event when Socket.IO is available
                if socket_service.socketio:
                    socket_service.socketio.emit(
                        "new_notification",
                        notification
                    )

                donor_notifications.append(notification)

            except Exception as exc:
                notification_errors.append({
                    "donor_id": getattr(donor, "id", None),
                    "distance_km": distance_km,
                    "error": str(exc)
                })

        # 10. Decide the next action
        if donor_notifications:
            decision = "NOTIFY_DONORS"
        else:
            decision = "ESCALATE_EMERGENCY"

        response = {
            "status": "SUCCESS",
            "request_id": request.id,
            "decision": decision,
            "blood_bank": allocation,
            "ai_analysis": ai_analysis,
            "matching_donors_found": len(matching_donors),
            "notifications_sent": len(donor_notifications),
            "notifications": donor_notifications
        }

        if notification_errors:
            response["notification_errors"] = notification_errors

        return response
