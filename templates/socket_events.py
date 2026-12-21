import logging

from flask import session
from flask_socketio import emit, join_room
from flask_jwt_extended import decode_token

from models import db, User, Donor, BloodRequest

logger = logging.getLogger(__name__)

# Temporary tracking state for this single-server application.
# It is cleared when Flask restarts.
active_tracking = {}


def register_socket_events(socketio):

    def get_user():
        user_id = session.get("socket_user_id")
        if not user_id:
            return None
        return db.session.get(User, user_id)

    def get_request(request_id):
        try:
            request_id = int(request_id)
        except (TypeError, ValueError):
            return None

        return db.session.get(BloodRequest, request_id)

    def request_room(request_id):
        return f"request_{request_id}"

    def get_assigned_donor(user, blood_request):
        if not user or user.role != "donor":
            return None

        donor = Donor.query.filter_by(user_id=user.id).first()

        if not donor or not blood_request:
            return None

        if blood_request.status != "matched":
            return None

        if blood_request.matched_donor_id != donor.id:
            return None

        return donor

    # ---------------- AUTHENTICATION ----------------

    @socketio.on("connect")
    def handle_connect(auth=None):

        if not isinstance(auth, dict) or not auth.get("token"):
            logger.warning("Socket rejected: JWT missing")
            return False

        try:
            claims = decode_token(auth["token"])
            user_id = int(claims.get("sub"))

            user = db.session.get(User, user_id)

            if not user or str(user.status).lower() != "active":
                logger.warning("Socket rejected: inactive or missing user")
                return False

            session["socket_user_id"] = user.id
            session["socket_user_role"] = user.role

            # Private room for account-specific hospital alerts.
            if user.role == "hospital":
                join_room(f"hospital_user_{user.id}")

            emit("socket_authenticated", {
                "user_id": user.id,
                "role": user.role
            })

            logger.info(
                "Socket authenticated: user=%s role=%s",
                user.id,
                user.role
            )

            return True

        except Exception:
            logger.exception("Socket JWT authentication failed")
            return False

    @socketio.on("disconnect")
    def handle_disconnect(reason=None):
        user_id = session.get("socket_user_id")
        logger.info("Socket disconnected: user=%s", user_id)

        # Stop any tracking session owned by this connection.
        from flask import request as flask_request
        sid = flask_request.sid

        for request_id, tracking in list(active_tracking.items()):
            if tracking.get("sid") == sid:
                active_tracking.pop(request_id, None)
                socketio.emit(
                    "tracking_paused",
                    {
                        "request_id": request_id,
                        "reason": "Donor disconnected. Location sharing stopped."
                    },
                    room=request_room(request_id)
                )

    # ---------------- PATIENT JOINS TRACKING ----------------

    @socketio.on("join_tracking_room")
    def handle_join_tracking_room(data):

        user = get_user()

        if not user or user.role != "user":
            emit("error", {"message": "Patient authentication required"})
            return

        if not isinstance(data, dict):
            emit("error", {"message": "Invalid request"})
            return

        blood_request = get_request(data.get("request_id"))

        if not blood_request:
            emit("error", {"message": "Blood request not found"})
            return

        if blood_request.user_id != user.id:
            emit("error", {"message": "You cannot view this request"})
            return

        if blood_request.status != "matched":
            emit("error", {
                "message": "Tracking is available after a donor is matched"
            })
            return

        room = request_room(blood_request.id)
        join_room(room)

        emit("joined_room", {
            "room": room,
            "request_id": blood_request.id,
            "status": blood_request.status,
            "navigation": {
                "address_text": blood_request.location or "Hospital location",
                "gmaps_directions": (
                    "https://www.google.com/maps/dir/?api=1"
                    f"&destination={blood_request.latitude},"
                    f"{blood_request.longitude}"
                    if blood_request.latitude is not None
                    and blood_request.longitude is not None
                    else None
                ),
                "osm_directions": (
                    "https://www.openstreetmap.org/directions"
                    f"?engine=fossgis_osrm_car&route=;"
                    f"{blood_request.latitude},{blood_request.longitude}"
                    if blood_request.latitude is not None
                    and blood_request.longitude is not None
                    else None
                )
            },
            "tracking_active": blood_request.id in active_tracking,
            "message": f"Connected to Request #{blood_request.id}"
        })

        tracking = active_tracking.get(blood_request.id)

        if tracking and tracking.get("latitude") is not None:
            emit("location_updated", {
                "request_id": blood_request.id,
                "latitude": tracking["latitude"],
                "longitude": tracking["longitude"]
            })

    # ---------------- DONOR STARTS SHARING ----------------

    @socketio.on("start_tracking")
    def handle_start_tracking(data):

        user = get_user()

        if not isinstance(data, dict):
            emit("error", {"message": "Invalid tracking request"})
            return

        blood_request = get_request(data.get("request_id"))
        donor = get_assigned_donor(user, blood_request)

        if not donor:
            emit("error", {
                "message": "You are not the matched donor for this request"
            })
            return

        from flask import request as flask_request

        active_tracking[blood_request.id] = {
            "donor_id": donor.id,
            "user_id": user.id,
            "sid": flask_request.sid,
            "latitude": donor.latitude,
            "longitude": donor.longitude
        }

        emit("tracking_started", {
            "request_id": blood_request.id,
            "message": "Location sharing started"
        })

        emit("joined_room", {
            "request_id": blood_request.id,
            "navigation": {
                "address_text": (
                    blood_request.location
                    or "Destination address not provided"
                ),
                "latitude": blood_request.latitude,
                "longitude": blood_request.longitude,
                "gmaps_directions": (
                    "https://www.google.com/maps/dir/?api=1"
                    f"&destination={blood_request.latitude},{blood_request.longitude}"
                    if blood_request.latitude is not None
                    and blood_request.longitude is not None
                    else None
                ),
                "osm_directions": (
                    "https://www.openstreetmap.org/directions"
                    f"?engine=fossgis_osrm_car&route=;"
                    f"{blood_request.latitude},{blood_request.longitude}"
                    if blood_request.latitude is not None
                    and blood_request.longitude is not None
                    else None
                )
            }
        })
        
        socketio.emit(
            "tracking_status",
            {
                "request_id": blood_request.id,
                "message": "Donor started sharing location"
            },
            room=request_room(blood_request.id)
        )

    # ---------------- DONOR GPS UPDATES ----------------

    @socketio.on("location_update")
    def handle_location_update(data):

        user = get_user()

        if not isinstance(data, dict):
            emit("error", {"message": "Invalid location data"})
            return

        blood_request = get_request(data.get("request_id"))
        donor = get_assigned_donor(user, blood_request)

        if not donor:
            emit("error", {
                "message": "You are not authorized to share this location"
            })
            return

        tracking = active_tracking.get(blood_request.id)

        from flask import request as flask_request

        if not tracking or tracking.get("sid") != flask_request.sid:
            emit("tracking_paused", {
                "request_id": blood_request.id,
                "reason": "Start location sharing first"
            })
            return

        try:
            latitude = float(data["latitude"])
            longitude = float(data["longitude"])
        except (KeyError, TypeError, ValueError):
            emit("error", {"message": "Valid GPS coordinates are required"})
            return

        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            emit("error", {"message": "GPS coordinates are out of range"})
            return

        tracking["latitude"] = latitude
        tracking["longitude"] = longitude

        # Update the donor's saved last-known location.
        donor.latitude = latitude
        donor.longitude = longitude

        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            logger.exception("Could not save donor location")
            emit("error", {"message": "Could not save location"})
            return

        # Send coordinates only to this request's authorized patient room.
        socketio.emit(
            "location_updated",
            {
                "request_id": blood_request.id,
                "latitude": latitude,
                "longitude": longitude
            },
            room=request_room(blood_request.id)
        )

    # ---------------- DONOR STOPS SHARING ----------------

    @socketio.on("stop_tracking")
    def handle_stop_tracking(data):

        user = get_user()

        if not isinstance(data, dict):
            emit("error", {"message": "Invalid tracking request"})
            return

        blood_request = get_request(data.get("request_id"))
        donor = get_assigned_donor(user, blood_request)

        if not donor:
            emit("error", {"message": "Tracking permission denied"})
            return

        tracking = active_tracking.get(blood_request.id)

        from flask import request as flask_request

        if not tracking or tracking.get("sid") != flask_request.sid:
            emit("error", {"message": "No active tracking session"})
            return

        active_tracking.pop(blood_request.id, None)

        emit("tracking_stopped", {
            "request_id": blood_request.id,
            "message": "Location sharing stopped"
        })

        socketio.emit(
            "tracking_paused",
            {
                "request_id": blood_request.id,
                "reason": "Donor stopped sharing location"
            },
            room=request_room(blood_request.id)
        )