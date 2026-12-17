"""Telegram commands (spec section 12). Nothing here touches the network:
httpx and channels.telegram.TelegramClient are always patched."""
import json
import logging
from datetime import timedelta
from unittest import mock

import httpx
import pytest
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from channels.models import TelegramBot, TelegramLink
from channels.telegram import TelegramError
from commands import forward
from commands.handler import RATE_LIMIT, process_update, sync_bot_menu
from commands import conversation
from commands.models import BotText, Command, CommandLog
from core.fields import decrypt
from core.models import Language, Organization, TeamMember
from core.views import save_languages
from people import services, tokens
from people.models import List, Person, Subscription

pytestmark = pytest.mark.django_db

CHAT = 48213377
SECRET = "Bearer mg_feedback_key_do_not_leak"


class FakeTelegram:
    """Stands in for TelegramClient: records what would have been sent."""

    sent = []  # (chat_id, html, buttons)
    menus = []  # (language_code, commands)
    callbacks = []
    removed = []  # (chat_id, message_id)
    edits = []  # (chat_id, message_id)
    cleared = []  # (scope type, language_code)
    fail_with = None

    def __init__(self, bot=None, token=None, timeout=15):
        self.bot = bot

    def send(self, chat_id, html, button=None, image_url=None, buttons=None):
        if FakeTelegram.fail_with:
            raise FakeTelegram.fail_with
        FakeTelegram.sent.append((chat_id, html, buttons))
        return {"message_id": len(FakeTelegram.sent)}

    def set_my_commands(self, commands, language_code=None):
        if FakeTelegram.fail_with:
            raise FakeTelegram.fail_with
        FakeTelegram.menus.append((language_code, commands))
        return True

    def delete_my_commands(self, scope=None, language_code=None):
        FakeTelegram.cleared.append(((scope or {}).get("type"), language_code))
        return True

    def edit(self, chat_id, message_id, html, buttons=None):
        if FakeTelegram.fail_with:
            raise FakeTelegram.fail_with
        FakeTelegram.edits.append((chat_id, message_id))
        FakeTelegram.sent.append((chat_id, html, buttons))  # what the person now sees
        return True

    def remove_buttons(self, chat_id, message_id):
        FakeTelegram.removed.append((chat_id, message_id))
        return True

    def answer_callback(self, callback_query_id, text=None):
        FakeTelegram.callbacks.append((callback_query_id, text))
        return True


@pytest.fixture(autouse=True)
def telegram_client(settings):
    cache.clear()
    settings.ALLOW_PRIVATE_TARGETS = True  # skips the DNS lookup; the safety tests switch it off
    settings.PUBLIC_URL = "https://post.example"
    FakeTelegram.sent, FakeTelegram.menus, FakeTelegram.callbacks, FakeTelegram.fail_with = [], [], [], None
    FakeTelegram.cleared, FakeTelegram.removed, FakeTelegram.edits = [], [], []
    with mock.patch("channels.telegram.TelegramClient", FakeTelegram):
        yield FakeTelegram


@pytest.fixture
def bot():
    save_languages(["en", "uk", "fr"], "en")
    return TelegramBot.objects.create(name="Maple Grove", username="MapleGroveBot", token="123:test-token")


@pytest.fixture
def taras(bot):
    person = Person.objects.create(email="taras@example.com", first_name="Taras", language=Language.objects.get(code="uk"))
    TelegramLink.objects.create(person=person, bot=bot, chat_id=CHAT)
    return person


def message(text, chat_id=CHAT):
    return {"update_id": 1, "message": {"message_id": 5, "chat": {"id": chat_id, "type": "private"},
                                        "from": {"id": chat_id, "first_name": "Taras", "username": "taras_m"}, "text": text}}


def make_command(bot, **kwargs):
    defaults = {"name": "shifts", "method": "POST", "url": "https://hooks.maplegrove.example/shifts",
                "body": forward.DEFAULT_BODY, "reply_path": "reply",
                "descriptions": {"en": "My upcoming shifts", "uk": "Мої найближчі зміни"}}
    defaults.update(kwargs)
    return Command.objects.create(bot=bot, **defaults)


def answer(body=None, status=200, text=None):
    """An httpx response for the patched httpx.request."""
    if text is None:
        text = json.dumps(body if body is not None else {"reply": "You are on *Saturday* at 9."})
    return httpx.Response(status, text=text, request=httpx.Request("POST", "https://hooks.maplegrove.example/"))


def patch_http(**kwargs):
    return mock.patch("commands.forward.httpx.request", **kwargs)


# --------------------------------------------------------------------------- built-in commands

def test_help_lists_commands_in_the_persons_language(bot, taras, telegram_client):
    make_command(bot)
    make_command(bot, name="hidden", enabled=False, descriptions={"en": "Switched off"})
    process_update(bot, message("/help"))
    chat_id, html, _buttons = telegram_client.sent[-1]
    assert chat_id == CHAT
    assert "/shifts - Мої найближчі зміни" in html  # Ukrainian, the person's language
    assert "My upcoming shifts" not in html and "/hidden" not in html
    assert "/start" in html and "/settings" in html and "/help" in html
    log = CommandLog.objects.get()
    assert (log.command, log.target, log.result, log.person) == ("help", "built_in", "answered", taras)


def test_help_for_an_unknown_chat_uses_the_default_language(bot, telegram_client):
    make_command(bot)
    process_update(bot, message("/help@MapleGroveBot"))
    assert "/shifts - My upcoming shifts" in telegram_client.sent[-1][1]


def test_text_that_is_not_a_command_is_ignored(bot, taras, telegram_client):
    process_update(bot, message("hello there"))
    process_update(bot, message("/help@SomeOtherBot"))
    assert telegram_client.sent == [] and not CommandLog.objects.exists()


def test_start_with_a_token_links_the_chat(bot, telegram_client):
    person = Person.objects.create(email="olena@example.com", first_name="Olena")
    app_list = List.objects.create(name={"en": "Volunteers"}, slug="volunteers", kind="app")
    news = List.objects.create(name={"en": "Newsletter"}, slug="newsletter", kind="campaign")
    other_news = List.objects.create(name={"en": "Events"}, slug="events", kind="campaign")
    services.set_subscription(person, app_list, "email", True)
    consent = services.record_consent(person, [news], "signup_form", "I agree to receive the newsletter")
    services.set_subscription(person, news, "email", True, consent=consent)
    token = tokens.connect_token(person)

    process_update(bot, message(f"/start {token}", chat_id=777))

    link = TelegramLink.objects.get(bot=bot, chat_id=777)
    assert link.person == person and link.blocked_at is None and link.username == "taras_m"
    assert "Olena" in telegram_client.sent[-1][1]
    on = set(Subscription.objects.filter(person=person, channel="telegram", state="on").values_list("list__slug", flat=True))
    assert on == {"volunteers", "newsletter"}  # the app list, and the newsletter they consented to by email
    assert Subscription.objects.get(person=person, list=news, channel="telegram").consent == consent
    assert not Subscription.objects.filter(person=person, list=other_news).exists()  # never without consent
    assert CommandLog.objects.get().person == person
    # The token is single-use.
    process_update(bot, message(f"/start {token}", chat_id=888))
    assert not TelegramLink.objects.filter(chat_id=888).exists()


def callback(data, chat_id=CHAT, message_id=7):
    return {"update_id": 3, "callback_query": {"id": "cb9", "data": data, "from": {"id": chat_id},
                                               "message": {"message_id": message_id, "chat": {"id": chat_id}}}}


def test_start_without_a_token_asks_whether_they_signed_up(bot, telegram_client):
    org = Organization.get()
    org.name = "Maple Grove"
    org.save()
    process_update(bot, message("/start"))
    _chat, html, buttons = telegram_client.sent[-1]
    assert "already signed up for messages from Maple Grove" in html
    assert [b["callback_data"] for b in buttons[0]] == ["start:yes", "start:no"]


def test_no_sends_the_signup_form_and_removes_the_buttons(bot, telegram_client):
    process_update(bot, callback("start:no"))
    assert "https://post.example/join" in telegram_client.sent[-1][1]
    assert telegram_client.removed == [(CHAT, 7)]
    process_update(bot, message("someone@example.com"))  # not waiting for an address: ignored
    assert len(telegram_client.sent) == 1


def test_yes_then_an_address_emails_the_connect_link(bot, telegram_client):
    person = Person.objects.create(email="olena@example.com", first_name="Olena")
    process_update(bot, callback("start:yes"))
    assert "email address you signed up with" in telegram_client.sent[-1][1]
    with mock.patch("people.signup.send_telegram_connect_email", return_value=True) as emailed:
        process_update(bot, message("not an address"))
        assert "does not look like an email address" in telegram_client.sent[-1][1]
        process_update(bot, message("  Olena@Example.com "))
    emailed.assert_called_once_with(person, bot)
    assert "olena@example.com is signed up with us" in telegram_client.sent[-1][1]
    # The wait is over: more text is ignored.
    sent = len(telegram_client.sent)
    process_update(bot, message("olena@example.com"))
    assert len(telegram_client.sent) == sent


def test_an_unknown_address_gets_the_same_answer_and_no_email(bot, telegram_client):
    process_update(bot, callback("start:yes"))
    with mock.patch("people.signup.send_telegram_connect_email") as emailed:
        process_update(bot, message("nobody@example.com"))
    emailed.assert_not_called()
    assert "nobody@example.com is signed up with us" in telegram_client.sent[-1][1]


def test_connect_emails_are_limited(bot, telegram_client):
    Person.objects.create(email="olena@example.com")
    with mock.patch("people.signup.send_telegram_connect_email", return_value=True) as emailed:
        for _ in range(2):  # the same address twice: one email
            process_update(bot, callback("start:yes"))
            process_update(bot, message("olena@example.com"))
        assert emailed.call_count == 1
        for n in range(2):  # a chat gets three tries an hour
            process_update(bot, callback("start:yes"))
            process_update(bot, message(f"other{n}@example.com"))
    assert "try again in an hour" in telegram_client.sent[-1][1]


def test_a_command_ends_the_wait_for_an_address(bot, telegram_client):
    process_update(bot, callback("start:yes"))
    process_update(bot, message("/help"))
    sent = len(telegram_client.sent)
    process_update(bot, message("olena@example.com"))
    assert len(telegram_client.sent) == sent


def test_an_address_typed_in_a_connected_chat_is_ignored(bot, taras, telegram_client):
    process_update(bot, callback("start:yes"))
    assert "already connected" in telegram_client.sent[-1][1]
    process_update(bot, message("taras@example.com"))
    assert len(telegram_client.sent) == 1


def test_start_again_clears_a_block_and_shows_preferences(bot, taras, telegram_client):
    TelegramLink.objects.filter(chat_id=CHAT).update(blocked_at=timezone.now())
    process_update(bot, message("/start"))
    assert TelegramLink.objects.get(chat_id=CHAT).blocked_at is None
    assert tokens.preferences_url(taras) in telegram_client.sent[-1][1]


def test_disconnecting_keeps_subscriptions(bot, taras, telegram_client):
    news = List.objects.create(name={"en": "Newsletter"}, slug="newsletter", kind="campaign")
    consent = services.record_consent(taras, [news], "signup_form", "I agree")
    services.set_subscription(taras, news, "email", True, consent=consent)
    services.set_subscription(taras, news, "telegram", True, consent=consent)

    process_update(bot, callback("settings:stop_yes"))

    assert not TelegramLink.objects.filter(bot=bot, chat_id=CHAT).exists()
    assert "press /start" in telegram_client.sent[-1][1]
    # Subscriptions are untouched, so connecting again brings back what they chose.
    assert Subscription.objects.get(person=taras, list=news, channel="telegram").state == "on"
    assert Subscription.objects.get(person=taras, list=news, channel="email").state == "on"
    # The chat is now unknown: /start asks whether they signed up.
    process_update(bot, message("/start"))
    assert "already signed up" in telegram_client.sent[-1][1]


def test_after_disconnecting_the_bot_keeps_the_persons_language(bot, taras, telegram_client):
    make_command(bot)
    process_update(bot, callback("settings:stop_yes"))
    process_update(bot, message("/help"))
    assert "/shifts - Мої найближчі зміни" in telegram_client.sent[-1][1]  # still Ukrainian


def _data(buttons):
    return [b.get("callback_data") or b.get("url") for row in buttons for b in row]


def test_settings_opens_a_button_menu(bot, taras, telegram_client):
    process_update(bot, message("/settings"))
    _chat, html, buttons = telegram_client.sent[-1]
    assert "What would you like to change?" in html
    # https://post.example has a dot, so "Choose what I get" is a link button.
    assert _data(buttons) == [tokens.preferences_url(taras), "settings:language", "settings:stop"]


def test_on_localhost_choose_sends_the_link_in_the_message(bot, taras, telegram_client, settings):
    settings.PUBLIC_URL = "http://localhost:8000"
    process_update(bot, message("/settings"))
    assert _data(telegram_client.sent[-1][2])[0] == "settings:link"  # Telegram refuses localhost link buttons
    process_update(bot, callback("settings:link"))
    assert telegram_client.edits == [(CHAT, 7)]
    assert '<a href="http://127.0.0.1:8000/p/' in telegram_client.sent[-1][1]


def test_language_screen_has_back_and_saves_in_place(bot, taras, telegram_client):
    process_update(bot, callback("settings:language"))
    assert _data(telegram_client.sent[-1][2]) == ["lang:en", "lang:uk", "lang:fr", "settings:menu"]
    process_update(bot, callback("settings:menu"))
    assert "What would you like to change?" in telegram_client.sent[-1][1]
    process_update(bot, callback("lang:fr"))
    taras.refresh_from_db()
    assert taras.language.code == "fr" and "Saved. I will write to you in" in telegram_client.sent[-1][1]
    assert len(telegram_client.edits) == 3  # every screen in the same message


def test_the_language_confirmation_names_the_language_in_its_own_words(bot, taras, telegram_client, settings):
    from core.models import Language

    Language.objects.create(code="es", name="Español")  # Post Office ships no Spanish wording
    with mock.patch("commands.handler._", side_effect=lambda text: {
            "Saved. I will write to you in English.": "Збережено. Я писатиму вам українською."}.get(text, text)):
        process_update(bot, callback("lang:uk"))
        assert telegram_client.sent[-1][1] == "Збережено. Я писатиму вам українською."
        process_update(bot, callback("lang:es"))
        assert telegram_client.sent[-1][1] == "Saved. I will write to you in Español."


def test_disconnect_asks_first(bot, taras, telegram_client):
    process_update(bot, callback("settings:stop"))
    assert _data(telegram_client.sent[-1][2]) == ["settings:stop_yes", "settings:menu"]
    assert TelegramLink.objects.filter(chat_id=CHAT).exists()  # nothing happened yet
    process_update(bot, callback("settings:stop_yes"))
    assert not TelegramLink.objects.filter(chat_id=CHAT).exists()
    assert "press /start" in telegram_client.sent[-1][1] and telegram_client.sent[-1][2] is None
    # An old button pressed after disconnecting: the menu for a chat that is not connected.
    process_update(bot, callback("settings:stop_yes"))
    assert "not connected yet" in telegram_client.sent[-1][1]


def test_settings_in_an_unknown_chat_offers_only_the_language(bot, telegram_client):
    process_update(bot, message("/settings"))
    _chat, html, buttons = telegram_client.sent[-1]
    assert "Press /start" in html and _data(buttons) == ["settings:language"]


def test_a_screen_telegram_cannot_edit_is_sent_new(bot, taras, telegram_client):
    from channels.telegram import TelegramError

    with mock.patch.object(FakeTelegram, "edit", side_effect=TelegramError(400, "message to edit not found")):
        process_update(bot, callback("settings:menu"))
    assert "What would you like to change?" in telegram_client.sent[-1][1]


def test_the_only_built_ins_are_start_settings_and_help(bot, taras, telegram_client):
    process_update(bot, message("/help"))
    assert "/start" in telegram_client.sent[-1][1] and "/settings" in telegram_client.sent[-1][1]
    for old in ("/stop", "/language", "/preferences"):
        process_update(bot, message(old))
        assert "I do not know that one" in telegram_client.sent[-1][1]
    assert TelegramLink.objects.exists()


def test_links_in_replies_are_clickable(bot, taras, telegram_client):
    process_update(bot, callback("settings:link"))
    url = tokens.preferences_url(taras)
    assert f'<a href="{url}">{url}</a>' in telegram_client.sent[-1][1]


def test_localhost_links_are_sent_as_127_0_0_1_which_telegram_accepts(bot, taras, telegram_client, settings):
    settings.PUBLIC_URL = "http://localhost:8000"
    process_update(bot, callback("settings:link"))
    html = telegram_client.sent[-1][1]
    assert '<a href="http://127.0.0.1:8000/p/' in html and "localhost" not in html


def test_a_name_with_a_percent_sign_does_not_break_the_reply(bot, telegram_client):
    person = Person.objects.create(email="pct@example.com", first_name="100% Olena <b>")
    process_update(bot, message(f"/start {tokens.connect_token(person)}"))
    html = telegram_client.sent[-1][1]
    assert "100% Olena &lt;b&gt;" in html and '<a href="https://post.example/p/' in html


# --------------------------------------------------------------------------- passing commands on

def test_an_answer_is_sent_back_with_formatting(bot, taras, telegram_client):
    make_command(bot)
    with patch_http(return_value=answer()) as request:
        process_update(bot, message("/shifts saturday"))
    assert telegram_client.sent[-1][1] == "You are on <b>Saturday</b> at 9."
    log = CommandLog.objects.get()
    assert (log.command, log.target, log.result, log.text) == ("shifts", "http", "answered", "/shifts saturday")
    # The standard payload, with the address for more messages.
    sent = json.loads(request.call_args.kwargs["content"])
    assert sent == {
        "command": "shifts", "text": "/shifts saturday", "arguments": ["saturday"], "bot": "MapleGroveBot",
        "person": {"id": taras.public_id, "first_name": "Taras", "language": "uk", "telegram_id": CHAT},
        "messages_url": f"https://post.example/api/v1/commands/{log.public_id}/messages?token={log.token}",
    }
    assert request.call_args.kwargs["timeout"] == 10


def test_a_target_that_does_not_answer_in_10_seconds_gets_the_fallback_reply(bot, taras, telegram_client):
    make_command(bot)
    BotText.objects.create(bot=bot, language="uk", no_answer="Зараз не працює. Спробуйте пізніше.")
    with patch_http(side_effect=httpx.ReadTimeout("timed out")):
        process_update(bot, message("/shifts"))
    assert telegram_client.sent[-1][1] == "Зараз не працює. Спробуйте пізніше."
    log = CommandLog.objects.get()
    assert log.result == "no_answer" and log.target == "http"


def test_a_connection_error_or_a_bad_status_is_logged_as_error(bot, taras, telegram_client):
    make_command(bot)
    with patch_http(side_effect=httpx.ConnectError("refused")):
        process_update(bot, message("/shifts"))
    with patch_http(return_value=answer(status=500)):
        process_update(bot, message("/shifts"))
    assert list(CommandLog.objects.values_list("result", flat=True)) == ["error", "error"]
    # No Ukrainian text saved for this bot: the built-in wording is used.
    assert all("try again later" in html for _c, html, _b in telegram_client.sent)


def test_an_unknown_command_gets_the_unknown_text_and_a_log_row(bot, taras, telegram_client):
    make_command(bot, name="off", enabled=False)
    BotText.objects.create(bot=bot, language="uk", unknown_command="Я не знаю такої команди.")
    with patch_http() as request:
        process_update(bot, message("/menu"))
        process_update(bot, message("/off"))
    assert not request.called
    assert [html for _c, html, _b in telegram_client.sent] == ["Я не знаю такої команди."] * 2
    assert list(CommandLog.objects.values_list("command", "result", "target")) == [("off", "unknown", ""), ("menu", "unknown", "")]


def test_an_unknown_chat_gets_the_unknown_text_in_the_default_language(bot, telegram_client):
    BotText.objects.create(bot=bot, language="en", unknown_command="No such command here.")
    process_update(bot, message("/menu"))
    assert telegram_client.sent[-1][1] == "No such command here."
    assert CommandLog.objects.get().person is None


def test_a_connected_only_command_asks_an_unknown_chat_to_press_start(bot, telegram_client):
    make_command(bot)  # connected_only is on by default
    with patch_http() as request:
        process_update(bot, message("/shifts"))
    assert not request.called
    assert "/start" in telegram_client.sent[-1][1]
    assert CommandLog.objects.get().command == "shifts"
    # With the switch off, the same chat is passed through.
    Command.objects.update(connected_only=False)
    with patch_http(return_value=answer({"reply": "Open 9 to 5"})) as request:
        process_update(bot, message("/shifts"))
    assert request.called and telegram_client.sent[-1][1] == "Open 9 to 5"


def test_no_reply_and_empty_answers_send_nothing(bot, taras, telegram_client):
    make_command(bot, reply="none")
    with patch_http(return_value=answer({"reply": "ignored"})):
        process_update(bot, message("/shifts"))
    Command.objects.update(reply="answer")
    with patch_http(return_value=answer(text="")):
        process_update(bot, message("/shifts"))
    with patch_http(return_value=answer({"other": "field"})):
        process_update(bot, message("/shifts"))
    assert telegram_client.sent == []
    # No reply wanted: answered. An answer with nothing in it: logged as nothing to send.
    assert list(CommandLog.objects.order_by("id").values_list("result", flat=True)) == ["answered", "silent", "silent"]


def test_reply_field_paths(bot):
    assert forward.extract_reply('{"data": {"message": "Hi"}}', "data.message") == ("Hi", "")
    assert forward.extract_reply('{"items": [{"t": 3}]}', "items.0.t") == ("3", "")
    assert forward.extract_reply('[{"reply": "From n8n"}]', "reply") == ("From n8n", "")  # a list of items
    text, note = forward.extract_reply('{"other": 1}', "reply")
    assert text == "" and '"reply"' in note


def test_any_kind_of_answer_can_be_the_reply(bot):
    # Plain text, with or without a reply field set.
    assert forward.extract_reply("plain words", "") == ("plain words", "")
    assert forward.extract_reply("plain words", "reply") == ("plain words", "")
    # HTML is reduced to its text.
    page = "<html><head><style>p{}</style></head><body><p>Open <b>9</b> to 5</p><p>Mon&ndash;Fri</p></body></html>"
    assert forward.extract_reply(page, "", "text/html; charset=utf-8")[0] == "Open 9 to 5\nMon–Fri"
    # JSON without a reply field set: a bare value, a common field, else the JSON itself.
    assert forward.extract_reply('"Just a string"', "") == ("Just a string", "")
    assert forward.extract_reply("42", "") == ("42", "")
    assert forward.extract_reply('{"output": "From an agent", "id": 7}', "") == ("From an agent", "")
    assert forward.extract_reply('[{"text": "First item"}]', "") == ("First item", "")
    assert forward.extract_reply('{"id": 7}', "") == ('{"id": 7}', "")
    assert forward.extract_reply("   ", "")[0] == ""


def test_a_plain_text_answer_reaches_the_person(bot, taras, telegram_client):
    make_command(bot, reply_path="reply")
    with patch_http(return_value=answer(text="Hello from n8n")):
        process_update(bot, message("/shifts"))
    assert telegram_client.sent[-1][1] == "Hello from n8n"


def test_placeholders_are_url_encoded_in_the_address_and_json_escaped_in_the_body(bot, taras, telegram_client):
    make_command(bot, name="feedback", method="POST",
                 url="https://hooks.maplegrove.example/f?who={{person.first_name}}&q={{arguments}}&c={{command}}",
                 body='{"from": "{{ person.first_name }}", "message": "{{arguments}}", "id": {{person.telegram_id}}}')
    text = '/feedback more "parking" & café\\please'
    with patch_http(return_value=answer({"reply": "ok"})) as request:
        process_update(bot, message(text))
    method, url = request.call_args.args
    assert method == "POST"
    assert url == ("https://hooks.maplegrove.example/f?who=Taras&q=more%20%22parking%22%20%26%20caf%C3%A9%5Cplease&c=feedback")
    body = json.loads(request.call_args.kwargs["content"])  # still valid JSON
    assert body == {"from": "Taras", "message": 'more "parking" & café\\please', "id": CHAT}


def test_get_and_delete_send_no_body(bot, taras):
    command = make_command(bot, method="GET", reply_path="",
                           url="https://hooks.maplegrove.example/hours?lang={{person.language}}")
    with patch_http(return_value=answer(text="Open 9 to 5")) as request:
        result = forward.send(command, forward.build_values("shifts", "/shifts", person=taras, bot=bot, chat_id=CHAT))
    assert request.call_args.args == ("GET", "https://hooks.maplegrove.example/hours?lang=uk")
    assert request.call_args.kwargs["content"] is None
    assert result.ok and result.reply_text == "Open 9 to 5"  # no reply field: the whole answer


def test_header_values_are_stored_encrypted_and_never_logged(bot, taras, telegram_client, caplog):
    owner = TeamMember.objects.create_user("owner@example.com", "long password", role="owner")
    client = Client()
    client.force_login(owner)
    response = client.post("/commands/save/", {
        "bot": bot.public_id, "name": "feedback", "method": "POST", "url": "https://hooks.maplegrove.example/feedback",
        "header_name": ["Content-Type", "Authorization"], "header_value": ["application/json", SECRET], "header_orig": ["", ""],
        "body": '{"m": "{{arguments}}"}', "reply_path": "reply", "reply": "answer", "connected_only": "on", "enabled": "on",
        "desc_en": "Tell us something",
    })
    assert response.status_code == 302
    command = Command.objects.get(name="feedback")
    stored = json.dumps(command.headers)
    assert SECRET not in stored and "application/json" not in stored
    assert all(h["value"].startswith("fernet:") for h in command.headers)
    assert decrypt(command.headers[1]["value"]) == SECRET

    # Shown masked after saving: neither the page nor the preview repeats the value.
    page = client.get(f"/commands/?bot={bot.public_id}&cmd={command.public_id}")
    assert page.status_code == 200 and SECRET not in page.content.decode()
    assert "Authorization: ••••••••" in page.content.decode()

    # Saving again without retyping keeps the stored value.
    client.post("/commands/save/", {
        "bot": bot.public_id, "id": command.public_id, "name": "feedback", "method": "POST",
        "url": "https://hooks.maplegrove.example/feedback", "header_name": ["Content-Type", "Authorization"],
        "header_value": ["", ""], "header_orig": ["0", "1"], "body": '{"m": "{{arguments}}"}', "enabled": "on",
    })
    command.refresh_from_db()
    assert decrypt(command.headers[1]["value"]) == SECRET

    # The request carries the real value; nothing written to the logs does.
    with caplog.at_level(logging.DEBUG):
        with patch_http(return_value=answer({"reply": "Thanks"})) as request:
            process_update(bot, message("/feedback hello"))
        with patch_http(side_effect=httpx.ConnectError(f"failed with {SECRET}")):
            process_update(bot, message("/feedback hello"))
    assert request.call_args.kwargs["headers"] == {"Content-Type": "application/json", "Authorization": SECRET}
    assert SECRET not in caplog.text
    for log in CommandLog.objects.all():
        assert SECRET not in json.dumps([log.text, log.command, log.target, log.result])
    activity = client.get(f"/commands/?bot={bot.public_id}").content.decode()
    assert SECRET not in activity


def test_a_loopback_address_is_refused_unless_private_targets_are_allowed(bot, taras, telegram_client, settings):
    settings.ALLOW_PRIVATE_TARGETS = False
    for url in ("http://127.0.0.1:8000/hook", "http://localhost/hook", "http://[::1]/hook", "http://169.254.169.254/latest"):
        with pytest.raises(forward.TargetRefused):
            forward.check_address(url)
    with pytest.raises(forward.TargetRefused):
        forward.check_address("ftp://example.org/x")
    # A public name that resolves to a loopback address is refused too: every address is checked.
    resolved = [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("127.0.0.1", 443))]
    with mock.patch("commands.forward.socket.getaddrinfo", return_value=resolved):
        with pytest.raises(forward.TargetRefused):
            forward.check_address("https://sneaky.example/hook")
    with mock.patch("commands.forward.socket.getaddrinfo", return_value=resolved[:1]):
        forward.check_address("https://fine.example/hook")

    make_command(bot, url="http://127.0.0.1:8000/hook")
    with patch_http(return_value=answer()) as request:
        process_update(bot, message("/shifts"))
        assert not request.called
        assert CommandLog.objects.get().result == "error"
        assert "try again later" in telegram_client.sent[-1][1]

        settings.ALLOW_PRIVATE_TARGETS = True
        forward.check_address("http://127.0.0.1:8000/hook")
        process_update(bot, message("/shifts"))
        assert request.called


# --------------------------------------------------------------------------- messages to the command's chat

@pytest.fixture
def log(bot, taras):
    return CommandLog.objects.create(bot=bot, person=taras, chat_id=CHAT, text="/shifts", command="shifts", target="http")


MENU = {"text": "Which *shifts*?", "callback_url": "https://hooks.maplegrove.example/pressed", "context": {"run": "r_81"},
        "buttons": [[{"label": "Mine", "value": "mine"}, {"label": "All", "value": "all"}],
                    [{"label": "Calendar", "url": "https://maplegrove.example/calendar"}]]}


def test_a_message_with_buttons_reaches_the_chat(log, telegram_client):
    message, created = conversation.post_message(log, MENU)
    assert created and message.telegram_message_id == 1
    chat, html, keyboard = telegram_client.sent[-1]
    assert (chat, html) == (CHAT, "Which <b>shifts</b>?")
    assert keyboard == [[{"text": "Mine", "callback_data": f"m:{message.pk}:0"}, {"text": "All", "callback_data": f"m:{message.pk}:1"}],
                        [{"text": "Calendar", "url": "https://maplegrove.example/calendar"}]]


def test_plain_text_needs_no_buttons_or_callback(log, telegram_client):
    message, _created = conversation.post_message(log, {"text": "Your shift moved to Sunday."})
    assert telegram_client.sent[-1] == (CHAT, "Your shift moved to Sunday.", None)
    conversation.post_message(log, {"text": "And one more."})  # as many as it likes while the conversation is open
    assert len(telegram_client.sent) == 2


@pytest.mark.parametrize("data, words", [
    ({}, "text is required"),
    ({"text": "Hi", "buttons": [{"label": "Mine", "value": "mine"}]}, "need a callback_url"),
    ({"text": "Hi", "buttons": [{"label": "Mine"}], "callback_url": "https://x.example/p"}, "either a value or a url"),
    ({"text": "Hi", "buttons": [{"label": "", "value": "v"}], "callback_url": "https://x.example/p"}, "label"),
    ({"text": "Hi", "buttons": [{"label": "Go", "url": "javascript:alert(1)"}]}, "http, https or tg"),
    ({"text": "Hi", "buttons": [[{"label": str(i), "value": str(i)} for i in range(9)]], "callback_url": "https://x.example/p"}, "At most"),
    ({"text": "Hi", "buttons": "nope"}, "must be a list"),
    ({"text": "Hi", "keep_buttons": "yes"}, "true or false"),
])
def test_a_bad_request_is_refused_before_anything_is_sent(log, telegram_client, data, words):
    with pytest.raises(conversation.ConversationError) as refused:
        conversation.post_message(log, data)
    assert words in refused.value.message and telegram_client.sent == []
    assert not log.bot_messages.exists()


def test_a_private_callback_address_is_refused(log, telegram_client, settings):
    settings.ALLOW_PRIVATE_TARGETS = False
    with pytest.raises(conversation.ConversationError) as refused:
        conversation.post_message(log, {**MENU, "callback_url": "http://127.0.0.1:5678/pressed"})
    assert "callback_url" in refused.value.message


def test_the_conversation_closes_after_24_quiet_hours(log, telegram_client):
    CommandLog.objects.filter(pk=log.pk).update(last_activity_at=timezone.now() - timedelta(hours=25))
    log.refresh_from_db()
    with pytest.raises(conversation.ConversationError) as refused:
        conversation.post_message(log, {"text": "Too late"})
    assert refused.value.status == 409 and telegram_client.sent == []


def test_edit_puts_a_message_in_place_of_an_earlier_one(log, telegram_client):
    first, _created = conversation.post_message(log, MENU)
    again, created = conversation.post_message(log, {"text": "All shifts:", "buttons": [{"label": "Back", "value": "back"}],
                                                     "callback_url": MENU["callback_url"], "edit": first.public_id})
    assert not created and again.pk == first.pk
    assert telegram_client.edits == [(CHAT, 1)]
    assert telegram_client.sent[-1] == (CHAT, "All shifts:", [[{"text": "Back", "callback_data": f"m:{first.pk}:0"}]])
    with pytest.raises(conversation.ConversationError):
        conversation.post_message(log, {"text": "x", "edit": "tgm_999"})


def test_a_blocked_bot_is_marked_and_reported(log, telegram_client):
    from channels.telegram import TelegramError

    telegram_client.fail_with = TelegramError(403, "Forbidden: bot was blocked by the user")
    with pytest.raises(conversation.ConversationError) as refused:
        conversation.post_message(log, {"text": "Hi"})
    assert refused.value.status == 410 and not log.bot_messages.exists()
    assert TelegramLink.objects.get(chat_id=CHAT).blocked_at is not None


def _press(message, n=0):
    return callback(f"m:{message.pk}:{n}", message_id=message.telegram_message_id)


def test_a_press_is_posted_signed_and_its_answer_sent(log, telegram_client):
    message, _created = conversation.post_message(log, MENU)
    with mock.patch("commands.conversation.httpx.post", return_value=answer({"reply": "Your shifts: *Sat* 9am"})) as post:
        process_update(bot=log.bot, update=_press(message, 1))
    url = post.call_args.args[0]
    body = post.call_args.kwargs["content"]
    assert url == MENU["callback_url"]
    assert post.call_args.kwargs["headers"]["X-PostOffice-Signature"] == conversation.sign(log.token, body)
    sent = json.loads(body)
    assert {k: sent[k] for k in ("type", "message", "value", "label", "context", "command")} == {
        "type": "button", "message": message.public_id, "value": "all", "label": "All", "context": {"run": "r_81"},
        "command": "shifts"}
    assert sent["person"]["telegram_id"] == CHAT and sent["messages_url"] == conversation.messages_url(log)
    assert telegram_client.removed == [(CHAT, 1)]  # the buttons go once one is pressed
    assert telegram_client.sent[-1][1] == "Your shifts: <b>Sat</b> 9am"
    message.refresh_from_db()
    log.refresh_from_db()
    assert message.pressed_at is not None and log.last_activity_at >= message.pressed_at  # the window starts again


def test_a_button_counts_once_unless_kept(log, telegram_client):
    message, _created = conversation.post_message(log, MENU)
    kept, _created = conversation.post_message(log, {**MENU, "keep_buttons": True})
    with mock.patch("commands.conversation.httpx.post", return_value=answer(text="")) as post:
        process_update(log.bot, _press(message))
        process_update(log.bot, _press(message))
        process_update(log.bot, _press(kept))
        process_update(log.bot, _press(kept, 1))
    assert post.call_count == 3
    assert telegram_client.removed == [(CHAT, 1)]  # kept buttons stay


def test_a_press_that_cannot_be_delivered_gets_the_no_answer_text(log, telegram_client):
    message, _created = conversation.post_message(log, MENU)
    with mock.patch("commands.conversation.httpx.post", side_effect=httpx.ConnectError("down")):
        process_update(log.bot, _press(message))
    assert "not working right now" in telegram_client.sent[-1][1]


def test_a_press_from_another_chat_or_an_unknown_button_does_nothing(log, telegram_client):
    message, _created = conversation.post_message(log, MENU)
    with mock.patch("commands.conversation.httpx.post") as post:
        process_update(log.bot, callback(f"m:{message.pk}:0", chat_id=999))
        process_update(log.bot, callback(f"m:{message.pk}:7"))
        process_update(log.bot, callback("m:nonsense"))
    assert not post.called


def test_each_chat_is_limited_to_20_commands_per_minute(bot, taras, telegram_client):
    for _ in range(RATE_LIMIT + 5):
        process_update(bot, message("/help"))
    assert CommandLog.objects.count() == RATE_LIMIT == 20
    assert len(telegram_client.sent) == RATE_LIMIT + 1  # twenty answers and one "please wait"
    # Another chat is not affected.
    process_update(bot, message("/help", chat_id=999))
    assert CommandLog.objects.filter(chat_id=999).count() == 1


def test_a_blocked_bot_marks_the_link(bot, taras, telegram_client):
    telegram_client.fail_with = TelegramError(403, "Forbidden: bot was blocked by the user")
    process_update(bot, message("/help"))
    assert TelegramLink.objects.get(chat_id=CHAT).blocked_at is not None
    assert CommandLog.objects.get().result == "error"


# --------------------------------------------------------------------------- the bot's menu

def test_sync_bot_menu_sets_commands_once_per_language(bot, telegram_client):
    make_command(bot)
    make_command(bot, name="hidden", enabled=False)
    sync_bot_menu(bot)
    assert [code for code, _commands in telegram_client.menus] == [None, "uk", "fr"]  # the default has no code
    by_code = dict(telegram_client.menus)
    assert [c["command"] for c in by_code["uk"]] == ["start", "settings", "help", "shifts"]
    assert {"command": "shifts", "description": "Мої найближчі зміни"} in by_code["uk"]
    assert {"command": "shifts", "description": "My upcoming shifts"} in by_code[None]
    assert {"command": "shifts", "description": "My upcoming shifts"} in by_code["fr"]  # falls back to the default


def test_sync_bot_menu_clears_menus_that_would_hide_it(bot, telegram_client):
    sync_bot_menu(bot)
    for scope in ("all_private_chats", "all_group_chats", "all_chat_administrators"):
        assert [code for s, code in telegram_client.cleared if s == scope] == [None, "uk", "fr"]


# --------------------------------------------------------------------------- the Commands screen

@pytest.fixture
def owner_client(bot):
    owner = TeamMember.objects.create_user("owner@example.com", "long password", role="owner", name="Olena Owner")
    client = Client()
    client.force_login(owner)
    return client


def test_a_viewer_and_an_editor_cannot_open_commands(bot):
    TeamMember.objects.create_user("owner@example.com", "long password", role="owner")
    command = make_command(bot)
    for role in ("viewer", "editor"):
        member = TeamMember.objects.create_user(f"{role}@example.com", "long password", role=role)
        client = Client()
        client.force_login(member)
        assert client.get("/commands/").status_code == 403
        assert client.post("/commands/save/", {"bot": bot.public_id, "name": "x", "url": "https://x.example"}).status_code == 403
        assert client.post(f"/commands/{command.public_id}/delete/").status_code == 403
        assert client.post("/commands/test/", {"bot": bot.public_id}).status_code == 403
    assert Command.objects.count() == 1
    assert Client().get("/commands/").status_code == 302  # signed out: to the sign-in page


def test_the_screen_without_a_bot_points_to_channels():
    TeamMember.objects.create_user("owner@example.com", "long password", role="owner")
    client = Client()
    client.force_login(TeamMember.objects.get())
    page = client.get("/commands/")
    assert page.status_code == 200 and "/channels/" in page.content.decode()


def test_creating_editing_and_deleting_a_command_updates_the_menu(bot, owner_client, telegram_client):
    page = owner_client.get(f"/commands/?bot={bot.public_id}&new=1")
    assert page.status_code == 200 and "messages_url" in page.content.decode()  # the standard body is suggested
    data = {"bot": bot.public_id, "name": "/Hours", "method": "GET", "url": "https://hooks.maplegrove.example/hours",
            "desc_en": "Opening hours", "desc_uk": "Години роботи", "reply": "answer", "enabled": "on", "body": "ignored for GET"}
    response = owner_client.post("/commands/save/", data)
    command = Command.objects.get()
    assert response.status_code == 302 and command.public_id in response["Location"]
    assert (command.name, command.method, command.body, command.connected_only, command.enabled) == ("hours", "GET", "", False, True)
    assert command.descriptions == {"en": "Opening hours", "uk": "Години роботи"}
    assert len(telegram_client.menus) == 3 and "hours" in [c["command"] for c in telegram_client.menus[0][1]]

    page = owner_client.get(f"/commands/?bot={bot.public_id}").content.decode()
    assert "/hours" in page and "Opening hours" in page and "Always on" in page
    assert command.target == "http" and "GET hooks.maplegrove.example/hours" in page  # a web address, as it was saved

    owner_client.post(f"/commands/{command.public_id}/toggle/", {})
    assert Command.objects.get().enabled is False
    assert "hours" not in [c["command"] for c in telegram_client.menus[-1][1]]

    owner_client.post(f"/commands/{command.public_id}/delete/")
    assert not Command.objects.exists()


def test_command_names_are_checked(bot, owner_client):
    make_command(bot)
    base = {"bot": bot.public_id, "method": "POST", "url": "https://hooks.maplegrove.example/x"}
    for name in ("help", "start", "shifts", "Has Space", "x" * 33, "naïve", ""):
        response = owner_client.post("/commands/save/", {**base, "name": name})
        assert response.status_code == 422, name
    assert owner_client.post("/commands/save/", {**base, "name": "ok_1", "url": "hooks.example"}).status_code == 422
    assert Command.objects.count() == 1
    assert owner_client.post("/commands/save/", {**base, "name": "a" * 32}).status_code == 302


def test_a_telegram_error_does_not_fail_the_save(bot, owner_client, telegram_client):
    telegram_client.fail_with = TelegramError(401, "Unauthorized")
    response = owner_client.post("/commands/save/", {"bot": bot.public_id, "name": "hours", "method": "GET",
                                                     "url": "https://hooks.maplegrove.example/hours"}, follow=True)
    assert Command.objects.filter(name="hours").exists()
    assert "could not be updated" in response.content.decode()


def test_the_bots_own_texts_are_saved_per_language(bot, owner_client):
    owner_client.post("/commands/texts/", {"bot": bot.public_id, "unknown_en": "No idea.", "no_answer_uk": "Не працює."})
    assert BotText.objects.get(bot=bot, language="en").unknown_command == "No idea."
    assert BotText.objects.get(bot=bot, language="uk").no_answer == "Не працює."
    assert BotText.objects.get(bot=bot, language="fr").unknown_command == ""


def test_the_live_preview_shows_the_exact_request(bot, owner_client):
    response = owner_client.post("/commands/preview/", {
        "bot": bot.public_id, "name": "feedback", "method": "POST",
        "url": "https://hooks.maplegrove.example/feedback?from={{person.first_name}}&q={{arguments}}",
        "header_name": ["Authorization"], "header_value": ["Bearer typed-just-now"], "header_orig": [""],
        "body": '{"message": "{{arguments}}", "lang": "{{person.language}}"}', "reply_path": "data.message",
    })
    text = response.content.decode()
    assert "POST https://hooks.maplegrove.example/feedback?from=Taras&amp;q=more%20parking%20please" in text
    assert "&quot;message&quot;: &quot;more parking please&quot;, &quot;lang&quot;: &quot;uk&quot;" in text
    assert "Authorization: Bearer typed-just-now" in text
    assert not Command.objects.exists()  # a preview saves nothing


def test_send_a_test_fires_the_request_as_the_signed_in_member(bot, owner_client, telegram_client):
    data = {"bot": bot.public_id, "name": "feedback", "method": "POST", "url": "https://hooks.maplegrove.example/feedback",
            "body": '{"from": "{{person.first_name}}", "text": "{{text}}"}', "reply_path": "reply", "reply": "answer"}
    with patch_http(return_value=answer({"reply": "Thanks, *Olena*."})) as request:
        response = owner_client.post("/commands/test/", data)
    assert json.loads(request.call_args.kwargs["content"]) == {"from": "Olena", "text": "/feedback test"}
    assert "Thanks, <b>Olena</b>." in response.content.decode()
    with patch_http(side_effect=httpx.ReadTimeout("slow")):
        response = owner_client.post("/commands/test/", data)
    assert "No answer" in response.content.decode()
    assert telegram_client.sent == [] and not CommandLog.objects.exists() and not Command.objects.exists()
