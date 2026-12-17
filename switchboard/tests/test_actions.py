"""The messaging actions and lookups Switchboard can call (PROTOCOL.md section 3), each answer held to the manifest."""
from unittest import mock

import pytest

from campaigns.models import Campaign
from content.models import Content, Template
from delivery.models import Message
from delivery.tests import helpers as h
from people.models import ConsentRecord, Person, Subscription
from people.services import set_subscription
from switchboard import actions, contract, manifest

pytestmark = pytest.mark.django_db

CHECKED = set()


def ok(api, name, body, status=200):
    """Call an action, expect it to work, and hold the answer to the manifest."""
    response = api.act(name, body)
    assert response.status_code == status, response.content
    answer = response.json()
    assert contract.answer_problems(name, answer) == []
    CHECKED.add(name)
    return answer


def refused(api, name, body, status=422):
    response = api.act(name, body)
    assert response.status_code == status, response.content
    return response.json()["error"]["message"]


@pytest.fixture
def newsletter(org):
    return h.make_list()


# --------------------------------------------------------------------------- email and notifications to one person

def test_an_email_with_just_a_subject_and_text(api, smtp):
    h.make_sender("app")
    answer = ok(api, "email.send", {"email": "Olena.K@example.com", "first_name": "Olena", "subject": "Your shift moved",
                                    "text": "Hi {first_name},\nit is now *Sunday* at 9.",
                                    "button_label": "See it", "button_url": "https://maplegrove.example/shifts"})
    to, mime = smtp.sent[-1]
    assert to == "olena.k@example.com" and mime["Subject"] == "Your shift moved"
    assert "Sunday" in smtp.text() and "https://maplegrove.example/shifts" in smtp.html()
    assert answer["message_id"]
    person = Person.objects.get()
    assert (person.email, person.first_name) == ("olena.k@example.com", "Olena")  # made on the way
    assert Message.objects.get().message_type == "service"


def test_an_email_says_what_is_wrong(api, smtp):
    assert "Subject is required" in refused(api, "email.send", {"email": "a@example.com", "text": "Hi"})
    assert "at most 150 characters" in refused(api, "email.send", {"email": "a@example.com", "subject": "x" * 151, "text": "Hi"})
    assert "both a label and a link" in refused(api, "email.send", {"email": "a@example.com", "subject": "S", "text": "T",
                                                                    "button_label": "Go"})
    # No sender is set up: nothing can go, and the answer says so instead of pretending.
    message = refused(api, "email.send", {"email": "a@example.com", "subject": "S", "text": "T"}, status=409)
    assert message.startswith("The email was not sent")
    assert not smtp.sent


def test_a_notification_goes_to_telegram_by_default_and_can_use_both(api, smtp):
    h.make_sender("app")
    bot = h.make_bot()
    person = h.make_person()
    assert "does not know anyone" in refused(api, "notification.send", {"email": "nobody@example.com", "text": "Hi"}, 409)
    assert "Nothing was sent" in refused(api, "notification.send", {"email": person.email, "text": "Hi"}, 409)  # no Telegram
    h.connect_telegram(person, bot, chat_id=555)
    with mock.patch("channels.telegram.TelegramClient") as client:
        client.return_value.send.return_value = {"message_id": 1}
        answer = ok(api, "notification.send", {"email": person.email, "text": "The hall is *closed* today."})
        assert answer["channels"] == "telegram"
        assert client.return_value.send.call_args.args[0] == 555
        both = ok(api, "notification.send", {"email": person.email, "text": "Closed today\nBoiler.", "channel": "all"})
    assert set(both["channels"].split(", ")) == {"email", "telegram"}
    assert smtp.sent[-1][1]["Subject"] == "Closed today"
    assert "must be one of" in refused(api, "notification.send", {"email": person.email, "text": "x", "channel": "sms"})


def test_an_app_template_is_filled_from_the_details(api, smtp):
    h.make_sender("app")
    building, _key = h.make_building()
    h.make_template(building, notification=False)
    answer = ok(api, "message.send_template", {
        "template": "pavilion.order_confirmation", "email": "olena.k@example.com", "first_name": "Olena",
        "variables": "order.number = 0142\norder.ready_time = 12:30"})
    assert answer["channels"] == "email"
    assert smtp.sent[-1][1]["Subject"] == "Order 0142 (Olena)" and "Ready at 12:30." in smtp.text()
    # JSON works too, for those who have it.
    ok(api, "message.send_template", {"template": "pavilion.order_confirmation", "email": "olena.k@example.com",
                                      "variables": '{"order": {"number": "0143", "ready_time": "1pm"}}'})
    assert smtp.sent[-1][1]["Subject"] == "Order 0143 (Olena)"
    assert "no app message template" in refused(api, "message.send_template", {"template": "nope", "email": "a@example.com"})
    assert "line 1" in refused(api, "message.send_template", {"template": "pavilion.order_confirmation",
                                                              "email": "a@example.com", "variables": "just words"})


def test_details_are_read_line_by_line():
    assert actions.read_variables("a = 1\n\n order.number=0142 \norder.items = 2 = two") == {
        "a": "1", "order": {"number": "0142", "items": "2 = two"}}
    assert actions.read_variables('{"a": {"b": 2}}') == {"a": {"b": 2}}
    assert actions.read_variables("") == {} and actions.read_variables(None) == {}
    with pytest.raises(actions.ActionError):
        actions.read_variables("{broken")


# --------------------------------------------------------------------------- lists

def test_a_notification_to_a_list_follows_subscriptions(api, newsletter, smtp):
    h.make_sender("newsletter")
    h.make_sender("app")
    h.subscribe(h.make_person("sub@example.com", "Sub"), newsletter)
    off = h.make_person("off@example.com", "Off")
    h.subscribe(off, newsletter)
    set_subscription(off, newsletter, "email", False)
    answer = ok(api, "notification.send_list", {"list": "newsletter", "text": "Hall closed today\nThe boiler is being fixed.",
                                                "channel": "email"})
    assert answer["recipients"] == 1 and [to for to, _m in smtp.sent] == ["sub@example.com"]
    assert "has no list “nope”" in refused(api, "notification.send_list", {"list": "nope", "text": "x"})


def test_a_campaign_from_a_template_goes_to_the_chosen_lists(api, newsletter, smtp):
    h.make_sender("newsletter")
    volunteers = h.make_list("volunteers", name="Volunteers")
    h.subscribe(h.make_person("a@example.com", "A"), newsletter)
    h.subscribe(h.make_person("b@example.com", "B"), volunteers)
    template = Template.objects.create(key="monthly-news", kind="campaign", name="Monthly news", message_type="newsletter")
    Content.objects.create(template=template, language="en", form="email", subject="News for {first_name}: {theme}",
                           blocks=[{"id": "b1", "type": "text", "text": "This month: {theme}."}])
    assert api.get("/options/campaign_templates").json()["options"] == [{"value": "monthly-news", "label": "Monthly news"}]

    draft = ok(api, "campaign.send", {"template": "monthly-news", "list": "newsletter", "send": "draft", "name": "June news"})
    assert (draft["state"], draft["started"]) == ("draft", False) and not smtp.sent
    assert draft["url"] == f"https://post.maplegrove.example/campaigns/{draft['campaign_id']}/"

    sent = ok(api, "campaign.send", {"template": "monthly-news", "list": "newsletter", "more_lists": "volunteers, newsletter",
                                     "variables": "theme = coats"})
    assert sent["started"] is True and sent["problems"] == ""
    assert sorted(to for to, _m in smtp.sent) == ["a@example.com", "b@example.com"]
    assert {m["Subject"] for _to, m in smtp.sent} == {"News for A: coats", "News for B: coats"}
    campaign = Campaign.objects.order_by("-pk").first()
    assert campaign.public_id == sent["campaign_id"]
    assert campaign.name == "Monthly news" and campaign.lists.count() == 2
    assert "no campaign template" in refused(api, "campaign.send", {"template": "x", "list": "newsletter"})


def test_a_campaign_that_cannot_go_stays_a_draft_and_says_why(api, newsletter):
    template = Template.objects.create(key="monthly-news", kind="campaign", name="Monthly news", message_type="newsletter")
    Content.objects.create(template=template, language="en", form="email", subject="News", blocks=[
        {"id": "b1", "type": "text", "text": "Hello."}])
    answer = ok(api, "campaign.send", {"template": "monthly-news", "list": "newsletter"})  # no sender set up
    assert answer["started"] is False and answer["state"] == "draft" and answer["problems"]


def test_list_members_come_as_a_list(api, newsletter):
    empty = ok(api, "list.members", {"list": "newsletter"})
    assert empty == {"found": False, "count": 0, "people": []}
    olena = h.make_person()
    h.subscribe(olena, newsletter)
    h.subscribe(olena, newsletter, "telegram")
    h.subscribe(h.make_person("taras@example.com", "Taras", language="uk"), newsletter)
    answer = ok(api, "list.members", {"list": "newsletter"})
    assert answer["found"] is True and answer["count"] == 2
    assert answer["people"][0] == {"person_id": olena.public_id, "name": "Olena", "first_name": "Olena",
                                   "email": "olena.k@example.com", "language": "en", "channels": "email, telegram"}
    assert answer["people"][1]["language"] == "uk"


def test_adding_to_a_newsletter_needs_what_they_agreed_to(api, newsletter):
    message = refused(api, "list.add", {"list": "newsletter", "email": "new@example.com"})
    assert "newsletter list" in message and "said yes to" in message
    assert not Person.objects.exists()
    answer = ok(api, "list.add", {"list": "newsletter", "email": "new@example.com", "first_name": "New", "language": "uk",
                                  "consent": "Yes, send me the Maple Grove newsletter (volunteer form)."})
    assert answer["added"] is True and answer["state"] == "on"
    person = Person.objects.get()
    assert person.language_code == "uk"
    consent = ConsentRecord.objects.get()
    assert consent.wording.startswith("Yes, send me") and consent.method == "api" and "Switchboard" in consent.note
    assert Subscription.objects.get().consent == consent
    assert ok(api, "list.add", {"list": "newsletter", "email": "new@example.com"})["added"] is True  # already on: no wording needed

    # Someone who unsubscribed is never put back by a workflow.
    set_subscription(person, newsletter, "email", False)
    back = ok(api, "list.add", {"list": "newsletter", "email": "new@example.com", "consent": "They said yes again."})
    assert back["added"] is False and back["state"] == "off" and "unsubscribed" in back["reason"]
    assert Subscription.objects.get().state == "off"


def test_an_app_list_takes_people_without_wording_and_remove_takes_them_off(api, org):
    building, _key = h.make_building()
    h.make_list("pavilion-volunteers", kind="app", building=building, name="Volunteers")
    answer = ok(api, "list.add", {"list": "pavilion-volunteers", "email": "v@example.com"})
    assert answer["added"] is True
    gone = ok(api, "list.remove", {"list": "pavilion-volunteers", "email": "v@example.com"})
    assert gone["found"] is True and gone["removed"] is True and not Subscription.objects.exists()
    assert ok(api, "list.remove", {"list": "pavilion-volunteers", "email": "v@example.com"})["removed"] is False
    assert ok(api, "list.remove", {"list": "pavilion-volunteers", "email": "nobody@example.com"}) == {"found": False, "removed": False}


def test_removing_from_a_newsletter_unsubscribes(api, newsletter):
    person = h.make_person()
    h.subscribe(person, newsletter)
    h.subscribe(person, newsletter, "telegram")
    assert ok(api, "list.remove", {"list": "newsletter", "email": person.email, "channel": "telegram"})["removed"] is True
    assert dict(Subscription.objects.values_list("channel", "state")) == {"email": "on", "telegram": "off"}
    ok(api, "list.remove", {"list": "newsletter", "email": person.email})
    assert set(Subscription.objects.values_list("state", flat=True)) == {"off"}


# --------------------------------------------------------------------------- people

def test_finding_a_person_tells_how_they_can_be_reached(api, newsletter):
    assert ok(api, "person.find", {"email": "nobody@example.com"}) == {"found": False}
    assert "Give an Email or a Person ID" in refused(api, "person.find", {})
    bot = h.make_bot()
    person = h.make_person(last_name="Kovalenko")
    h.subscribe(person, newsletter)
    answer = ok(api, "person.find", {"email": "OLENA.K@example.com"})
    assert answer["found"] is True and answer["person_id"] == person.public_id and answer["name"] == "Olena Kovalenko"
    assert (answer["email_works"], answer["telegram_connected"], answer["push_connected"]) == (True, False, False)
    assert answer["preferences_url"].startswith("https://post.maplegrove.example/")
    assert "t.me/MapleGroveBot" in answer["telegram_connect_url"]
    assert answer["count"] == 1 and answer["lists"] == [{"list": "newsletter", "name": "Newsletter", "kind": "campaign",
                                                         "channels": "email"}]
    h.connect_telegram(person, bot)
    by_id = ok(api, "person.find", {"person_id": person.public_id})
    assert by_id["telegram_connected"] is True
    assert ok(api, "person.find", {"person_id": "p_nope"}) == {"found": False}


def test_add_or_update_a_person_and_stop_their_newsletters(api, newsletter):
    made = ok(api, "person.ensure", {"email": "new@example.com", "first_name": "New", "last_name": "Person", "language": "fr"})
    assert made["created"] is True
    person = Person.objects.get()
    assert (person.first_name, person.last_name, person.language_code) == ("New", "Person", "fr")
    assert ok(api, "person.ensure", {"email": "new@example.com"})["created"] is False
    h.subscribe(person, newsletter)
    stopped = ok(api, "person.unsubscribe", {"email": "new@example.com"})
    assert stopped == {"found": True, "person_id": person.public_id, "stopped": 1}
    assert Subscription.objects.get().state == "off"
    assert ok(api, "person.unsubscribe", {"email": "nobody@example.com"}) == {"found": False, "stopped": 0}


def test_lookups_do_not_keep_idempotency_records(api):
    from switchboard.models import Idempotency

    api.act("person.find", {"email": "a@example.com"}, **{"Idempotency-Key": "k"})
    assert not Idempotency.objects.exists()


def test_every_messaging_action_was_checked_against_the_manifest():
    conversation = {"telegram.reply", "telegram.menu", "telegram.question"}  # test_conversation.py
    assert CHECKED == {a["name"] for a in manifest.ACTIONS} - conversation
