from datetime import datetime

notifications = []


class NotificationService:

    @staticmethod
    def send_notification(donor, request):

        notification = {
            "notification_id": len(notifications) + 1,
            "donor_id": donor.id,
            "donor_name": donor.user.name,
            "blood_group": donor.blood_group,
            "request_id": request.id,
            "status": "SENT",
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }

        notifications.append(notification)

        return notification

    @staticmethod
    def get_notifications():
        return notifications