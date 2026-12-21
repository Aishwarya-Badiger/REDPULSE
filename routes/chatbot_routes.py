"""
REDPULSE Public AI Chatbot API
Anonymous access for general platform questions.
Private application operations remain protected by their own routes.
"""

import logging
import re
import json

from flask import Blueprint, request, jsonify, Response, stream_with_context
from services.chatbot_service import ChatbotService

chatbot_bp = Blueprint("chatbot_bp", __name__)
logger = logging.getLogger(__name__)


CHATBOT_FAQS = [
    {"id": "create-request", "question": "How do I create a blood request?", "category": "Blood Requests"},
    {"id": "track-request", "question": "How can I track my blood request?", "category": "Blood Requests"},
    {"id": "request-history", "question": "Where can I see my previous requests?", "category": "Blood Requests"},
    {"id": "find-donors", "question": "How does REDPULSE connect patients with donors?", "category": "Donors"},
    {"id": "blood-groups", "question": "What are the different blood groups?", "category": "Blood Donation"},
    {"id": "donation-process", "question": "What happens during blood donation?", "category": "Blood Donation"},
    {"id": "donation-eligibility", "question": "Who can donate blood?", "category": "Blood Donation"},
    {"id": "blood-compatibility", "question": "Why is blood crossmatching important?", "category": "Blood Donation"},
]


FAQ_ANSWERS = {
    "how do i create a blood request":
        "To create a blood request:\n1. Sign in to REDPULSE.\n2. Open the Request Blood option or your User Dashboard.\n3. Enter the required blood group, units, hospital and contact details.\n4. Submit the request. The platform can then coordinate potential donor notifications. For an emergency, contact a hospital directly as well.",

    "how can i track my blood request":
        "Sign in to REDPULSE and open your User Dashboard to check your request status. Use the Live Tracking option if it is available for your request. You can also check Request History for previous requests.",

    "where can i see my previous requests":
        "Sign in to REDPULSE and open Request History to review your previous blood requests.",

    "how does redpulse connect patients with donors":
        "REDPULSE uses blood-group compatibility information and location-based matching to help coordinate potential donors. Eligible nearby donors may receive notifications. Actual donor availability must be confirmed.",

    "what are the different blood groups":
        "The eight common ABO and Rh blood groups are O+, O-, A+, A-, B+, B-, AB+ and AB-. Blood grouping and crossmatching must be verified by a qualified blood bank before transfusion.",

    "what happens during blood donation":
        "A typical donation involves registration, a health and eligibility screening, blood collection by trained staff, and a short recovery period with refreshments. Follow the blood bank's instructions throughout the process.",

    "who can donate blood":
        "Eligibility depends on age, weight, health, haemoglobin level, medications and local blood-bank rules. A qualified blood-bank professional must assess your eligibility before donation.",

    "why is blood crossmatching important":
        "Crossmatching checks whether donor blood is compatible with the recipient. It helps reduce the risk of serious transfusion reactions. A certified blood bank must perform the required tests before transfusion."
}


def normalize_message(message):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", message.lower())).strip()


@chatbot_bp.route("/api/chatbot/faqs", methods=["GET"])
def get_chatbot_faqs():
    """Public FAQ endpoint; no login required."""
    return jsonify({"success": True, "faqs": CHATBOT_FAQS}), 200


@chatbot_bp.route("/api/chatbot/chat", methods=["POST"])
def chatbot_message():
    """Public chatbot endpoint for general REDPULSE questions."""

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "error": "Please send a valid JSON request."
        }), 400

    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        return jsonify({
            "success": False,
            "error": "Please enter a question."
        }), 400

    message = message.strip()

    if len(message) > 2000:
        return jsonify({
            "success": False,
            "error": "Your question must be 2000 characters or fewer."
        }), 400

    # Answer common questions immediately without calling Gemini.
    normalized = normalize_message(message)

    if normalized in FAQ_ANSWERS:
        return jsonify({
            "success": True,
            "answer": FAQ_ANSWERS[normalized],
            "source": "faq"
        }), 200

    # Other general questions use Gemini.
    try:
        service = ChatbotService()
        answer = service.generate_answer(message)

        return jsonify({
            "success": True,
            "answer": answer,
            "source": "gemini"
        }), 200

    except ValueError as exc:
        return jsonify({
            "success": False,
            "error": str(exc)
        }), 400

    except Exception:
        logger.exception("REDPULSE chatbot API request failed.")

        return jsonify({
            "success": False,
            "error": "The AI assistant is temporarily unavailable. Please try again shortly."
        }), 503

@chatbot_bp.route("/api/chatbot/stream", methods=["POST"])
def chatbot_stream():
    """Public streaming endpoint for progressive chatbot responses."""

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "error": "Please send a valid JSON request."
        }), 400

    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        return jsonify({
            "success": False,
            "error": "Please enter a question."
        }), 400

    message = message.strip()

    if len(message) > 2000:
        return jsonify({
            "success": False,
            "error": "Your question must be 2000 characters or fewer."
        }), 400

    normalized = normalize_message(message)

    @stream_with_context
    def generate():
        try:
            # Return FAQ answers immediately without calling Gemini.
            if normalized in FAQ_ANSWERS:
                yield "data: " + json.dumps({
                    "token": FAQ_ANSWERS[normalized],
                    "source": "faq"
                }) + "\n\n"

            else:
                service = ChatbotService()

                for chunk in service.generate_answer_stream(message):
                    yield "data: " + json.dumps({
                        "token": chunk,
                        "source": "gemini"
                    }) + "\n\n"

            yield "data: " + json.dumps({
                "done": True
            }) + "\n\n"

        except Exception:
            logger.exception("REDPULSE chatbot streaming request failed.")

            yield "data: " + json.dumps({
                "error": "The AI assistant is temporarily unavailable. Please try again."
            }) + "\n\n"

    return Response(
        generate(),
        content_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive"
        }
    )

