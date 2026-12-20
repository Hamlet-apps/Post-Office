import datetime
from unittest import mock

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from channels.models import PushMember
from commands.models import CommandLog
from content.models import Template
from core.models import ApiKey, Language
from delivery.models import Message, SendRequest
from delivery import pipeline
from delivery.tests import helpers as h
from people.models import ConsentRecord, List, Person, PersonExternalId, Subscription
from people.services import record_consent, set_subscription, stop_news
from people.tokens import person_from_preferences_token

pytestmark = pytest.mark.django_db

ORDER = {
    "template": "pavilion.order_confirmation",
    "to": {"external_id": "cust_511", "email": "olena.k@example.com", "first_name": "Olena", "language": "uk"},
    "data": {"order": {"number": "#0142", "ready_time": "6:40 PM"}},
    "idempotency_key": "order-0142-confirmation",
}


def _client(key=None):
    client = APIClient()
    if key:
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {key}")
    return client


@pytest.fixture
def pavilion(org):
    building, key = h.make_building()
    h.make_template(building, notification=False)
    h.make_sender("app")
    return building, _client(key)


def test_health_needs_no_key(org):
    response = _client().get("/api/v1/health")
    assert response.status_code == 200 and response.json() == {"ok": True}


def test_calls_without_a_valid_key_are_refused_in_the_error_shape(org):
    response = _client().post("/api/v1/messages", ORDER, format="json")
    assert response.status_code == 401 and response.json()["error"]["code"] == "not_authenticated"
    response = _client("po_bld_wrong").post("/api/v1/messages", ORDER, format="json")
    assert response.status_code == 401 and set(response.json()["error"]) == {"code", "message"}


def test_the_same_idempotency_key_sent_twice_produces_one_email(pavilion, smtp):
    building, client = pavilion
    first = client.post("/api/v1/messages", ORDER, format="json")
    assert first.status_code == 202
    answer = first.json()
    assert answer["id"].startswith("msg_") and answer["channels"] == ["email"]
    second = client.post("/api/v1/messages", ORDER, format="json")
    assert second.status_code == 202 and second.json() == answer
    assert len(smtp.sent) == 1 and SendRequest.objects.count() == 1 and Message.objects.count() == 1
    assert smtp.sent[0][1]["Subject"] == "Order #0142 (Olena)"

    # The person was created, with the language the building gave, and joined the app list.
    person = Person.objects.get()
    assert person.email == "olena.k@example.com" and person.language.code == "uk" and person.source == "Pavilion"
    assert PersonExternalId.objects.get(building=building).external_id == "cust_511"
    assert Subscription.objects.filter(person=person, list__kind="app", channel="email", state="on").exists()

    state = client.get(f"/api/v1/messages/{answer['id']}")
    assert state.status_code == 200
    assert state.json()["channels"] == [{"channel": "email", "state": "sent", "language": "en", "used_fallback": True,
                                         "error": "", "sent_at": mock.ANY}]


def test_to_is_matched_by_external_id_first_and_language_is_kept(pavilion, smtp):
    building, client = pavilion
    client.post("/api/v1/messages", ORDER, format="json")
    again = dict(ORDER, idempotency_key="order-0143", to={"external_id": "cust_511", "email": "other@example.com", "language": "fr"})
    assert client.post("/api/v1/messages", again, format="json").status_code == 202
    person = Person.objects.get()
    assert person.email == "olena.k@example.com" and person.language.code == "uk"
    by_email = dict(ORDER, idempotency_key="order-0144", to={"email": "Olena.K@example.com"})
    client.post("/api/v1/messages", by_email, format="json")
    assert Person.objects.count() == 1 and len(smtp.sent) == 3


def test_messages_needs_a_template_a_recipient_and_a_key(pavilion, smtp):
    _building, client = pavilion
    unknown = client.post("/api/v1/messages", dict(ORDER, template="pavilion.nope"), format="json")
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "unknown_template"
    no_key = client.post("/api/v1/messages", {k: v for k, v in ORDER.items() if k != "idempotency_key"}, format="json")
    assert no_key.status_code == 400 and no_key.json()["error"]["code"] == "idempotency_key_required"
    nobody = client.post("/api/v1/messages", dict(ORDER, to={"first_name": "Olena"}), format="json")
    assert nobody.status_code == 400 and nobody.json()["error"]["code"] == "invalid"
    other, other_key = h.make_building("Town Hall", "town_hall")
    theirs = _client(other_key).post("/api/v1/messages", ORDER, format="json")
    assert theirs.status_code == 403
    assert smtp.sent == [] and Person.objects.count() == 0


def test_an_api_key_with_scope_subscribe_cannot_send(pavilion, smtp):
    _key_row, subscribe_key = ApiKey.issue("Website form", "subscribe")
    response = _client(subscribe_key).post("/api/v1/messages", ORDER, format="json")
    assert response.status_code == 403 and response.json()["error"]["code"] == "forbidden"
    assert smtp.sent == [] and SendRequest.objects.count() == 0
    _key_row, send_key = ApiKey.issue("Cron job", "send")
    assert _client(send_key).post("/api/v1/messages", ORDER, format="json").status_code == 202
    assert len(smtp.sent) == 1
    # ...and a send key cannot subscribe people.
    refused = _client(send_key).post("/api/v1/subscribe", {"email": "a@example.com", "consent": True, "wording": "Yes"}, format="json")
    assert refused.status_code == 403


def test_put_templates_registers_the_buildings_definitions(pavilion):
    building, client = pavilion
    definitions = [{"key": "pavilion.order_ready", "name": "Order ready", "fires": "When an order is ready",
                    "variables": {"order.number": {"label": "order number", "sample": "#0142"}},
                    "content": {"en": {"email": {"subject": "Ready", "blocks": [{"type": "text", "text": "Come by."}]}}}}]
    response = client.put("/api/v1/templates", {"templates": definitions}, format="json")
    assert response.status_code == 200 and response.json()["created"] == 1
    assert Template.objects.get(key="pavilion.order_ready").building == building
    with mock.patch("content.services.register_templates", return_value={"created": 0, "updated": 1, "kept": 0}) as register:
        assert client.put("/api/v1/templates", definitions, format="json").json()["updated"] == 1
    assert register.call_args[0] == (building, definitions)
    _row, key = ApiKey.issue("Other", "all")
    assert _client(key).put("/api/v1/templates", definitions, format="json").status_code == 403


def test_lists_and_members_are_kept_in_step(pavilion):
    building, client = pavilion
    created = client.put("/api/v1/lists/volunteers", {"name": "Volunteers", "kind": "app"}, format="json")
    assert created.status_code == 201
    lst = List.objects.get(slug="volunteers")
    assert lst.kind == "app" and lst.building == building and lst.name == {"en": "Volunteers"} and not lst.on_signup_form
    assert client.put("/api/v1/lists/volunteers", {"name": {"en": "Volunteers", "uk": "Волонтери"}}, format="json").status_code == 200

    member = {"email": "taras.melnyk@example.com", "first_name": "Taras", "language": "uk", "attributes": {"volunteer_since": "2024"}}
    response = client.put("/api/v1/lists/volunteers/members/vol_88", member, format="json")
    assert response.status_code == 200 and response.json()["channels"]["email"] == "on"
    person = Person.objects.get(email="taras.melnyk@example.com")
    assert person.attributes == {"volunteer_since": "2024"} and person.language.code == "uk"
    assert lst.people().count() == 1
    client.put("/api/v1/lists/volunteers/members/vol_88", dict(member, first_name="Taras M."), format="json")
    assert Person.objects.count() == 1 and Person.objects.get().first_name == "Taras M."

    assert client.delete("/api/v1/lists/volunteers/members/vol_88").status_code == 204
    assert lst.people().count() == 0 and Person.objects.count() == 1

    _other, other_key = h.make_building("Town Hall", "town_hall")
    assert _client(other_key).put("/api/v1/lists/volunteers/members/x1", member, format="json").status_code == 403
    assert client.put("/api/v1/lists/unknown/members/x1", member, format="json").status_code == 404


def test_a_building_owned_campaign_list_needs_consent(pavilion):
    _building, client = pavilion
    client.put("/api/v1/lists/pavilion-news", {"name": "Pavilion news", "kind": "campaign"}, format="json")
    member = {"email": "olena.k@example.com", "first_name": "Olena"}
    refused = client.put("/api/v1/lists/pavilion-news/members/cust_511", member, format="json")
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "consent_required"
    assert Person.objects.count() == 0 and Subscription.objects.count() == 0
    consent = {"wording": "Send me Pavilion offers by email.", "given_at": "2026-11-02T18:40:00Z", "ip": "203.0.113.9"}
    accepted = client.put("/api/v1/lists/pavilion-news/members/cust_511", dict(member, channels=["email"], consent=consent), format="json")
    assert accepted.status_code == 200 and accepted.json()["channels"] == {"email": "on"}
    record = ConsentRecord.objects.get()
    assert record.method == "api" and record.wording == consent["wording"] and record.ip == "203.0.113.9"
    assert record.given_at.isoformat().startswith("2026-11-02T18:40")
    # Sending the same member again does not pile up consent records.
    client.put("/api/v1/lists/pavilion-news/members/cust_511", dict(member, channels=["email"], consent=consent), format="json")
    assert ConsentRecord.objects.count() == 1
    client.delete("/api/v1/lists/pavilion-news/members/cust_511")
    assert Subscription.objects.get().state == "off"


def test_push_members_follow_what_the_building_reports(pavilion):
    building, client = pavilion
    news = h.make_list("pavilion-offers", building=building, name="Offers and news")
    app = h.make_push_app(building, news)
    response = client.put("/api/v1/push-apps/offers-and-news/members/cust_511", {"email": "olena.k@example.com"}, format="json")
    assert response.status_code == 200 and response.json()["push"] == "on"
    member = PushMember.objects.get()
    assert member.push_app == app and member.external_id == "cust_511"
    assert Subscription.objects.get(person=member.person, list=news, channel="push").state == "on"
    client.put("/api/v1/push-apps/offers-and-news/members/cust_511", {}, format="json")
    assert PushMember.objects.count() == 1 and ConsentRecord.objects.count() == 1
    # No device any more: membership goes, their wish stays (a device turned on again rings again).
    assert client.delete("/api/v1/push-apps/offers-and-news/members/cust_511").status_code == 204
    assert PushMember.objects.count() == 0
    assert Subscription.objects.get(list=news, channel="push").state == "on"
    assert client.put("/api/v1/push-apps/nope/members/cust_511", {}, format="json").status_code == 404


def test_an_app_cannot_switch_push_back_on_after_they_turned_it_off(pavilion):
    """Their no on the preferences page wins over a device switched on later in the app; the answer tells the app."""
    building, client = pavilion
    news = h.make_list("culinary-events", name="Culinary events")
    h.make_push_app(building, news, audience="news")
    url = "/api/v1/push-apps/news/members/user_5"
    assert client.put(url, {"email": "olena.k@example.com"}, format="json").json()["push"] == "on"
    person = Person.objects.get(email="olena.k@example.com")
    set_subscription(person, news, "push", False)  # unticked on their preferences page
    client.delete(url)
    answer = client.put(url, {"email": "olena.k@example.com"}, format="json").json()
    assert answer["push"] == "off"
    assert Subscription.objects.get(person=person, list=news, channel="push").state == "off"
    assert pipeline.audience([news], ["push"])["push"] == 0


def test_a_building_sets_up_its_push_channel_on_its_own_app_list(pavilion):
    from channels.models import PushApp

    building, client = pavilion
    building.base_url = "https://pavilion.example"
    building.save()
    lists_before = List.objects.count()
    # With two app lists the building has to say which one the channel rides on.
    for slug in ("pavilion-customers", "pavilion-staff"):
        assert client.put(f"/api/v1/lists/{slug}", {"name": slug, "kind": "app"}, format="json").status_code == 201
    assert client.put("/api/v1/push-apps/news", {"label": "News and offers", "endpoint": "/post-office/v1/push"},
                      format="json").status_code == 400
    response = client.put("/api/v1/push-apps/news", {"label": "News and offers", "endpoint": "/post-office/v1/push",
                                                     "list": "pavilion-customers"}, format="json")
    assert response.status_code == 200
    body = response.json()
    app = PushApp.objects.get(building=building)
    assert body["endpoint"] == "https://pavilion.example/post-office/v1/push" == app.endpoint
    assert body["secret"] == app.secret and len(app.secret) >= 32
    # No list of its own: push is a channel of the customers list.
    assert body["list"] == "pavilion-customers" == app.list.slug and List.objects.count() == lists_before + 2

    # Again: the same channel, its secret kept, the new label applied.
    again = client.put("/api/v1/push-apps/news", {"label": "News", "endpoint": "https://other.example/push",
                                                  "list": "pavilion-customers"}, format="json")
    assert again.json()["secret"] == body["secret"] and PushApp.objects.count() == 1
    app.refresh_from_db()
    assert app.label == "News" and app.endpoint == "https://other.example/push"

    # Members then follow what the building reports, as the push channel of that list (with their consent).
    assert client.put("/api/v1/push-apps/news/members/user_5", {"email": "alex@example.com"}, format="json").status_code == 200
    sub = Subscription.objects.get(list=app.list, channel="push")
    assert sub.state == "on" and sub.consent_id

    for bad in ({"label": "x", "endpoint": "ftp://nope", "list": "pavilion-customers"},
                {"label": "", "endpoint": "/x", "list": "pavilion-customers"},
                {"label": "x", "endpoint": "/x", "list": "someone-elses"}):
        assert client.put("/api/v1/push-apps/news", bad, format="json").status_code == 400
    assert client.put("/api/v1/push-apps/Not%20a%20slug", {"label": "x", "endpoint": "/x"}, format="json").status_code == 400


def test_a_channel_moves_to_the_list_a_store_picks_for_its_news(pavilion):
    """A store picks a campaign list staff made (Culinary events) for its news: its push channel rides on it, the
    people move with their consent, and the list it left is kept but no longer pushes."""
    from channels.models import PushApp, PushMember

    building, client = pavilion
    building.base_url = "https://pavilion.example"
    building.save()
    customers = List.objects.create(slug="pavilion-customers", kind="app", building=building, name={"en": "Orders"})
    culinary = List.objects.create(slug="culinary-events", kind="campaign", name={"en": "Culinary events"})
    app = PushApp.objects.create(building=building, audience="news", label="News", endpoint="https://pavilion.example/p",
                                 list=customers)
    person = Person.objects.create(email="olena@example.com")
    PushMember.objects.create(push_app=app, person=person, external_id="user_2")
    consent = record_consent(person, [customers], "api", "Allowed notifications", confirmed=True)
    set_subscription(person, customers, "push", True, consent=consent)

    body = {"label": "News", "endpoint": "/p", "list": "culinary-events"}
    assert client.put("/api/v1/push-apps/news", body, format="json").status_code == 200
    app.refresh_from_db()
    assert app.list == culinary and List.objects.filter(pk=customers.pk).exists()
    sub = Subscription.objects.get(person=person, list=culinary, channel="push")
    assert sub.state == "on" and sub.consent_id == consent.pk
    assert Subscription.objects.get(person=person, list=customers, channel="push").state == "off"
    # Another building's list is never one to ride on.
    other, _key = h.make_building(name="Town Hall", kind="town_hall")
    List.objects.create(slug="their-list", kind="campaign", building=other, name={"en": "Theirs"})
    assert client.put("/api/v1/push-apps/news", dict(body, list="their-list"), format="json").status_code == 400


def test_an_app_turns_off_one_channel_on_a_list(pavilion):
    """A store's news switch unticked: their email on the list goes off, the Telegram they joined with stays."""
    _building, client = pavilion
    List.objects.create(slug="culinary-events", kind="campaign", name={"en": "Culinary events"})
    url = "/api/v1/lists/culinary-events/members/user_7"
    given = {"wording": "Send me marketing emails.", "given_at": "2026-12-01T10:00:00Z"}
    answer = client.put(url, {"email": "dana@example.com", "consent": given}, format="json").json()
    assert answer["channels"] == {"email": "on", "telegram": "on"} and "news" not in answer
    assert client.delete(url + "?channel=email").status_code == 204
    assert client.get(url).json()["channels"] == {"email": "off", "telegram": "on"}
    assert client.delete(url + "?channel=fax").status_code == 400


def test_subscribe_needs_true_consent_and_the_wording(org):
    _row, key = ApiKey.issue("Website form", "subscribe")
    client = _client(key)
    body = {"email": "new@example.com", "first_name": "Priya", "language": "en", "lists": ["newsletter"], "telegram": True}
    for bad in (dict(body), dict(body, consent="yes", wording="I agree"), dict(body, consent=True)):
        response = client.post("/api/v1/subscribe", bad, format="json")
        assert response.status_code == 422 and response.json()["error"]["code"] in ("consent_required", "wording_required")
    with mock.patch("people.signup.process_signup") as signup:
        response = client.post("/api/v1/subscribe", dict(body, consent=True, wording="Yes, send me the newsletter."),
                               format="json", HTTP_USER_AGENT="MapleSite/1")
    assert response.status_code == 200 and response.json() == {"ok": True, "already_subscribed": False}
    kwargs = signup.call_args.kwargs
    assert kwargs["email"] == "new@example.com" and kwargs["list_slugs"] == ["newsletter"] and kwargs["telegram"] is True
    assert kwargs["wording"] == "Yes, send me the newsletter." and kwargs["method"] == "api"
    assert kwargs["user_agent"] == "MapleSite/1" and kwargs["language_code"] == "en" and kwargs["attributed_to"] == ""
    with mock.patch("people.signup.process_signup") as signup:
        client.post("/api/v1/subscribe", dict(body, consent=True, wording="Yes", attributed_to="taras@example.com"), format="json")
    assert signup.call_args.kwargs["attributed_to"] == "taras@example.com"


def test_preferences_link_for_a_person_the_building_knows(pavilion, smtp):
    _building, client = pavilion
    client.post("/api/v1/messages", ORDER, format="json")
    person = Person.objects.get()
    for person_id in ("cust_511", person.public_id):
        response = client.get(f"/api/v1/people/{person_id}/preferences-link")
        assert response.status_code == 200
        url = response.json()["url"]
        assert url.startswith("https://post.maplegrove.example/p/")
        assert person_from_preferences_token(url.rsplit("/", 1)[1]) == person
    stranger = h.make_person("stranger@example.com", "Stranger")
    assert client.get(f"/api/v1/people/{stranger.public_id}/preferences-link").status_code == 404
    assert client.get("/api/v1/people/cust_999/preferences-link").status_code == 404


def test_messages_to_a_command_chat_by_token_or_key(org):
    from commands.conversation import ConversationError

    bot = h.make_bot()
    log = CommandLog.objects.create(bot=bot, chat_id=5, text="/hours", command="hours", target="http")
    url = f"/api/v1/commands/{log.public_id}/messages"
    client = _client()
    sent = mock.Mock(public_id="tgm_1")
    with mock.patch("commands.conversation.post_message", return_value=(sent, True)) as post:
        assert client.post(f"{url}?token=wrong", {"text": "Open 9 to 5"}, format="json").status_code == 403
        assert client.post(url, {"text": "Open 9 to 5"}, format="json").status_code == 401
        assert not post.called
        ok = client.post(f"{url}?token={log.token}", {"text": "Open 9 to 5"}, format="json")
        assert ok.status_code == 201 and ok.json() == {"id": "tgm_1"}
        assert post.call_args.args == (log, {"text": "Open 9 to 5"})
    with mock.patch("commands.conversation.post_message", return_value=(sent, False)):
        _row, key = ApiKey.issue("Switchboard", "all")
        assert _client(key).post(url, {"text": "Edited", "edit": "tgm_1"}, format="json").status_code == 200
    with mock.patch("commands.conversation.post_message",
                    side_effect=ConversationError("conversation_closed", "Quiet for 24 hours.", 409)):
        closed = client.post(f"{url}?token={log.token}", {"text": "Late"}, format="json")
        assert closed.status_code == 409 and closed.json()["error"]["code"] == "conversation_closed"


def test_sixty_requests_per_second_per_key(pavilion):
    _building, client = pavilion
    with mock.patch("api.views.time.time", return_value=1_800_000_000.0):
        codes = [client.get("/api/v1/messages/msg_0").status_code for _n in range(61)]
    assert codes[:60] == [404] * 60 and codes[60] == 429
    assert Language.objects.count() == 3


def test_an_app_list_left_behind_by_a_disconnected_building_is_taken_back(pavilion):
    building, client = pavilion
    left = List.objects.create(slug="pavilion-customers", kind="app", building=None, name={"en": "Customers"})
    staff_made = List.objects.create(slug="cultural-events", kind="campaign", building=None, name={"en": "Cultural"})
    assert client.put("/api/v1/lists/pavilion-customers", {"name": "Customers", "kind": "app"}, format="json").status_code == 200
    left.refresh_from_db()
    assert left.building == building
    # A list staff made is never taken over.
    assert client.put("/api/v1/lists/cultural-events", {"name": "Mine now", "kind": "campaign"}, format="json").status_code == 403
    staff_made.refresh_from_db()
    assert staff_made.building is None
