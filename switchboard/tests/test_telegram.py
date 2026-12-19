"""Telegram commands handled by a Switchboard workflow, and the workflow talking back in the chat."""
import json
from datetime import timedelta

import httpx
import pytest
from django.utils import timezone

from channels.models import TelegramBot, TelegramLink
from commands import connect, conversation
from commands.handler import process_update
from commands.models import BotMessage, BotText, Command, CommandLog
from commands.tests.test_commands import CHAT, callback, message
from core.models import Language
from core.views import save_languages
from people.models import Person
from switchboard import contract, events
from switchboard.models import Connection, Delivery, Idempotency, Wait

from .conftest import HOOK

pytestmark = pytest.mark.django_db

RESUME = HOOK + "/resume/"
WORKFLOWS = [{"id": "wf_12", "name": "My shifts", "enabled": True, "url": "https://switchboard.maplegrove.example/workflows/12/"},
             {"id": "wf_13", "name": "Feedback", "enabled": False, "url": "https://switchboard.maplegrove.example/workflows/13/"}]


@pytest.fixture
def bot(org, telegram):
    save_languages(["en", "uk", "fr"], "en")
    return TelegramBot.objects.create(name="Maple Grove", username="MapleGroveBot", token="123:test-token")


@pytest.fixture
def taras(bot):
    person = Person.objects.create(email="taras@example.com", first_name="Taras", last_name="Melnyk",
                                   language=Language.objects.get(code="uk"))
    TelegramLink.objects.create(person=person, bot=bot, chat_id=CHAT)
    return person


@pytest.fixture
def command(bot, connection):
    return Command.objects.create(bot=bot, name="shifts", target="switchboard", connection=connection, workflow_id="wf_12",
                                  workflow_name="My shifts", descriptions={"en": "My upcoming shifts"})


@pytest.fixture
def log(bot, taras, connection):
    return CommandLog.objects.create(bot=bot, person=taras, chat_id=CHAT, text="/shifts", command="shifts", target="switchboard")


def act(api, name, body, status, resume=None, key=None, branches=None):
    headers = {}
    if resume:
        headers["X-Switchboard-Resume"] = RESUME + resume
    if key:
        headers["Idempotency-Key"] = key
    response = api.act(name, body, **headers)
    assert response.status_code == status, response.content
    answer = response.json()
    if status < 300:
        assert contract.answer_problems(name, answer, branches) == []
    return answer


def press(public_id, n=0, chat_id=CHAT):
    sent = BotMessage.objects.get(pk=BotMessage.pk_from_public_id(public_id))
    return callback(f"m:{sent.pk}:{n}", chat_id=chat_id, message_id=sent.telegram_message_id)


BUTTONS = [{"value": "b1", "label": "This week"}, {"value": "b2", "label": "Next week"}, {"value": "b3", "label": "All"}]


# --------------------------------------------------------------------------- a command starts a workflow

def test_a_command_starts_its_workflow_and_post_office_says_nothing(command, taras, switchboard, telegram):
    Connection.objects.create(name="Other", webhook_url="https://sb2.example/hooks/building/zzz", webhook_secret="s")
    process_update(command.bot, message("/shifts next week"))
    assert len(switchboard.calls) == 1  # only the command's own Switchboard hears it
    url, event, headers = switchboard.calls[0]
    log = CommandLog.objects.get()
    assert url == HOOK and event["type"] == "telegram.command" and event["workflow"] == "wf_12"
    assert headers["X-Switchboard-Signature"] == events.sign(command.connection.webhook_secret, switchboard.raw)
    assert contract.event_problems("telegram.command", event["data"]) == []
    assert event["data"] == {
        "command": "shifts", "text": "/shifts next week", "arguments": "next week", "conversation": log.public_id,
        "bot": "MapleGroveBot", "connected": True,
        "person": {"id": taras.public_id, "name": "Taras Melnyk", "first_name": "Taras", "email": "taras@example.com",
                   "language": "uk", "attributed_to": "", "telegram_id": str(CHAT)}}
    assert event["subject"] == {"type": "person", "id": taras.public_id, "email": "taras@example.com", "name": "Taras Melnyk"}
    assert telegram.sent == []  # the workflow answers through its own steps
    assert (log.result, log.target, log.command) == ("answered", "switchboard", "shifts")
    delivery = Delivery.objects.get()
    assert (delivery.kind, delivery.status, delivery.attempts) == ("command", "delivered", 1)


@pytest.mark.parametrize("answer, result", [
    ((202, {"ok": True, "runs": 0}), "error"),  # switched off, deleted, or another trigger now
    ((202, {"ok": True}), "error"),  # a Switchboard that does not say
    ((500, {}), "error"),
    ((401, {}), "error"),
    (httpx.ConnectError("down"), "error"),
    (httpx.ReadTimeout("slow"), "no_answer"),
])
def test_when_no_workflow_starts_the_person_gets_the_no_answer_text(command, taras, switchboard, telegram, answer, result):
    BotText.objects.create(bot=command.bot, language="uk", no_answer="Зараз не працює.")
    switchboard.default = answer
    process_update(command.bot, message("/shifts"))
    assert [html for _chat, html, _b in telegram.sent] == ["Зараз не працює."]
    assert CommandLog.objects.get().result == result
    assert len(switchboard.calls) == 1  # once: the person is waiting, nothing is tried again later
    assert not Delivery.objects.filter(status="pending").exists()


def test_a_command_whose_switchboard_is_gone_gets_the_no_answer_text(command, taras, switchboard, telegram):
    command.connection.revoke()
    process_update(command.bot, message("/shifts"))
    assert "not working right now" in telegram.sent[-1][1] and not switchboard.calls
    Connection.objects.all().delete()
    command.refresh_from_db()
    assert command.connection is None and command.workflow_name == "My shifts"
    process_update(command.bot, message("/shifts"))
    assert CommandLog.objects.order_by("-pk").first().result == "error"


def test_410_from_switchboard_marks_the_connection(command, taras, switchboard, telegram):
    switchboard.default = (410, {})
    process_update(command.bot, message("/shifts"))
    command.connection.refresh_from_db()
    assert command.connection.status == "broken" and "not working right now" in telegram.sent[-1][1]


def test_connected_only_still_asks_an_unknown_chat_to_press_start(command, switchboard, telegram):
    assert command.connected_only  # as new commands are
    process_update(command.bot, message("/shifts", chat_id=999))
    assert not switchboard.calls and "/start" in telegram.sent[-1][1]


def test_a_chat_that_is_not_connected_is_passed_on_as_such(command, switchboard, telegram):
    command.connected_only = False
    command.save()
    process_update(command.bot, message("/shifts", chat_id=999))
    data = switchboard.calls[0][1]["data"]
    assert contract.event_problems("telegram.command", data) == []
    assert data["connected"] is False and data["person"]["telegram_id"] == "999"
    assert (data["person"]["id"], data["person"]["email"], data["person"]["first_name"]) == ("", "", "Taras")
    assert switchboard.calls[0][1]["subject"] is None


# --------------------------------------------------------------------------- Reply in the chat

def test_a_reply_reaches_the_chat_and_can_take_the_place_of_an_earlier_message(api, log, telegram):
    first = act(api, "telegram.reply", {"conversation": log.public_id, "text": "Looking up your *shifts*…"}, 200)
    assert telegram.sent[-1] == (CHAT, "Looking up your <b>shifts</b>…", None)
    second = act(api, "telegram.reply", {"conversation": log.public_id, "text": "Saturday at 9.", "replace": first["message_id"]}, 200)
    assert second["message_id"] == first["message_id"] and telegram.edits == [(CHAT, 1)]
    assert telegram.sent[-1][1] == "Saturday at 9."
    assert BotMessage.objects.count() == 1


def test_a_reply_says_what_is_wrong(api, log, telegram):
    def refused(body, status=422):
        return act(api, "telegram.reply", body, status)["error"]["message"]

    assert refused({"text": "Hi"}) == "Conversation is required."
    assert "no conversation “log_nope”" in refused({"conversation": "log_nope", "text": "Hi"})
    assert refused({"conversation": log.public_id}) == "Message is required."
    assert "at most 4096 characters" in refused({"conversation": log.public_id, "text": "x" * 4097})
    assert "no message “msg_nope”" in refused({"conversation": log.public_id, "text": "Hi", "replace": "msg_nope"})
    CommandLog.objects.update(last_activity_at=timezone.now() - timedelta(hours=25))
    assert "quiet for more than 24 hours" in refused({"conversation": log.public_id, "text": "Hi"}, 409)
    assert telegram.sent == []


def test_a_repeated_reply_is_not_sent_twice(api, log, telegram):
    body = {"conversation": log.public_id, "text": "Saturday at 9."}
    first = act(api, "telegram.reply", body, 200, key="run_1:s2")
    assert act(api, "telegram.reply", body, 200, key="run_1:s2") == first
    assert len(telegram.sent) == 1


# --------------------------------------------------------------------------- Send buttons and wait for a choice

def test_buttons_wait_and_the_press_carries_the_workflow_on(api, log, connection, switchboard, telegram):
    body = {"conversation": log.public_id, "text": "Which shifts?", "buttons": BUTTONS}
    answer = act(api, "telegram.menu", body, 202, resume="r1", key="run_1:s3", branches=["b1", "b2", "b3"])
    assert set(answer) == {"message_id"}
    _chat, html, keyboard = telegram.sent[-1]
    assert html == "Which shifts?" and [[b["text"] for b in row] for row in keyboard] == [["This week"], ["Next week"], ["All"]]
    wait = Wait.objects.get()
    assert (wait.kind, wait.state, wait.resume_url, wait.connection) == ("menu", "open", RESUME + "r1", connection)
    # Switchboard asking again (it never saw the 202) gets the same answer and no second message.
    assert api.act("telegram.menu", body, **{"Idempotency-Key": "run_1:s3", "X-Switchboard-Resume": RESUME + "r1"}).status_code == 202
    assert len(telegram.sent) == 1 and Idempotency.objects.get().status == 202

    process_update(log.bot, press(answer["message_id"], 1))
    (url, payload), = switchboard.resumes()
    assert url == RESUME + "r1"
    assert payload == {"output": {"choice": "Next week", "value": "b2"}, "branch": "b2"}
    assert contract.answer_problems("telegram.menu", {**answer, **payload["output"], "branch": payload["branch"]},
                                    ["b1", "b2", "b3"]) == []
    headers = switchboard.calls[-1][2]
    assert headers["X-Switchboard-Signature"] == events.sign(connection.webhook_secret, switchboard.raw)
    assert telegram.removed == [(CHAT, 1)]  # the buttons go once one is pressed
    wait.refresh_from_db()
    assert wait.state == "answered"
    assert Delivery.objects.get(kind="resume").status == "delivered"

    process_update(log.bot, press(answer["message_id"], 0))  # a second press does nothing
    assert len(switchboard.resumes()) == 1


def test_buttons_side_by_side_and_changing_a_menu_in_place(api, log, switchboard, telegram):
    first = act(api, "telegram.menu", {"conversation": log.public_id, "text": "Which shifts?", "buttons": BUTTONS,
                                       "side_by_side": True}, 202, resume="r1")
    assert [[b["text"] for b in row] for row in telegram.sent[-1][2]] == [["This week", "Next week"], ["All"]]
    second = act(api, "telegram.menu", {"conversation": log.public_id, "text": "Which day?", "replace": first["message_id"],
                                        "buttons": [{"value": "d1", "label": "Saturday"}]}, 202, resume="r2")
    assert second["message_id"] == first["message_id"] and telegram.edits == [(CHAT, 1)]
    assert list(Wait.objects.order_by("pk").values_list("state", flat=True)) == ["superseded", "open"]
    process_update(log.bot, press(second["message_id"], 0))
    assert switchboard.resumes() == [(RESUME + "r2", {"output": {"choice": "Saturday", "value": "d1"}, "branch": "d1"})]


def test_testing_the_step_shows_the_buttons_and_nothing_waits(api, log, switchboard, telegram):
    answer = act(api, "telegram.menu", {"conversation": log.public_id, "text": "Which?", "buttons": BUTTONS}, 200)
    assert not Wait.objects.exists()
    process_update(log.bot, press(answer["message_id"], 0))
    assert not switchboard.calls and telegram.removed == [(CHAT, 1)]


def test_buttons_are_checked(api, log, telegram):
    def refused(buttons, **extra):
        return act(api, "telegram.menu", {"conversation": log.public_id, "text": "Which?", "buttons": buttons, **extra},
                   422, resume="r1")["error"]["message"]

    assert "at least one button" in refused([])
    assert "at least one button" in refused(None)
    assert "at most 12 buttons" in refused([{"value": f"b{i}", "label": str(i)} for i in range(13)])
    assert "has no label" in refused([{"value": "b1", "label": " "}])
    assert "at most 60 characters" in refused([{"value": "b1", "label": "x" * 61}])
    assert "without its code" in refused([{"label": "Yes"}])
    assert "share the code" in refused([{"value": "b1", "label": "Yes"}, {"value": "b1", "label": "No"}])
    assert telegram.sent == [] and not Wait.objects.exists()


def test_the_answer_address_must_belong_to_the_connection(api, log, telegram):
    response = api.act("telegram.menu", {"conversation": log.public_id, "text": "Which?", "buttons": BUTTONS},
                       **{"X-Switchboard-Resume": "https://evil.example/hooks/building/tok123/resume/r1"})
    assert response.status_code == 422 and "not under this connection" in response.json()["error"]["message"]
    response = api.act("telegram.menu", {"conversation": log.public_id, "text": "Which?", "buttons": BUTTONS},
                       **{"X-Switchboard-Resume": HOOK + "extra/resume/r1"})
    assert response.status_code == 422
    assert telegram.sent == [] and not Wait.objects.exists()


def test_a_run_that_stopped_waiting_is_dropped_quietly(api, log, switchboard, telegram):
    answer = act(api, "telegram.menu", {"conversation": log.public_id, "text": "Which?", "buttons": BUTTONS}, 202, resume="r1")
    switchboard.answer("/resume/r1", 410)
    process_update(log.bot, press(answer["message_id"], 0))
    delivery = Delivery.objects.get(kind="resume")
    assert (delivery.status, delivery.http_status) == ("dropped", 410)
    assert len(telegram.sent) == 1  # nothing more is said
    log.bot.refresh_from_db()
    assert Connection.objects.get().status == "connected"  # 410 here is about the run, not the connection


def test_an_answer_that_never_gets_through_tells_the_person(api, log, switchboard, telegram):
    answer = act(api, "telegram.menu", {"conversation": log.public_id, "text": "Which?", "buttons": BUTTONS}, 202, resume="r1")
    switchboard.answer("/resume/r1", 503, {"error": {"code": "busy"}})
    process_update(log.bot, press(answer["message_id"], 0))
    delivery = Delivery.objects.get(kind="resume")
    assert delivery.status == "pending" and len(telegram.sent) == 1
    for _try in range(3):
        delivery.refresh_from_db()
        events.deliver_due(now=delivery.next_attempt_at)
    delivery.refresh_from_db()
    assert (delivery.status, delivery.attempts) == ("failed", 4)
    assert len(switchboard.resumes()) == 4 and len({json.dumps(p) for _u, p in switchboard.resumes()}) == 1
    assert "Вибачте" in telegram.sent[-1][1] or "not working right now" in telegram.sent[-1][1]
    assert len(telegram.sent) == 2


def test_an_answer_gets_through_on_a_later_try(api, log, switchboard, telegram):
    answer = act(api, "telegram.menu", {"conversation": log.public_id, "text": "Which?", "buttons": BUTTONS}, 202, resume="r1")
    switchboard.answer("/resume/r1", error=httpx.ConnectError("down"))
    process_update(log.bot, press(answer["message_id"], 2))
    switchboard.answer("/resume/r1", 202, {"ok": True})
    events.deliver_due(now=timezone.now() + timedelta(seconds=10))
    assert Delivery.objects.get(kind="resume").status == "delivered" and len(telegram.sent) == 1


def test_web_address_buttons_still_go_to_their_callback(log, switchboard, telegram):
    from unittest import mock

    sent, _created = conversation.post_message(log, {
        "text": "Which?", "callback_url": "https://hooks.maplegrove.example/pressed",
        "buttons": [[{"label": "Mine", "value": "mine"}]]})
    with mock.patch("commands.conversation.httpx.post", return_value=httpx.Response(
            200, text='{"reply": "Yours."}', request=httpx.Request("POST", "https://hooks.maplegrove.example/pressed"))) as post:
        process_update(log.bot, press(sent.public_id, 0))
    assert post.call_args.args[0] == "https://hooks.maplegrove.example/pressed"
    assert telegram.sent[-1][1] == "Yours." and not switchboard.calls


# --------------------------------------------------------------------------- Ask a question and wait for the answer

def test_a_question_takes_the_next_plain_text_as_its_answer(api, log, switchboard, telegram):
    process_update(log.bot, message("hello?"))  # nothing is asked yet: ignored, as always
    assert not switchboard.calls and telegram.sent == []
    answer = act(api, "telegram.question", {"conversation": log.public_id, "text": "What is your *phone number*?"}, 202,
                 resume="q1")
    assert telegram.sent[-1] == (CHAT, "What is your <b>phone number</b>?", None)
    process_update(log.bot, message("  604 555 0142 "))
    (url, payload), = switchboard.resumes()
    assert url == RESUME + "q1" and payload == {"output": {"answer": "604 555 0142"}}
    assert contract.answer_problems("telegram.question", {**answer, **payload["output"]}) == []
    process_update(log.bot, message("and another thing"))  # answered: later text is ignored again
    assert len(switchboard.resumes()) == 1 and len(telegram.sent) == 1


def test_only_the_newest_question_is_answered(api, log, switchboard, telegram):
    act(api, "telegram.question", {"conversation": log.public_id, "text": "Your phone?"}, 202, resume="q1")
    act(api, "telegram.question", {"conversation": log.public_id, "text": "Your street?"}, 202, resume="q2")
    assert list(Wait.objects.order_by("pk").values_list("state", flat=True)) == ["superseded", "open"]
    process_update(log.bot, message("12 Alder Street"))
    assert [url for url, _p in switchboard.resumes()] == [RESUME + "q2"]


def test_buttons_or_a_new_command_end_an_open_question(api, log, command, switchboard, telegram):
    act(api, "telegram.question", {"conversation": log.public_id, "text": "Your phone?"}, 202, resume="q1")
    act(api, "telegram.menu", {"conversation": log.public_id, "text": "Which?", "buttons": BUTTONS}, 202, resume="r1")
    process_update(log.bot, message("604 555 0142"))
    assert not switchboard.resumes()

    act(api, "telegram.question", {"conversation": log.public_id, "text": "Your phone?"}, 202, resume="q2")
    process_update(log.bot, message("/help"))
    process_update(log.bot, message("604 555 0142"))
    assert not switchboard.resumes()
    assert set(Wait.objects.filter(kind="question").values_list("state", flat=True)) == {"superseded"}


def test_a_question_in_another_chat_is_not_answered_from_here(api, log, switchboard, telegram):
    act(api, "telegram.question", {"conversation": log.public_id, "text": "Your phone?"}, 202, resume="q1")
    process_update(log.bot, message("604 555 0142", chat_id=999))
    assert not switchboard.resumes()


def test_the_email_address_after_start_comes_first(api, bot, connection, switchboard, telegram):
    """A chat that is not connected and was asked for its email: that flow wins over a workflow's question."""
    log = CommandLog.objects.create(bot=bot, chat_id=999, text="/ask", command="ask", target="switchboard")
    act(api, "telegram.question", {"conversation": log.public_id, "text": "What would you like to know?"}, 202, resume="q1")
    process_update(bot, callback("start:yes", chat_id=999))
    assert connect.is_waiting(bot, 999)
    before = len(telegram.sent)
    process_update(bot, message("someone@example.com", chat_id=999))
    assert not switchboard.resumes()  # taken as the address the bot asked for
    assert len(telegram.sent) == before + 1
    assert Wait.objects.get().state == "open"
