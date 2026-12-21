from flask import Blueprint, jsonify
from models import BloodRequest
from services.emergency_service import EmergencyService

emergency_bp = Blueprint("emergency", __name__)

@emergency_bp.route("/emergency/<int:request_id>", methods=["GET"])
def emergency(request_id):

    blood_request = BloodRequest.query.get(request_id)

    if blood_request is None:
        return jsonify({
            "error": "Blood Request Not Found"
        }), 404

    result = EmergencyService.process_request(blood_request)

    return jsonify(result)