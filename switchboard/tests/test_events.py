"""Events to Switchboard (PROTOCOL.md section 4): the envelope, retries, the log, and each event from where it really happens."""
import json
import logging
import smtplib
from datetime import timedelta
from unittest import mock

import httpx
import pytest
from django.utils import timezone

from channels.models import TelegramLink
from channels.telegram import TelegramError
from commands.handler import process_update
from delivery import pipeline
from delivery.tests import helpers as h
from people import tokens
from people.services import set_subscription
from switchboard import contract, events, hooks, manifest
from switchboard.models import Connection, Delivery, Idempotency

from .conftest import HOOK, make_connection

pytestmark = pytest.mark.django_db

SEEN = set()


def one(switchboard, event_type):
    """The single event of this type that went out, held to the manifest."""
    found = switchboard.events(event_type)
    assert len(found) == 1, [e["type"] for e in switchboard.events()]
    event = found[0]
    assert contract.event_problems(event_type, event["data"]) == []
    SEEN.add(event_type)
    return event


def _subscribed(person=None):
    return {"person": events.person_data(person), "list": {"slug": "newsletter", "name": "Newsletter", "kind": "campaign"},
            "channel": "email"}


# --------------------------------------------------------------------------- the envelope and its delivery

def test_an_event_is_signed_and_sent_to_every_connection(connection, switchboard):
    other = make_connection("Second", "https://sb2.example/hooks/building/zzz")
    gone = make_connection("Gone", "https://sb3.example/hooks/building/yyy")
    gone.revoke()
    person = h.make_person()
    event_id = events.emit("person.subscribed", _subscribed(person), subject=events.person_subject(person))
    assert sorted(url for url, _p, _h in switchboard.calls) == sorted([HOOK, other.webhook_url])
    url, payload, headers = next(c for c in switchboard.calls if c[0] == HOOK)
    assert payload["id"] == event_id and payload["type"] == "person.subscribed"
    assert payload["source"] == {"building": "post-office", "instance": "https://post.maplegrove.example"}
    assert payload["subject"] == {"type": "person", "id": person.public_id, "email": "olena.k@example.com", "name": "Olena"}
    assert payload["data"]["person"]["email"] == "olena.k@example.com" and "workflow" not in payload
    assert payload["occurred_at"].endswith(("-08:00", "-07:00"))  # the organization's time, with its offset
    assert headers["X-Switchboard-Event"] == "person.subscribed" and headers["X-Switchboard-Delivery"] == event_id
    assert headers["User-Agent"].startswith("PostOffice/")
    delivery = Delivery.objects.get(connection=connection)
    assert (delivery.status, delivery.attempts, delivery.http_status) == ("delivered", 1, 202)
    connection.refresh_from_db()
    assert connection.last_delivery_at is not None


def test_the_signature_is_over_the_exact_body(connection, switchboard):
    events.emit("person.subscribed", _subscribed())
    _url, _payload, headers = switchboard.calls[0]
    assert headers["X-Switchboard-Signature"] == events.sign(connection.webhook_secret, switchboard.raw)
    assert headers["X-Switchboard-Signature"].startswith("sha256=")


def test_an_event_for_one_workflow_and_one_connection(connection, switchboard):
    other = make_connection("Second", "https://sb2.example/hooks/building/zzz")
    events.emit("person.subscribed", _subscribed(), workflow="wf_12", connection=other)
    assert [url for url, _p, _h in switchboard.calls] == [other.webhook_url]
    assert switchboard.calls[0][1]["workflow"] == "wf_12"


def test_nobody_connected_means_nothing_happens(org, switchboard):
    assert events.emit("person.subscribed", _subscribed()) is None
    assert not switchboard.calls and not Delivery.objects.exists()


def test_emitting_never_raises(connection, switchboard, caplog):
    caplog.set_level(logging.CRITICAL)
    switchboard.default = RuntimeError("boom")
    events.emit("person.subscribed", _subscribed())  # the HTTP client blows up
    with mock.patch("switchboard.events.envelope", side_effect=RuntimeError("boom")):
        assert events.emit("person.subscribed", _subscribed()) is None
    hooks.subscribed(None, None, "email")  # nonsense in, nothing out


def test_a_failed_delivery_is_tried_again_on_the_protocols_schedule(connection, switchboard):
    switchboard.default = (500, {})
    events.emit("person.subscribed", _subscribed())
    delivery = Delivery.objects.get()
    assert (delivery.status, delivery.attempts, delivery.http_status) == ("pending", 1, 500)
    waited = []
    for expected in (5, 30, 120, 600):
        delivery.refresh_from_db()
        wait = (delivery.next_attempt_at - timezone.now()).total_seconds()
        assert expected - 2 < wait <= expected
        waited.append(expected)
        assert events.deliver_due() == 0  # not yet
        assert events.deliver_due(now=delivery.next_attempt_at) == 1
    delivery.refresh_from_db()
    assert (delivery.status, delivery.attempts, delivery.next_attempt_at) == ("failed", 5, None)  # five tries in all
    assert len(switchboard.calls) == 5 and len({p["id"] for _u, p, _h in switchboard.calls}) == 1  # the same id each time
    assert events.recent_failures(connection) == 1
    connection.refresh_from_db()
    assert connection.status == "connected" and "status 500" in connection.last_error


def test_a_retry_that_gets_through_is_delivered(connection, switchboard):
    switchboard.default = httpx.ConnectError("down")
    events.emit("person.subscribed", _subscribed())
    delivery = Delivery.objects.get()
    assert delivery.status == "pending" and "could not be reached" in delivery.error
    switchboard.default = (202, {"ok": True})
    events.deliver_due(now=timezone.now() + timedelta(seconds=10))
    delivery.refresh_from_db()
    assert (delivery.status, delivery.attempts) == ("delivered", 2)


def test_410_marks_the_connection_broken_and_stops_sending(connection, switchboard):
    switchboard.default = (410, {})
    events.emit("person.subscribed", _subscribed())
    connection.refresh_from_db()
    assert connection.status == "broken"
    assert Delivery.objects.get().status == "failed"
    events.emit("person.subscribed", _subscribed())
    assert len(switchboard.calls) == 1


def test_a_delivery_nobody_tried_is_picked_up_by_the_beat_task(connection, switchboard, settings):
    with mock.patch("switchboard.events.dispatch"):  # the worker never got it
        events.emit("person.subscribed", _subscribed())
    assert not switchboard.calls
    assert events.deliver_due() == 0  # left alone while the first try may be under way
    assert events.deliver_due(now=timezone.now() + timedelta(seconds=20)) == 1
    assert Delivery.objects.get().status == "delivered"


def test_the_log_and_idempotency_records_are_pruned(connection, switchboard):
    events.emit("person.subscribed", _subscribed())
    events.emit("person.subscribed", _subscribed())
    Idempotency.objects.create(connection=connection, key="old", action="person.ensure", status=200)
    Idempotency.objects.create(connection=connection, key="new", action="person.ensure", status=200)
    old = Delivery.objects.order_by("pk").first()
    Delivery.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=15))
    Idempotency.objects.filter(key="old").update(created_at=timezone.now() - timedelta(days=9))
    Idempotency.objects.filter(key="new").update(created_at=timezone.now() - timedelta(days=7, hours=12))
    events.prune()
    assert Delivery.objects.count() == 1
    assert list(Idempotency.objects.values_list("key", flat=True)) == ["new"]  # kept at least 7 days


# --------------------------------------------------------------------------- each event, from where it happens

@pytest.fixture
def newsletter(org):
    return h.make_list()


def test_subscribing_and_unsubscribing(connection, switchboard, newsletter):
    person = h.make_person()
    h.subscribe(person, newsletter)
    event = one(switchboard, "person.subscribed")
    assert event["data"] == {"person": {"id": person.public_id, "name": "Olena", "first_name": "Olena",
                                        "email": "olena.k@example.com", "language": "en", "attributed_to": ""},
                             "list": {"slug": "newsletter", "name": "Newsletter", "kind": "campaign"}, "channel": "email"}
    assert event["subject"]["email"] == "olena.k@example.com"
    h.subscribe(person, newsletter)  # already on: no second event
    assert len(switchboard.events("person.subscribed")) == 1
    set_subscription(person, newsletter, "email", False)
    assert one(switchboard, "person.unsubscribed")["data"]["list"]["slug"] == "newsletter"
    set_subscription(person, newsletter, "email", False)
    assert len(switchboard.events("person.unsubscribed")) == 1


def test_an_unconfirmed_signup_counts_once_it_is_confirmed(connection, switchboard, newsletter):
    from people.models import ConsentRecord
    from people.services import confirm_consent

    person = h.make_person()
    h.subscribe(person, newsletter, unconfirmed=True)
    assert not switchboard.events("person.subscribed")
    confirm_consent(ConsentRecord.objects.get())
    assert one(switchboard, "person.subscribed")["data"]["channel"] == "email"


def test_a_new_signup_is_told_once_with_who_it_is_attributed_to(connection, switchboard, newsletter, org):
    from people.models import Person
    from people.signup import process_signup

    org.confirm_by_email = False
    org.save()
    h.make_list(slug="events", name="Events")
    process_signup(email="priya@example.com", first_name="Priya", list_slugs=["newsletter", "events"], telegram=True,
                   wording="I agree", attributed_to="  taras@example.com ")
    event = one(switchboard, "person.signed_up")  # once, though four subscriptions went on
    person = Person.objects.get(email="priya@example.com")
    assert person.attributed_to == "taras@example.com"
    assert event["data"] == {"person": {"id": person.public_id, "name": "Priya", "first_name": "Priya",
                                        "email": "priya@example.com", "language": "en",
                                        "attributed_to": "taras@example.com"},
                             "lists": "Newsletter, Events", "list_slugs": "newsletter, events", "how": "signup_form"}
    assert switchboard.events("person.subscribed")[0]["data"]["person"]["attributed_to"] == "taras@example.com"

    # Someone already known is never changed, re-attributed or announced again.
    process_signup(email="priya@example.com", list_slugs=["newsletter"], wording="I agree", attributed_to="someone-else")
    person.refresh_from_db()
    assert person.attributed_to == "taras@example.com" and len(switchboard.events("person.signed_up")) == 1


def test_a_signup_that_must_be_confirmed_is_told_when_it_is_confirmed(connection, switchboard, newsletter, org):
    from people.models import ConsentRecord
    from people.services import confirm_consent
    from people.signup import process_signup

    org.confirm_by_email = True
    org.save()
    with mock.patch("people.signup.send_confirmation_email", return_value=True):
        process_signup(email="priya@example.com", list_slugs=["newsletter"], wording="I agree", attributed_to="spring-fair")
    assert not switchboard.events("person.signed_up")
    consent = ConsentRecord.objects.get()
    confirm_consent(consent)
    confirm_consent(consent)  # the button pressed twice
    event = one(switchboard, "person.signed_up")
    assert event["data"]["person"]["attributed_to"] == "spring-fair" and event["data"]["lists"] == "Newsletter"


def test_someone_already_known_who_adds_a_list_on_the_form_is_not_announced_as_new(connection, switchboard, newsletter, org):
    from people.models import ConsentRecord
    from people.services import confirm_consent
    from people.signup import process_signup

    org.confirm_by_email = False
    org.save()
    h.make_list(slug="events", name="Events")
    process_signup(email="priya@example.com", list_slugs=["newsletter"], wording="I agree")
    with mock.patch("people.signup.send_confirmation_email", return_value=True):
        process_signup(email="priya@example.com", list_slugs=["newsletter", "events"], wording="I agree")
    confirm_consent(ConsentRecord.objects.latest("pk"))
    assert len(switchboard.events("person.signed_up")) == 1
    assert [e["data"]["list"]["slug"] for e in switchboard.events("person.subscribed")] == ["newsletter", "events"]


def test_connecting_and_disconnecting_telegram(connection, switchboard, telegram, org):
    bot = h.make_bot()
    person = h.make_person()
    update = {"update_id": 1, "message": {"message_id": 5, "chat": {"id": 777, "type": "private"},
                                          "from": {"id": 777, "first_name": "Olena"}, "text": f"/start {tokens.connect_token(person)}"}}
    process_update(bot, update)
    assert TelegramLink.objects.filter(person=person, chat_id=777).exists()
    event = one(switchboard, "telegram.connected")
    assert event["data"]["person"]["telegram_id"] == "777" and event["data"]["bot"] == "MapleGroveBot"
    assert event["data"]["person"]["email"] == "olena.k@example.com"
    process_update(bot, {"update_id": 2, "callback_query": {"id": "cb", "data": "settings:stop_yes", "from": {"id": 777},
                                                            "message": {"message_id": 9, "chat": {"id": 777}}}})
    gone = one(switchboard, "telegram.disconnected")
    assert gone["data"]["reason"] == "disconnected" and gone["subject"]["id"] == person.public_id


def test_a_blocked_bot_counts_as_disconnected_and_the_message_as_failed(connection, switchboard, newsletter):
    bot = h.make_bot()
    person = h.make_person()
    h.subscribe(person, newsletter, "telegram")
    h.connect_telegram(person, bot)
    campaign = h.make_campaign([newsletter], channels=("telegram",), bot=bot)
    with mock.patch("channels.telegram.TelegramClient") as client:
        client.return_value.send.side_effect = TelegramError(403, "Forbidden: bot was blocked by the user")
        pipeline.send_campaign(campaign)
    assert one(switchboard, "telegram.disconnected")["data"]["reason"] == "blocked"
    failed = one(switchboard, "message.failed")
    assert failed["data"]["channel"] == "telegram" and "blocked the bot" in failed["data"]["reason"]
    done = one(switchboard, "campaign.sent")
    assert done["data"]["campaign"]["name"] == "Winter coat drive" and done["data"]["failed"] == 1
    assert done["subject"] == {"type": "campaign", "id": campaign.public_id, "name": "Winter coat drive"}


def test_a_refused_address_is_a_bounce(connection, switchboard, newsletter, smtp):
    person = h.make_person()
    h.subscribe(person, newsletter)
    smtp.fail_with = smtplib.SMTPRecipientsRefused({"olena.k@example.com": (550, b"5.1.1 No such user")})
    pipeline.send_campaign(h.make_campaign([newsletter], sender=h.make_sender()))
    bounce = one(switchboard, "email.bounced")
    assert "550" in bounce["data"]["reason"] and bounce["data"]["person"]["email"] == "olena.k@example.com"
    assert bounce["data"]["subject"] == "Coat drive (en)"
    assert one(switchboard, "message.failed")["data"]["channel"] == "email"


def test_a_campaign_that_went_out_says_how_many(connection, switchboard, newsletter, smtp):
    h.subscribe(h.make_person(), newsletter)
    campaign = h.make_campaign([newsletter], sender=h.make_sender())
    pipeline.send_campaign(campaign)
    done = one(switchboard, "campaign.sent")
    assert (done["data"]["people"], done["data"]["sent"], done["data"]["failed"]) == (1, 1, 0)
    assert done["data"]["channels"] == "email" and done["data"]["lists"] == "Newsletter"
    assert done["data"]["campaign"]["url"] == f"https://post.maplegrove.example/campaigns/{campaign.public_id}/"


def test_every_trigger_was_seen_and_checked():
    command = {"telegram.command"}  # sent for one workflow: commands/tests/test_switchboard_target.py
    assert SEEN == {t["type"] for t in manifest.TRIGGERS} - command
