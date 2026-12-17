"""Workflow steps that wait for a person in a Telegram chat (the protocol's "Actions that wait").

"Send buttons and wait for a choice" and "Ask a question and wait for the answer"
send their message and leave a Wait with the address Switchboard gave for the
answer. When a button is pressed (commands.conversation.handle_press) or the
person types their answer (commands.handler), the answer is posted there, signed
like an event, and the workflow carries on.

Only the newest open question in a chat is answered: a new command, or a newer
question or buttons, ends the wait of an older question. Switchboard stops
waiting by itself when nobody answers.
"""
import logging
import uuid
from datetime import timedelta

from django.utils import timezone, translation

from . import events, manifest
from .models import Delivery, Wait

logger = logging.getLogger(__name__)

ANSWER_LIMIT = 4000


def start(connection, kind, log, message, resume_url, seconds=manifest.WAIT_SECONDS):
    """Remember that a workflow waits for this chat. An older open question in the chat is over."""
    supersede_questions(log.bot, log.chat_id)
    return Wait.objects.create(connection=connection, kind=kind, log=log, message=message, resume_url=resume_url,
                               expires_at=timezone.now() + timedelta(seconds=seconds))


def supersede_questions(bot, chat_id):
    """A new command, question or menu in the chat: an older question no longer takes the next text."""
    return Wait.objects.filter(kind=Wait.QUESTION, state="open", log__bot=bot, log__chat_id=chat_id) \
        .update(state="superseded", updated_at=timezone.now())


def message_replaced(message):
    """Another step put its message in place of this one: its buttons are gone, so nothing waits on them."""
    Wait.objects.filter(message=message, state="open").update(state="superseded", updated_at=timezone.now())


def _claim(wait):
    now = timezone.now()
    return Wait.objects.filter(pk=wait.pk, state="open").update(state="answered", answered_at=now, updated_at=now)


def _resume(wait, payload):
    """Post the answer to the waiting step, now; events.deliver_due tries again if it does not get through."""
    delivery = Delivery.objects.create(
        connection=wait.connection, kind=Delivery.RESUME, event_id="ans_" + uuid.uuid4().hex[:20],
        event_type="telegram.menu" if wait.kind == Wait.MENU else "telegram.question", url=wait.resume_url,
        payload=payload, wait=wait, next_attempt_at=timezone.now() + timedelta(seconds=events.FIRST_TRY_GRACE))
    try:
        events.attempt(delivery.pk)
    except Exception:  # noqa: BLE001 - the beat task tries again
        logger.exception("Could not pass an answer on to Switchboard")
    return delivery


def pressed(message, option):
    """A button of a "Send buttons and wait" message was pressed. Returns True when a workflow was waiting."""
    wait = Wait.objects.select_related("connection").filter(message=message, kind=Wait.MENU, state="open").order_by("-pk").first()
    if wait is None or not _claim(wait):
        return False  # a test from the builder, or the wait is over
    _resume(wait, {"output": {"choice": option["label"], "value": option["value"]}, "branch": option["value"]})
    return True


def answer_text(bot, chat_id, text):
    """Plain text in a chat: the answer to the newest open question, if there is one. Returns True when it was."""
    from commands.models import CommandLog

    wait = Wait.objects.select_related("connection").filter(
        kind=Wait.QUESTION, state="open", log__bot=bot, log__chat_id=chat_id, expires_at__gt=timezone.now(),
    ).order_by("-pk").first()
    if wait is None or not _claim(wait):
        return False
    CommandLog.objects.filter(pk=wait.log_id).update(last_activity_at=timezone.now())  # the conversation goes on
    _resume(wait, {"output": {"answer": text[:ANSWER_LIMIT]}})
    return True


def gave_up(wait):
    """The answer never reached Switchboard: tell the person, with the bot's "no answer" text."""
    from channels import telegram
    from channels.models import TelegramLink
    from commands import builtin

    try:
        log = wait.log
        bot, chat_id = log.bot, log.chat_id
        link = TelegramLink.objects.filter(bot=bot, chat_id=chat_id).select_related("person", "person__language").first()
        code = builtin.chat_language(bot, chat_id, link.person if link else None)
        with translation.override(code):
            text = builtin.esc(builtin.bot_text(bot, "no_answer", code))
        telegram.TelegramClient(bot).send(chat_id, text)
    except Exception:  # noqa: BLE001
        logger.info("Could not tell the chat that its answer went nowhere", exc_info=True)
