"""Handling Telegram updates (spec section 12).

Two functions other areas call:

    process_update(bot, update)   every update from polling and from the webhook route
    sync_bot_menu(bot)            after any change to commands: setMyCommands per language

Post Office is a plain proxy here: built-in commands are answered directly,
everything else is passed to the command's target. A web address answers and
the answer is sent back; a Switchboard workflow is started and answers through
its own steps (and may wait for a button or a typed answer: switchboard/waits.py).
"""
import logging
import time
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from channels import telegram
from channels.models import TelegramLink
from content.render import telegram_html
from core.models import Language
from people import tokens

from switchboard import hooks, waits

from . import builtin, connect, conversation, forward
from .models import Command, CommandLog

logger = logging.getLogger(__name__)

RATE_LIMIT = 20  # commands per chat per minute
RATE_WINDOW_SECONDS = 60
LATE_REPLY_WINDOW = timedelta(hours=24)

# Menus Telegram shows instead of the default one when they are set (by BotFather
# or another tool). Post Office keeps the bot's menu, so it clears them.
OVERRIDING_MENU_SCOPES = ("all_private_chats", "all_group_chats", "all_chat_administrators")


# --------------------------------------------------------------------------- public

def process_update(bot, update: dict) -> None:
    """Handle one Telegram update for this bot. Never raises for a bad update."""
    try:
        if update.get("callback_query"):
            _handle_callback(bot, update["callback_query"])
        elif update.get("message"):
            _handle_message(bot, update["message"])
    except telegram.TelegramError as exc:
        logger.warning("Telegram refused an answer for bot %s: %s", bot.pk, exc)


def sync_bot_menu(bot) -> None:
    """Make the bot's menu in Telegram match: built-ins plus enabled commands.

    Calls setMyCommands once per organization language, with descriptions in
    that language. The default language is sent without a language code, so it
    is also what people with any other Telegram language see. Menus set for
    private chats, groups or admins would hide this one, so they are cleared.
    Raises channels.telegram.TelegramError when Telegram refuses.
    """
    client = telegram.TelegramClient(bot)
    default_code = Language.default_code()
    codes = Language.codes() or [default_code]
    language_codes = [None] + [code.split("-")[0].lower() for code in codes if code != default_code]
    for scope in OVERRIDING_MENU_SCOPES:
        for language_code in language_codes:
            client.delete_my_commands(scope={"type": scope}, language_code=language_code)
    for code in codes:
        with translation.override(code):
            commands = [
                {"command": name, "description": (description or f"/{name}")[:256]}
                for name, description in builtin.menu(bot, code)
            ]
        client.set_my_commands(commands, language_code=None if code == default_code else code.split("-")[0].lower())


# --------------------------------------------------------------------------- messages

def allow(bot, chat_id):
    """Count one command for this chat. Returns (allowed, count_this_minute)."""
    key = f"cmdrate:{bot.pk}:{chat_id}"
    cache.add(key, 0, RATE_WINDOW_SECONDS)
    try:
        count = cache.incr(key)
    except ValueError:  # the window ended between the two calls
        cache.set(key, 1, RATE_WINDOW_SECONDS)
        count = 1
    return count <= RATE_LIMIT, count


def _handle_message(bot, message):
    text = message.get("text") or ""
    chat_id = (message.get("chat") or {}).get("id")
    if chat_id is None:
        return
    if not text.startswith("/"):
        # Plain text is ignored, unless the bot asked for it: an email address, or a workflow's question.
        _handle_text(bot, chat_id, text)
        return
    head = text.split(None, 1)[0]
    if "@" in head and bot.username and head.split("@", 1)[1].lower() != bot.username.lower():
        return  # addressed to another bot in a group chat
    name, arguments, _argument_list = forward.split_arguments(text)
    if not name:
        return
    connect.stop_waiting(bot, chat_id)  # any command ends a wait for an email address
    waits.supersede_questions(bot, chat_id)  # and a workflow's wait for a typed answer

    link = TelegramLink.objects.filter(bot=bot, chat_id=chat_id).select_related("person", "person__language").first()
    person = link.person if link else None
    code = builtin.chat_language(bot, chat_id, person)

    allowed, count = allow(bot, chat_id)
    if not allowed:
        if count == RATE_LIMIT + 1:  # say so once, then stay quiet until the minute is over
            with translation.override(code):
                _send(bot, chat_id, builtin.esc(_("That is a lot of commands. Please wait a minute and try again.")), link)
        return

    started = time.monotonic()
    log = CommandLog.objects.create(bot=bot, person=person, chat_id=chat_id, text=text[:4096], command=name[:64])
    result, target = "answered", ""
    try:
        with translation.override(code):
            result, target = _answer(bot, chat_id, person, link, code, name, text, arguments, message, log)
    except telegram.TelegramError as exc:
        logger.warning("Could not answer /%s in chat %s: %s", name, chat_id, exc.for_staff())
        result = "error"
    except Exception:
        logger.exception("Command /%s failed", name)
        result = "error"
    log.result = result
    log.target = target or log.target
    log.duration_ms = int((time.monotonic() - started) * 1000)
    log.save(update_fields=["result", "target", "duration_ms", "updated_at"])


def _answer(bot, chat_id, person, link, code, name, text, arguments, message, log):
    """Answer one command. Returns (result, target) for the log."""
    if builtin.is_built_in(name):
        log.target = "built_in"
        reply = builtin.answer(name, bot=bot, chat_id=chat_id, person=person, link=link, arguments=arguments,
                               sender=message.get("from") or {})
        if name == "start":
            link = TelegramLink.objects.filter(bot=bot, chat_id=chat_id).first()
            if link is not None and log.person_id != link.person_id:
                log.person = link.person
                log.save(update_fields=["person", "updated_at"])
        _send(bot, chat_id, reply.html, link, buttons=reply.buttons)
        return "answered", "built_in"

    command = Command.objects.filter(bot=bot, name=name, enabled=True).first()
    if command is None:
        _send(bot, chat_id, builtin.esc(builtin.bot_text(bot, "unknown_command", code)), link)
        return "unknown", ""

    if command.connected_only and person is None:
        log.target = "built_in"
        _send(bot, chat_id, builtin.esc(_("This one is for people who are connected. Press /start to connect, then try again.")), link)
        return "answered", "built_in"

    log.target = command.target
    values = forward.build_values(name, text, person=person, bot=bot, chat_id=chat_id, log=log, language=code,
                                  first_name=(message.get("from") or {}).get("first_name", ""))
    outcome = forward.forward(command, values, person=person, log=log)
    if not outcome.ok:
        if outcome.detail:
            logger.info("Command /%s was not handled: %s", name, outcome.detail)
        _send(bot, chat_id, builtin.esc(builtin.bot_text(bot, "no_answer", code)), link)
        return outcome.outcome, command.target
    if command.target == "switchboard":
        return "answered", command.target  # the workflow started; it replies through its own steps
    if command.reply == "answer":
        if not outcome.reply_text:
            logger.info("Command /%s answered with nothing to send: %s", name, outcome.detail)
            return "silent", command.target
        _send(bot, chat_id, telegram_html(outcome.reply_text), link)
    return "answered", command.target


def _handle_text(bot, chat_id, text):
    """Plain text: answered only while the bot waits for it.

    After /start, Yes, in a chat that is not connected, it is the email address the bot asked for; that
    comes first. Otherwise it is the answer to the newest open question a workflow asked in this chat
    ("Ask a question and wait for the answer"). Anything else is ignored.
    """
    if connect.is_waiting(bot, chat_id) and not TelegramLink.objects.filter(bot=bot, chat_id=chat_id).exists():
        allowed, _count = allow(bot, chat_id)
        if not allowed:
            return
        with translation.override(builtin.chat_language(bot, chat_id)):
            _send(bot, chat_id, connect.answer_address(bot, chat_id, text.strip()[:320]))
        return
    if text.strip():
        waits.answer_text(bot, chat_id, text.strip())


# --------------------------------------------------------------------------- buttons

def _handle_callback(bot, callback):
    data = callback.get("data") or ""
    chat_id = ((callback.get("message") or {}).get("chat") or {}).get("id")
    client = telegram.TelegramClient(bot)
    if chat_id is not None and data in (connect.YES, connect.NO):
        _handle_signed_up_button(bot, client, callback, chat_id, data)
        return
    if chat_id is not None and data.startswith(conversation.CALLBACK_PREFIX):
        conversation.handle_press(bot, callback, chat_id, data)  # a button a command's target sent
        return
    if chat_id is not None and data.startswith(builtin.SETTINGS):
        _handle_settings_button(bot, client, callback, chat_id, data[len(builtin.SETTINGS):])
        return
    if chat_id is None or not data.startswith("lang:"):
        _quietly(client.answer_callback, callback.get("id"))
        return
    language = Language.objects.filter(code=data[5:]).first()
    if language is None:
        _quietly(client.answer_callback, callback.get("id"))
        return
    link = TelegramLink.objects.filter(bot=bot, chat_id=chat_id).select_related("person").first()
    if link is not None:
        person = link.person
        if person.language_id != language.pk:
            person.language = language
            person.save(update_fields=["language", "updated_at"])
    else:
        builtin.remember_chat_language(bot, chat_id, language.code)
    with translation.override(language.code):
        if language.code.split("-")[0] in settings.SHIPPED_TRANSLATIONS:
            # Written in the language just chosen, so each translation names its own language,
            # in the form its grammar needs ("українською", "en français").
            # Translators: say "in <the language of this translation>".
            saved = _("Saved. I will write to you in English.")
        else:  # no translation of Post Office's own wording: name it
            saved = _("Saved. I will write to you in %(language)s.") % {"language": language.name}
    _quietly(client.answer_callback, callback.get("id"), saved)
    _show(bot, chat_id, (callback.get("message") or {}).get("message_id"), builtin.Reply(builtin.esc(saved)), link)


def _handle_settings_button(bot, client, callback, chat_id, screen):
    """A button in the /settings menu: show the screen it leads to in the same message."""
    _quietly(client.answer_callback, callback.get("id"))
    link = TelegramLink.objects.filter(bot=bot, chat_id=chat_id).select_related("person", "person__language").first()
    person = link.person if link else None
    with translation.override(builtin.chat_language(bot, chat_id, person)):
        reply = builtin.settings_screen(screen, bot=bot, chat_id=chat_id, person=person, link=link)
    if screen == "stop_yes":
        link = None  # deleted
    _show(bot, chat_id, (callback.get("message") or {}).get("message_id"), reply, link)


def _show(bot, chat_id, message_id, reply, link=None):
    """Put a reply in place of the message a button was pressed on; send it new when that is not possible."""
    if message_id is not None:
        try:
            telegram.TelegramClient(bot).edit(chat_id, message_id, reply.html, reply.buttons)
            return
        except telegram.TelegramError as exc:
            if "not modified" in exc.description.lower():
                return  # the same screen again (Back pressed twice)
    _send(bot, chat_id, reply.html, link, buttons=reply.buttons)


def _handle_signed_up_button(bot, client, callback, chat_id, data):
    """Yes or No under "Have you already signed up?". The buttons go away once one is pressed."""
    _quietly(client.answer_callback, callback.get("id"))
    message_id = (callback.get("message") or {}).get("message_id")
    if message_id is not None:
        _quietly(client.remove_buttons, chat_id, message_id)
    link = TelegramLink.objects.filter(bot=bot, chat_id=chat_id).select_related("person", "person__language").first()
    person = link.person if link else None
    with translation.override(builtin.chat_language(bot, chat_id, person)):
        if person is not None:
            html_text = builtin.say(_("You are already connected. Choose what you get here: %(url)s"),
                                    tokens.preferences_url(person))
        else:
            html_text = connect.answer_button(bot, chat_id, data)
    _send(bot, chat_id, html_text, link)


def _quietly(call, *args):
    try:
        call(*args)
    except telegram.TelegramError:
        pass


# --------------------------------------------------------------------------- sending

def _send(bot, chat_id, html, link=None, buttons=None):
    """Send to a chat. When Telegram says the person blocked the bot, mark the link."""
    try:
        return telegram.TelegramClient(bot).send(chat_id, html, buttons=buttons)
    except telegram.TelegramError as exc:
        if exc.blocked:
            if TelegramLink.objects.filter(bot=bot, chat_id=chat_id, blocked_at__isnull=True).update(blocked_at=timezone.now()):
                hooks.telegram_disconnected(bot, chat_id, "blocked")
        raise
