"""Messages a command's target sends to the chat, with buttons (spec section 12).

A web address that handles a command gets a messages_url with the command's
payload. (A Switchboard workflow uses the same messages through its own steps,
"Reply in the chat" and "Send buttons and wait for a choice": switchboard/actions.py.) While the conversation is open (24 hours
from the command, or from the last button pressed) it can post there:

    POST /api/v1/commands/<log>/messages?token=...
    {"text": "Which shifts?",
     "buttons": [[{"label": "Mine", "value": "mine"}, {"label": "All", "value": "all"}],
                 [{"label": "Open the calendar", "url": "https://..."}]],
     "callback_url": "https://.../pressed", "context": {"run": "r_81"},
     "keep_buttons": false, "edit": "tgm_12"}

and Post Office sends it through the bot (or, with "edit", puts it in place of an
earlier message, the way menus move between screens). When someone presses a value
button, Post Office posts it to callback_url, signed with the token:

    X-PostOffice-Signature: sha256=<HMAC-SHA256 of the raw body, keyed with the token>
    {"type": "button", "message": "tgm_12", "value": "mine", "label": "Mine", "context": {"run": "r_81"},
     "command": "shifts", "bot": "MapleGroveBot", "person": {...}, "messages_url": "...", "pressed_at": "..."}

Its answer may carry a reply, read like a command's answer.
"""
import hashlib
import hmac
import json
import logging
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from django.conf import settings
from django.db import transaction
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from channels import telegram
from channels.models import TelegramLink
from content.render import telegram_html

from . import forward
from .models import BotMessage, CommandLog

logger = logging.getLogger(__name__)

WINDOW = timedelta(hours=24)
MAX_ROWS, MAX_PER_ROW, MAX_BUTTONS = 10, 8, 30
LABEL_LIMIT, VALUE_LIMIT, CONTEXT_LIMIT = 64, 200, 4000
CALLBACK_PREFIX = "m:"
PRESS_TIMEOUT_SECONDS = 10
# A message whose presses go to a Switchboard workflow that is waiting for one (switchboard/waits.py)
# carries this instead of a callback_url. No web address can ask for it.
SWITCHBOARD_HANDLER = "switchboard:"


class ConversationError(Exception):
    """A request the API refuses: code, plain-language message and HTTP status."""

    def __init__(self, code, message, status=400, temporary=False):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
        self.temporary = temporary  # Telegram may accept it in a moment


# --------------------------------------------------------------------------- the conversation

def messages_url(log):
    if log is None:
        return f"{settings.PUBLIC_URL}/api/v1/commands/log_0/messages?token=test"
    return f"{settings.PUBLIC_URL}/api/v1/commands/{log.public_id}/messages?token={log.token}"


def is_open(log):
    return timezone.now() - log.last_activity_at < WINDOW


def sign(token, body):
    """The X-PostOffice-Signature value for a press posted to callback_url."""
    return "sha256=" + hmac.new(token.encode(), body, hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------- sending

def read_buttons(value):
    """Check and tidy the buttons of a request. Returns rows of {"label", "value"|"url"}.

    Accepts rows (a list of lists) or a flat list (one button per row).
    """
    if value in (None, []):
        return []
    if not isinstance(value, list):
        raise ConversationError("invalid", "buttons must be a list of buttons, or a list of rows of buttons.")
    rows = [row if isinstance(row, list) else [row] for row in value]
    if len(rows) > MAX_ROWS or any(len(row) > MAX_PER_ROW for row in rows) or sum(map(len, rows)) > MAX_BUTTONS:
        raise ConversationError("invalid", f"At most {MAX_BUTTONS} buttons, {MAX_ROWS} rows and {MAX_PER_ROW} to a row.")
    tidy = []
    for row in rows:
        out = []
        for button in row:
            if not isinstance(button, dict):
                raise ConversationError("invalid", "Each button is an object with a label and a value or a url.")
            label = button.get("label")
            if not isinstance(label, str) or not label.strip() or len(label) > LABEL_LIMIT:
                raise ConversationError("invalid", f"Each button needs a label of 1 to {LABEL_LIMIT} characters.")
            has_value, has_url = "value" in button, "url" in button
            if has_value == has_url:
                raise ConversationError("invalid", f'The button "{label}" needs either a value or a url.')
            if has_value:
                value_text = button["value"]
                if not isinstance(value_text, (str, int, float)) or isinstance(value_text, bool) \
                        or not str(value_text).strip() or len(str(value_text)) > VALUE_LIMIT:
                    raise ConversationError("invalid", f'The value of "{label}" must be text of 1 to {VALUE_LIMIT} characters.')
                out.append({"label": label.strip(), "value": str(value_text)})
            else:
                url = button["url"]
                parts = urlsplit(url) if isinstance(url, str) else None
                if parts is None or parts.scheme not in ("http", "https", "tg") or not (parts.netloc or parts.path):
                    raise ConversationError("invalid", f'The url of "{label}" must be an http, https or tg address.')
                out.append({"label": label.strip(), "url": url})
        if out:
            tidy.append(out)
    return tidy


def _keyboard(message):
    """Telegram's inline keyboard for a BotMessage (value buttons carry m:<id>:<n>)."""
    keyboard, n = [], 0
    for row in message.buttons:
        out = []
        for button in row:
            if "value" in button:
                out.append({"text": button["label"], "callback_data": f"{CALLBACK_PREFIX}{message.pk}:{n}"})
                n += 1
            else:
                out.append({"text": button["label"], "url": button["url"]})
        keyboard.append(out)
    return keyboard


def post_message(log, data, handler=""):
    """Send (or, with "edit", replace) a message in the command's chat. Returns (BotMessage, created).

    handler=SWITCHBOARD_HANDLER: presses on its value buttons go to the waiting workflow, not to a callback_url.
    """
    if not is_open(log):
        raise ConversationError("conversation_closed", "This conversation has been quiet for more than 24 hours.", 409)
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ConversationError("invalid", "text is required.")
    if len(text) > forward.TELEGRAM_TEXT_LIMIT:
        raise ConversationError("invalid", f"text can be at most {forward.TELEGRAM_TEXT_LIMIT} characters.")
    buttons = read_buttons(data.get("buttons"))
    callback_url = data.get("callback_url") or ""
    if not isinstance(callback_url, str):
        raise ConversationError("invalid", "callback_url must be a web address.")
    if handler:
        callback_url = handler
    elif any("value" in b for row in buttons for b in row):
        if not callback_url:
            raise ConversationError("invalid", "Buttons with a value need a callback_url to send the press to.")
        try:
            forward.check_address(callback_url)
        except forward.TargetRefused as exc:
            raise ConversationError("invalid", f"callback_url: {exc}") from exc
    context = data.get("context")
    if context is not None and len(json.dumps(context)) > CONTEXT_LIMIT:
        raise ConversationError("invalid", f"context can be at most {CONTEXT_LIMIT} characters of JSON.")
    keep = data.get("keep_buttons", False)
    if not isinstance(keep, bool):
        raise ConversationError("invalid", "keep_buttons must be true or false.")

    edit = data.get("edit")
    if edit:
        message = BotMessage.objects.filter(pk=BotMessage.pk_from_public_id(str(edit)), log=log).first()
        if message is None or message.telegram_message_id is None:
            raise ConversationError("not_found", "edit must be the id of a message sent in this conversation.", 404)
    else:
        message = BotMessage(log=log)
    message.text, message.buttons, message.callback_url = text.strip(), buttons, callback_url
    message.context, message.keep_buttons, message.pressed_at = context, keep, None
    created = message.pk is None
    refused = None
    with transaction.atomic():
        message.save()  # the id goes into the buttons
        client = telegram.TelegramClient(log.bot)
        html = telegram_html(message.text)
        try:
            if created:
                sent = client.send(log.chat_id, html, buttons=_keyboard(message) or None) or {}
                message.telegram_message_id = sent.get("message_id")
                message.save(update_fields=["telegram_message_id", "updated_at"])
            else:
                client.edit(log.chat_id, message.telegram_message_id, html, _keyboard(message))
        except telegram.TelegramError as exc:
            if not created and "not modified" in exc.description.lower():
                return message, False  # the same text and buttons again
            transaction.set_rollback(True)  # keep nothing of a message that was not sent
            refused = exc
    if refused is not None:
        if refused.blocked:
            from switchboard import hooks

            if TelegramLink.objects.filter(bot=log.bot, chat_id=log.chat_id, blocked_at__isnull=True) \
                    .update(blocked_at=timezone.now()):
                hooks.telegram_disconnected(log.bot, log.chat_id, "blocked")
        raise ConversationError("telegram_refused", refused.for_staff(), 410 if refused.blocked else 502,
                                temporary=not refused.permanent) from refused
    return message, created


# --------------------------------------------------------------------------- presses

def handle_press(bot, callback, chat_id, data):
    """A press on a value button. Answers Telegram, then posts the press to the message's callback_url."""
    from . import builtin
    from .handler import _quietly, _send

    client = telegram.TelegramClient(bot)
    try:
        message_pk, n = (int(part) for part in data[len(CALLBACK_PREFIX):].split(":", 1))
    except ValueError:
        _quietly(client.answer_callback, callback.get("id"))
        return
    message = BotMessage.objects.select_related("log", "log__person", "log__bot").filter(
        pk=message_pk, log__bot=bot, log__chat_id=chat_id).first()
    options = message.value_buttons() if message else []
    if message is None or n >= len(options) or (message.pressed_at and not message.keep_buttons):
        _quietly(client.answer_callback, callback.get("id"))  # an old or already used button
        return
    _quietly(client.answer_callback, callback.get("id"))
    now = timezone.now()
    claimed = BotMessage.objects.filter(pk=message.pk, **({} if message.keep_buttons else {"pressed_at__isnull": True})) \
        .update(pressed_at=now)
    if not claimed:
        return  # pressed twice at once: the first press counts
    log = message.log
    CommandLog.objects.filter(pk=log.pk).update(last_activity_at=now)
    if not message.keep_buttons and message.telegram_message_id:
        _quietly(client.remove_buttons, chat_id, message.telegram_message_id)

    option = options[n]
    if message.callback_url.startswith(SWITCHBOARD_HANDLER):
        from switchboard import waits

        waits.pressed(message, option)  # the workflow carries on down this button's path
        return
    payload = _press_payload(message, log, option, now)
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    reply, failed = "", False
    try:
        forward.check_address(message.callback_url)
        response = httpx.post(message.callback_url, content=body, timeout=PRESS_TIMEOUT_SECONDS, follow_redirects=False,
                              headers={"Content-Type": "application/json", "User-Agent": "PostOffice/1",
                                       "X-PostOffice-Signature": sign(log.token, body)})
        if 200 <= response.status_code < 300:
            reply, _note = forward.extract_reply(response.text, "", response.headers.get("content-type", ""))
        else:
            failed = True
            logger.info("A button press for %s was refused (status %s)", message.public_id, response.status_code)
    except (httpx.HTTPError, forward.TargetRefused) as exc:
        failed = True
        logger.info("A button press for %s could not be delivered (%s)", message.public_id, exc.__class__.__name__)
    link = TelegramLink.objects.filter(bot=bot, chat_id=chat_id).first()
    code = builtin.chat_language(bot, chat_id, log.person)
    if failed:
        with translation.override(code):
            _send(bot, chat_id, builtin.esc(builtin.bot_text(bot, "no_answer", code)), link)
    elif reply.strip():
        _send(bot, chat_id, telegram_html(reply.strip()[:forward.TELEGRAM_TEXT_LIMIT]), link)


def _press_payload(message, log, option, when):
    person = log.person
    return {
        "type": "button",
        "message": message.public_id,
        "value": option["value"],
        "label": option["label"],
        "context": message.context,
        "command": log.command,
        "bot": log.bot.username or log.bot.name,
        "person": {
            "id": person.public_id if person else "",
            "first_name": (person.first_name if person else "") or "",
            "language": (person.language_code if person else "") or "",
            "telegram_id": log.chat_id,
        },
        "messages_url": messages_url(log),
        "pressed_at": when.isoformat(),
    }
