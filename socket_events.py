
"""
REDPULSE — Secure Real-Time Socket.IO Events & Live Tracking

Features:
- JWT authentication for Socket.IO connections
- Patient and donor role verification
- Private tracking rooms per blood request
- Matched-donor authorization
- Controlled GPS updates
- Donor and destination coordinates for map markers
- Tracking stop and disconnect handling

Uses the existing User, Donor and BloodRequest models.
"""

import logging

from flask import session, request as flask_request
from flask_socketio import emit, join_room
from flask_jwt_extended import decode_token

from models import db, User, Donor, BloodRequest

logger = logging.getLogger(__name__)

# Temporary state for a single-server application.
# This is cleared when Flask restarts.
active_tracking = {}


def register_socket_events(socketio):

    # --------------------------------------------------
    # HELPER FUNCTIONS
    # --------------------------------------------------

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

        if not user or str(user.role).lower() != "donor":
            return None

        if not blood_request:
            return None

        donor = Donor.query.filter_by(user_id=user.id).first()

        if not donor:
            return None

        if blood_request.status != "matched":
            return None

        if blood_request.matched_donor_id != donor.id:
            return None

        return donor

    def get_navigation_data(blood_request):

        latitude = blood_request.latitude
        longitude = blood_request.longitude

        return {
            "address_text": (
                blood_request.location
                or "Destination address not provided"
            ),
            "latitude": latitude,
            "longitude": longitude,
            "gmaps_directions": (
                "https://www.google.com/maps/dir/?api=1"
                f"&destination={latitude},{longitude}"
                if latitude is not None and longitude is not None
                else None
            ),
            "osm_directions": (
                "https://www.openstreetmap.org/directions"
                f"?engine=fossgis_osrm_car&route=;{latitude},{longitude}"
                if latitude is not None and longitude is not None
                else None
            )
        }

    # --------------------------------------------------
    # 1. SOCKET.IO JWT AUTHENTICATION
    # --------------------------------------------------

    @socketio.on("connect")
    def handle_connect(auth=None):

        if not isinstance(auth, dict) or not auth.get("token"):
            logger.warning("Socket rejected: JWT missing")
            return False

        try:
            token = auth["token"]

            if isinstance(token, str) and token.startswith("Bearer "):
                token = token[7:]

            claims = decode_token(token)

            user_id = claims.get("sub")

            if user_id is None:
                logger.warning("Socket rejected: JWT identity missing")
                return False

            try:
                user_id = int(user_id)
            except (TypeError, ValueError):
                logger.warning("Socket rejected: invalid user ID")
                return False

            user = db.session.get(User, user_id)

            if not user or str(user.status).lower() != "active":
                logger.warning("Socket rejected: inactive or missing user")
                return False

            role = str(user.role).lower().strip()

            if role not in ("user", "donor", "hospital", "admin"):
                logger.warning(
                    "Socket rejected: unauthorized role %s",
                    role
                )
                return False

            if role == "donor":
                donor = Donor.query.filter_by(user_id=user.id).first()

                if not donor:
                    logger.warning(
                        "Socket rejected: donor profile not found"
                    )
                    return False

            session["socket_user_id"] = user.id
            session["socket_user_role"] = role

            # Private room for account-specific hospital/admin alerts.
            if role in ("hospital", "admin"):
                join_room(f"hospital_user_{user.id}")

            emit("socket_authenticated", {
                "user_id": user.id,
                "role": role
            })

            logger.info(
                "Socket authenticated: user=%s role=%s",
                user.id,
                role
            )

            return True

        except Exception:
            logger.exception("Socket JWT authentication failed")
            return False

    # --------------------------------------------------
    # 2. SOCKET DISCONNECT
    # --------------------------------------------------

    @socketio.on("disconnect")
    def handle_disconnect(reason=None):

        sid = flask_request.sid

        logger.info(
            "Socket disconnected: user=%s reason=%s",
            session.get("socket_user_id"),
            reason
        )

        # Stop sharing only for sessions owned by this connection.
        for request_id, tracking in list(active_tracking.items()):

            if tracking.get("sid") == sid:

                active_tracking.pop(request_id, None)

                socketio.emit(
                    "tracking_paused",
                    {
                        "request_id": request_id,
                        "reason": (
                            "Donor disconnected. "
                            "Location sharing stopped."
                        )
                    },
                    room=request_room(request_id)
                )

    # --------------------------------------------------
    # 3. PATIENT JOINS TRACKING ROOM
    # --------------------------------------------------

    @socketio.on("join_tracking_room")
    def handle_join_tracking_room(data):

        user = get_user()

        if not user or str(user.role).lower() != "user":
            emit("error", {
                "message": "Patient authentication required"
            })
            return

        if not isinstance(data, dict):
            emit("error", {"message": "Invalid tracking request"})
            return

        blood_request = get_request(data.get("request_id"))

        if not blood_request:
            emit("error", {"message": "Blood request not found"})
            return

        # Verify request ownership.
        if blood_request.user_id != user.id:
            emit("error", {
                "message": "You cannot view this request"
            })
            return


        room = request_room(blood_request.id)
        join_room(room)

        emit("joined_room", {
            "room": room,
            "request_id": blood_request.id,
            "status": blood_request.status,
            "navigation": get_navigation_data(blood_request),
            "tracking_active": blood_request.id in active_tracking,
            "message": f"Connected to Request #{blood_request.id}"
        })

        # Send the latest donor coordinates if tracking is active.
        tracking = active_tracking.get(blood_request.id)

        if (
            tracking
            and tracking.get("latitude") is not None
            and tracking.get("longitude") is not None
        ):

            emit("location_updated", {
                "request_id": blood_request.id,
                "latitude": tracking["latitude"],
                "longitude": tracking["longitude"]
            })

    # --------------------------------------------------
    # 4. DONOR STARTS LIVE TRACKING
    # --------------------------------------------------

    @socketio.on("start_tracking")
    def handle_start_tracking(data):

        user = get_user()

        if not isinstance(data, dict):
            emit("error", {
                "message": "Invalid tracking request"
            })
            return

        blood_request = get_request(data.get("request_id"))
        donor = get_assigned_donor(user, blood_request)

        if not donor:
            emit("error", {
                "message": (
                    "You are not the matched donor for this request"
                )
            })
            return

        sid = flask_request.sid

        # Create or replace the active tracking state.
        active_tracking[blood_request.id] = {
            "donor_id": donor.id,
            "user_id": user.id,
            "sid": sid,
            "latitude": donor.latitude,
            "longitude": donor.longitude
        }

        # Notify the donor browser.
        emit("tracking_started", {
            "request_id": blood_request.id,
            "message": "Location sharing started"
        })

        # Send destination details to the donor browser too.
        # This allows the donor's map to display the destination marker.
        emit("joined_room", {
            "request_id": blood_request.id,
            "status": blood_request.status,
            "navigation": get_navigation_data(blood_request),
            "message": f"Tracking Request #{blood_request.id}"
        })

        # Notify the patient in the private request room.
        socketio.emit(
            "tracking_status",
            {
                "request_id": blood_request.id,
                "message": "Donor started sharing location"
            },
            room=request_room(blood_request.id)
        )

        # If the donor already has saved coordinates, send them
        # to the patient immediately.
        if (
            donor.latitude is not None
            and donor.longitude is not None
        ):

            socketio.emit(
                "location_updated",
                {
                    "request_id": blood_request.id,
                    "latitude": donor.latitude,
                    "longitude": donor.longitude
                },
                room=request_room(blood_request.id)
            )

        logger.info(
            "Donor %s started tracking Request %s",
            donor.id,
            blood_request.id
        )

    # --------------------------------------------------
    # 5. DONOR SENDS GPS LOCATION
    # --------------------------------------------------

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
                "message": (
                    "You are not authorized to share this location"
                )
            })
            return

        tracking = active_tracking.get(blood_request.id)
        sid = flask_request.sid

        # Only the connection that started tracking can send updates.
        if not tracking or tracking.get("sid") != sid:
            emit("tracking_paused", {
                "request_id": blood_request.id,
                "reason": "Start location sharing first"
            })
            return

        try:
            latitude = float(data["latitude"])
            longitude = float(data["longitude"])

        except (KeyError, TypeError, ValueError):
            emit("error", {
                "message": "Valid GPS coordinates are required"
            })
            return

        if not (-90 <= latitude <= 90):
            emit("error", {
                "message": "Latitude is out of range"
            })
            return

        if not (-180 <= longitude <= 180):
            emit("error", {
                "message": "Longitude is out of range"
            })
            return

        tracking["latitude"] = latitude
        tracking["longitude"] = longitude

        # Update the donor's saved last-known coordinates.
        donor.latitude = latitude
        donor.longitude = longitude

        try:
            db.session.commit()

        except Exception:
            db.session.rollback()

            logger.exception("Could not save donor location")

            emit("error", {
                "message": "Could not save location"
            })
            return

        payload = {
            "request_id": blood_request.id,
            "latitude": latitude,
            "longitude": longitude
        }

        # Send coordinates only to the authorized patient room.
        socketio.emit(
            "location_updated",
            payload,
            room=request_room(blood_request.id)
        )

        logger.debug(
            "GPS updated for donor %s, request %s",
            donor.id,
            blood_request.id
        )

    # --------------------------------------------------
    # 6. DONOR STOPS LIVE TRACKING
    # --------------------------------------------------

    @socketio.on("stop_tracking")
    def handle_stop_tracking(data):

        user = get_user()

        if not isinstance(data, dict):
            emit("error", {"message": "Invalid tracking request"})
            return

        blood_request = get_request(data.get("request_id"))
        donor = get_assigned_donor(user, blood_request)

        if not donor:
            emit("error", {
                "message": "Tracking permission denied"
            })
            return

        tracking = active_tracking.get(blood_request.id)
        sid = flask_request.sid

        if not tracking or tracking.get("sid") != sid:
            emit("error", {
                "message": "No active tracking session"
            })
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
                "reason": "Donor stopped location sharing"
            },
            room=request_room(blood_request.id)
        )

        logger.info(
            "Donor %s stopped tracking Request %s",
            donor.id,
            blood_request.id
        )
