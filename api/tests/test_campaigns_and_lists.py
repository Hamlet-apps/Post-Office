"""Buildings using Post Office for everything they used listmonk for: their own app lists (customers, staff),
essential emails nobody can switch off, campaign lists staff made, and newsletters started from the app."""
import datetime

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from campaigns.models import Campaign
from content.models import Content, Template
from content.render import inline_html
from content.services import PLAIN_KEY, ensure_plain_template
from delivery import pipeline
from delivery.models import Message
from delivery.tests import helpers as h
from people.models import List, Subscription

pytestmark = pytest.mark.django_db

EVENT_TEMPLATE = {
    "key": "pavilion.event_open", "kind": "campaign", "name": "Event announcement", "fires": "A new event is saved",
    "variables": {"event": {"label": "event title", "sample": "Trivia night"}, "link": {"label": "link", "sample": "https://x"}},
    "content": {"en": {"email": {"subject": "Come to {event}", "blocks": [
        {"type": "text", "text": "Hi {first_name}, {event} is on. Details: {link}"}]}}},
}
RESET_TEMPLATE = {
    "key": "pavilion.password_reset", "name": "Password reset", "essential": True,
    "content": {"en": {"email": {"subject": "Reset your password", "blocks": [{"type": "text", "text": "{link}"}]}}},
}


def _client(key):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {key}")
    return client


@pytest.fixture
def pavilion(org):
    building, key = h.make_building()
    h.make_sender("app")
    h.make_sender("newsletter")
    client = _client(key)
    assert client.put("/api/v1/templates", {"templates": [EVENT_TEMPLATE, RESET_TEMPLATE]}, format="json").status_code == 200
    for slug, name in (("customers", "Customers"), ("staff", "Staff")):
        assert client.put(f"/api/v1/lists/{slug}", {"name": name, "kind": "app"}, format="json").status_code == 201
    return building, client


def _consent(when):
    return {"wording": "Send me the monthly menu email.", "given_at": when.isoformat()}


def test_buildings_register_campaign_templates_and_essential_messages(pavilion):
    building, _client = pavilion
    event = Template.objects.get(key="pavilion.event_open")
    assert (event.kind, event.building, event.message_type, event.essential) == ("campaign", building, "newsletter", False)
    reset = Template.objects.get(key="pavilion.password_reset")
    assert (reset.kind, reset.essential) == ("app", True)
    assert Content.objects.filter(template=event, language="en", form="email").exists()


def test_an_app_message_goes_to_the_app_list_it_names(pavilion, smtp):
    _building, client = pavilion
    sent = client.post("/api/v1/messages", {"template": "pavilion.password_reset", "list": "staff",
                                            "to": {"external_id": "user_7", "email": "dana@example.org"},
                                            "data": {"link": "https://x/reset"}, "idempotency_key": "r1"}, format="json")
    assert sent.status_code == 202
    assert Message.objects.get().list.slug == "staff"
    assert Subscription.objects.filter(list__slug="staff", person__email="dana@example.org", state="on").exists()

    other, _key = h.make_building("Town Hall", "town_hall")
    h.make_list("volunteers", kind="app", building=other)
    foreign = client.post("/api/v1/messages", {"template": "pavilion.password_reset", "list": "volunteers",
                                               "to": {"email": "dana@example.org"}, "idempotency_key": "r2"}, format="json")
    assert foreign.status_code == 403
    h.make_list("news", kind="campaign")
    news = client.post("/api/v1/messages", {"template": "pavilion.password_reset", "list": "news",
                                            "to": {"email": "dana@example.org"}, "idempotency_key": "r3"}, format="json")
    assert news.status_code == 403  # not one of the building's own app lists


def test_essential_emails_come_even_after_email_is_turned_off(pavilion, smtp):
    _building, client = pavilion
    person = h.make_person(email="dana@example.org")
    customers = List.objects.get(slug="customers")
    Subscription.objects.update_or_create(person=person, list=customers, channel="email", defaults={"state": "off"})

    reset = Template.objects.get(key="pavilion.password_reset")
    sent = pipeline.send_app_message(reset, person, {"link": "https://x"}, app_list=customers)
    assert [m.state for m in sent] != ["skipped"]

    reset.essential = False
    reset.save()
    skipped = pipeline.send_app_message(reset, person, {"link": "https://x"}, app_list=customers)
    assert [m.state for m in skipped] == ["skipped"] and "turned email off" in skipped[0].error.lower()


def test_lists_answers_the_buildings_own_and_staff_campaign_lists(pavilion):
    _building, client = pavilion
    h.make_list("cultural-events", name="Cultural events")
    other, _key = h.make_building("Town Hall", "town_hall")
    h.make_list("volunteers", kind="app", building=other)
    h.make_list("town-hall-news", building=other)
    answer = client.get("/api/v1/lists").json()["lists"]
    by_slug = {row["slug"]: row for row in answer}
    assert set(by_slug) == {"customers", "staff", "cultural-events"}
    assert (by_slug["cultural-events"]["owner"], by_slug["cultural-events"]["kind"]) == ("staff", "campaign")
    assert by_slug["customers"]["owner"] == "you"


def test_a_building_adds_people_to_a_staff_list_with_consent(pavilion):
    _building, client = pavilion
    h.make_list("cultural-events", name="Cultural events")
    url = "/api/v1/lists/cultural-events/members/cust_1"
    refused = client.put(url, {"email": "olena@example.org"}, format="json")
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "consent_required"
    joined = client.put(url, {"email": "olena@example.org", "consent": _consent(timezone.now())}, format="json")
    assert joined.status_code == 200 and joined.json()["channels"]["email"] == "on"

    other, _key = h.make_building("Town Hall", "town_hall")
    h.make_list("town-hall-news", building=other)
    foreign = client.put("/api/v1/lists/town-hall-news/members/cust_1",
                         {"email": "olena@example.org", "consent": _consent(timezone.now())}, format="json")
    assert foreign.status_code == 403


def test_leaving_a_newsletter_wins_over_an_older_yes(pavilion):
    _building, client = pavilion
    h.make_list("cultural-events", name="Cultural events")
    url = "/api/v1/lists/cultural-events/members/cust_1"
    ticked = timezone.now() - datetime.timedelta(days=30)
    client.put(url, {"email": "olena@example.org", "channels": ["email"], "consent": _consent(ticked)}, format="json")
    Subscription.objects.filter(list__slug="cultural-events").update(state="off", updated_at=timezone.now())

    again = client.put(url, {"email": "olena@example.org", "channels": ["email"], "consent": _consent(ticked)}, format="json")
    assert again.json()["channels"]["email"] == "off"  # a re-sync of the old tick does not bring them back
    later = client.put(url, {"email": "olena@example.org", "channels": ["email"],
                             "consent": _consent(timezone.now() + datetime.timedelta(seconds=1))}, format="json")
    assert later.json()["channels"]["email"] == "on"  # they ticked it again
    assert client.get(url).json()["channels"] == {"email": "on"}
    assert client.get("/api/v1/lists/cultural-events/members/nobody").json()["channels"] == {}


def test_an_app_starts_a_campaign_from_its_template(pavilion, smtp):
    building, client = pavilion
    news = h.make_list("cultural-events", name="Cultural events")
    reader = h.make_person(email="reader@example.org", first_name="Ira")
    h.subscribe(reader, news)
    body = {"template": "pavilion.event_open", "name": "New event: Trivia night", "lists": ["cultural-events"],
            "data": {"event": "Trivia night", "link": "https://pavilion.example/events/4"}, "idempotency_key": "event-4"}
    made = client.post("/api/v1/campaigns", body, format="json")
    assert made.status_code == 201, made.content
    answer = made.json()
    assert answer["state"] == "scheduled", answer["problems"]
    assert answer["lists"] == ["cultural-events"] and answer["problems"] == []
    campaign = Campaign.objects.get()
    assert (campaign.building, campaign.data["event"], campaign.name) == (building, "Trivia night", "New event: Trivia night")
    assert client.post("/api/v1/campaigns", body, format="json").json()["id"] == answer["id"]  # sent twice, made once
    assert Campaign.objects.count() == 1

    pipeline.send_campaign(campaign)
    assert len(smtp.sent) == 1
    email = smtp.sent[0][1]
    assert email["Subject"] == "Come to Trivia night"
    html = email.get_body(("html",)).get_content()
    assert "Hi Ira, Trivia night is on." in html and "pavilion.example/events/4" in html


def test_a_campaign_can_wait_as_a_draft_and_is_checked(pavilion):
    _building, client = pavilion
    h.make_list("cultural-events", name="Cultural events")
    draft = client.post("/api/v1/campaigns", {"template": "pavilion.event_open", "lists": ["cultural-events"], "send": "draft",
                                               "data": {"event": "Choir"}, "idempotency_key": "e5"}, format="json")
    assert draft.status_code == 201 and draft.json()["state"] == "draft"
    unknown = client.post("/api/v1/campaigns", {"template": "pavilion.nope", "lists": ["cultural-events"],
                                                 "idempotency_key": "e6"}, format="json")
    assert unknown.status_code == 404
    # Its own app list is fine: the campaign reaches those who said yes to news there.
    app_list = client.post("/api/v1/campaigns", {"template": "pavilion.event_open", "lists": ["customers"],
                                                  "send": "draft", "idempotency_key": "e7"}, format="json")
    assert app_list.status_code == 201 and app_list.json()["lists"] == ["customers"]
    no_key = client.post("/api/v1/campaigns", {"template": "pavilion.event_open", "lists": ["cultural-events"]}, format="json")
    assert no_key.status_code == 400 and no_key.json()["error"]["code"] == "idempotency_key_required"


def test_bare_web_addresses_become_links():
    out = inline_html("See https://example.org/a?b=1. And [the menu](https://example.org/m).")
    assert '<a href="https://example.org/a?b=1">https://example.org/a?b=1</a>.' in out
    assert '<a href="https://example.org/m">the menu</a>' in out


def test_the_plain_message_template_is_made_once(org):
    template = ensure_plain_template()
    assert template.key == PLAIN_KEY and template.kind == "campaign"
    assert set(template.contents.values_list("language", flat=True)) == {"en", "uk", "fr"}
    assert ensure_plain_template() is None


def test_an_app_writes_a_campaign_itself_in_each_language(pavilion, smtp):
    _building, client = pavilion
    news = h.make_list("cultural-events", name="Cultural events")
    h.subscribe(h.make_person(email="en@example.org", first_name="Ira"), news)
    h.subscribe(h.make_person(email="uk@example.org", first_name="Оля", language="uk"), news)
    body = {"name": "Event: Choir night", "lists": ["cultural-events"], "idempotency_key": "event-9", "content": {
        "en": {"email": {"subject": "Choir night", "html": "<p>Hi {{ first_name }}, choir night is on.</p>"}},
        "uk": {"email": {"subject": "Вечір хору", "html": "<p>Вітаємо, {{ first_name }}! Вечір хору.</p>"}}}}
    made = client.post("/api/v1/campaigns", body, format="json")
    assert made.status_code == 201 and made.json()["state"] == "scheduled", made.json()
    pipeline.send_campaign(Campaign.objects.get())
    subjects = sorted(m[1]["Subject"] for m in smtp.sent)
    assert subjects == ["Choir night", "Вечір хору"]
    html = {m[0]: m[1].get_body(("html",)).get_content() for m in smtp.sent}
    assert "Hi Ira, choir night is on." in html["en@example.org"] and "Unsubscribe" in html["en@example.org"]

    bad = dict(body, idempotency_key="event-10", content={"en": {"email": {"subject": "x", "html": "{{ x|upper }}"}}})
    assert client.post("/api/v1/campaigns", bad, format="json").status_code == 400
    elsewhere = dict(body, idempotency_key="event-12", content={**body["content"], "de": {"email": {"subject": "x", "html": "<p>x</p>"}}})
    answer = client.post("/api/v1/campaigns", elsewhere, format="json").json()
    assert answer["skipped_languages"] == ["de"]  # a language this Post Office doesn't write is left out
    only = dict(body, idempotency_key="event-13", content={"de": {"email": {"subject": "x", "html": "<p>x</p>"}}})
    assert client.post("/api/v1/campaigns", only, format="json").status_code == 400
    nameless = dict(body, idempotency_key="event-11", name="")
    assert client.post("/api/v1/campaigns", nameless, format="json").status_code == 400


def test_a_campaign_sent_now_starts_straight_away(pavilion, smtp, django_capture_on_commit_callbacks):
    _building, client = pavilion
    news = h.make_list("cultural-events", name="Cultural events")
    h.subscribe(h.make_person(email="ira@example.org", first_name="Ira"), news)
    body = {"template": "pavilion.event_open", "lists": ["cultural-events"], "idempotency_key": "event-20",
            "data": {"event": "Carols", "link": "https://x", "by_language": {"en": {"event": "Carols night"}}}}
    with django_capture_on_commit_callbacks(execute=True):
        made = client.post("/api/v1/campaigns", body, format="json")
    assert made.status_code == 201, made.content
    assert Campaign.objects.get().state != "scheduled"  # no waiting for the beat task
    assert [m[1]["Subject"] for m in smtp.sent] == ["Come to Carols night"]  # the reader's language's values
