from app import app, socketio
from services.escalation_service import run_escalation_worker

# Start the escalation worker alongside the single web worker.
socketio.start_background_task(run_escalation_worker, app, socketio)
