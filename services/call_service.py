import logging
from services.voice_service import make_voice_call

logger = logging.getLogger(__name__)


def call_donor(donor, blood_request):
    """
    Backward-compatible wrapper for making emergency voice calls to eligible donors.
    Delegates to the centralized, safe, deduplicated VoiceService.
    """
    return make_voice_call(donor=donor, blood_request=blood_request)