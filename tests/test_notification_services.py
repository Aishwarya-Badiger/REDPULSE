import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import services.notification_services as service


class FakeQuery:
    def __init__(self, item=None):
        self.item = item

    def filter_by(self, **kwargs):
        return self

    def first(self):
        return self.item


class FakeSession:
    def __init__(self):
        self.added = []
        self.commits = 0
        self.rollbacks = 0

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class FakeDispatch:
    query = FakeQuery()

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class FakePreference:
    query = FakeQuery()


@pytest.fixture
def setup_notification(monkeypatch):
    session = FakeSession()

    FakeDispatch.query = FakeQuery()
    FakePreference.query = FakeQuery()

    monkeypatch.setattr(service, "DonorNotification", FakeDispatch)
    monkeypatch.setattr(service, "NotificationPreference", FakePreference)
    monkeypatch.setattr(
        service, "db", SimpleNamespace(session=session)
    )

    import services.cooldown_service as cooldown_service
    monkeypatch.setattr(
        cooldown_service.CooldownService,
        "is_donor_available",
        staticmethod(lambda donor: True)
    )

    socket = SimpleNamespace(emit=Mock())
    monkeypatch.setattr(service.socket_service, "socketio", socket)

    sms_create = Mock(return_value=SimpleNamespace(sid="FAKE_SMS_SID"))
    monkeypatch.setattr(
        service, "client",
        SimpleNamespace(messages=SimpleNamespace(create=sms_create))
    )

    voice_call = Mock(
        return_value={"status": "MOCKED", "mock": True}
    )
    monkeypatch.setitem(
        sys.modules,
        "services.voice_service",
        SimpleNamespace(make_voice_call=voice_call)
    )

    monkeypatch.setattr(service.Config, "TWILIO_MOCK_MODE", True)
    monkeypatch.setattr(
        service.Config, "TWILIO_PHONE_NUMBER", "+10000000000"
    )

    donor = SimpleNamespace(
        id=11,
        user_id=21,
        user=SimpleNamespace(
            name="Synthetic Donor",
            phone="+10000000001",
            status="active"
        ),
        latitude=None,
        longitude=None
    )

    request = SimpleNamespace(
        id=31,
        status="pending",
        blood_group="O+",
        location="Test Location",
        latitude=None,
        longitude=None
    )

    return SimpleNamespace(
        session=session,
        socket=socket,
        sms_create=sms_create,
        voice_call=voice_call,
        donor=donor,
        request=request
    )


def test_dashboard_success_does_not_mark_dispatch_sent(
    monkeypatch, setup_notification
):
    h = setup_notification

    result = service.notify_donor(h.donor, h.request)

    assert result["status"] == "SENT"
    assert result["push_status"] == "Sent"
    assert result["sms_status"] == "SMS_MOCKED"
    assert result["voice_status"] == "MOCKED"

    record = h.session.added[0]
    assert record.delivery_status == "failed"

    h.sms_create.assert_not_called()


def test_real_channel_acceptance_is_recorded_using_fakes(
    monkeypatch, setup_notification
):
    h = setup_notification

    monkeypatch.setattr(service.Config, "TWILIO_MOCK_MODE", False)
    h.voice_call.return_value = {
        "status": "SENT",
        "mock": False,
        "call_sid": "FAKE_CALL_SID"
    }

    result = service.notify_donor(h.donor, h.request)

    assert result["sms_status"] == "SMS_ACCEPTED"
    assert result["voice_status"] == "SENT"
    assert result["status"] == "SENT"

    record = h.session.added[0]
    assert record.delivery_status == "sent"

    h.sms_create.assert_called_once()
    h.voice_call.assert_called_once()


def test_all_channels_opted_out(setup_notification):
    h = setup_notification

    FakePreference.query = FakeQuery(SimpleNamespace(
        sms_enabled=False,
        voice_enabled=False,
        push_enabled=False
    ))

    result = service.notify_donor(h.donor, h.request)

    assert result["sms_status"] == "OPTED_OUT"
    assert result["voice_status"] == "OPTED_OUT_SKIPPED"
    assert result["push_status"] == "OPTED_OUT"
    assert result["status"] == "FAILED"

    record = h.session.added[0]
    assert record.delivery_status == "failed"

    h.sms_create.assert_not_called()
    h.voice_call.assert_not_called()
    h.socket.emit.assert_not_called()


def test_previously_sent_dispatch_is_skipped(setup_notification):
    h = setup_notification

    FakeDispatch.query = FakeQuery(SimpleNamespace(
        delivery_status="sent"
    ))

    result = service.notify_donor(h.donor, h.request)

    assert result["status"] == "DUPLICATE_SKIPPED"
    assert h.session.commits == 0
    assert h.sms_create.call_count == 0
    assert h.voice_call.call_count == 0
    h.socket.emit.assert_not_called()

from datetime import datetime, timedelta


def test_cancelled_request_is_skipped(setup_notification):
    h = setup_notification
    h.request.status = "cancelled"

    result = service.notify_donor(h.donor, h.request)

    assert result["status"] == "REQUEST_INACTIVE_SKIPPED"
    assert h.session.commits == 0
    h.sms_create.assert_not_called()
    h.voice_call.assert_not_called()
    h.socket.emit.assert_not_called()


def test_unavailable_donor_is_skipped(monkeypatch, setup_notification):
    h = setup_notification

    import services.cooldown_service as cooldown_service
    monkeypatch.setattr(
        cooldown_service.CooldownService,
        "is_donor_available",
        staticmethod(lambda donor: False)
    )

    result = service.notify_donor(h.donor, h.request)

    assert result["status"] == "UNAVAILABLE_SKIPPED"
    assert h.session.commits == 0
    h.sms_create.assert_not_called()
    h.voice_call.assert_not_called()


def test_missing_phone_skips_sms_and_voice(setup_notification):
    h = setup_notification
    h.donor.user.phone = None

    result = service.notify_donor(h.donor, h.request)

    assert result["sms_status"] == "NO_PHONE"
    assert result["voice_status"] == "NO_PHONE_SKIPPED"
    assert result["status"] == "SENT"  # Dashboard notification only.

    h.sms_create.assert_not_called()
    h.voice_call.assert_not_called()


def test_sms_failure_is_handled_without_crashing(
    monkeypatch, setup_notification
):
    h = setup_notification

    monkeypatch.setattr(service.Config, "TWILIO_MOCK_MODE", False)
    h.sms_create.side_effect = RuntimeError("Synthetic SMS failure")

    result = service.notify_donor(h.donor, h.request)

    assert result["sms_status"] == "FAILED"
    assert "Synthetic SMS failure" in result["sms_error"]
    assert result["voice_status"] == "MOCKED"

    record = h.session.added[0]
    assert record.delivery_status == "failed"


def test_recent_failed_attempt_is_not_retried(setup_notification):
    h = setup_notification

    existing_record = FakeDispatch(
        delivery_status="failed",
        sent_at=datetime.utcnow() - timedelta(seconds=60),
        error_message="Previous synthetic failure"
    )
    FakeDispatch.query = FakeQuery(existing_record)

    result = service.notify_donor(h.donor, h.request)

    assert result["status"] == "DUPLICATE_SKIPPED"
    assert h.session.commits == 0
    h.sms_create.assert_not_called()
    h.voice_call.assert_not_called()
    h.socket.emit.assert_not_called()


def test_dispatch_reservation_failure_stops_notifications(
    setup_notification
):
    h = setup_notification
    h.session.commit = Mock(side_effect=RuntimeError(
        "Synthetic database failure"
    ))

    result = service.notify_donor(h.donor, h.request)

    assert result["status"] == "DISPATCH_RESERVATION_FAILED"
    assert h.session.rollbacks == 1
    h.sms_create.assert_not_called()
    h.voice_call.assert_not_called()
    h.socket.emit.assert_not_called()


def test_dashboard_emission_failure_is_handled(
    setup_notification
):
    h = setup_notification
    h.socket.emit.side_effect = RuntimeError(
        "Synthetic dashboard failure"
    )

    result = service.notify_donor(h.donor, h.request)

    assert result["push_status"] == "Failed"
    assert "push_error" in result
    assert result["sms_status"] == "SMS_MOCKED"
    assert result["voice_status"] == "MOCKED"
    assert result["status"] == "FAILED"


def test_voice_exception_is_handled_without_crashing(
    setup_notification
):
    h = setup_notification
    h.voice_call.side_effect = RuntimeError(
        "Synthetic voice failure"
    )

    result = service.notify_donor(h.donor, h.request)

    assert result["voice_status"] == "FAILED"
    assert "Synthetic voice failure" in result["voice_error"]
    assert result["sms_status"] == "SMS_MOCKED"
    assert result["status"] == "SENT"
