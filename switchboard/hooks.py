"""Where the rest of Post Office tells Switchboard that something happened.

Each function builds one event from the manifest (switchboard/manifest.py) and
hands it to events.emit. They are called from the place the thing really happens
(people.services, delivery.pipeline, channels.bounces, commands) and never raise.
"""
import logging

from django.conf import settings

from .events import emit, person_data, person_subject

logger = logging.getLogger(__name__)


def _quietly(build):
    try:
        build()
    except Exception:  # noqa: BLE001 - an event must never break what caused it
        logger.exception("Could not tell Switchboard about an event")


def _bot_name(bot):
    return (bot.username or bot.name) if bot is not None else ""


def _list_data(lst):
    return {"slug": lst.slug, "name": lst.display_name(), "kind": lst.kind}


def subscribed(person, lst, channel):
    """A subscription was switched on."""
    _quietly(lambda: emit("person.subscribed", {"person": person_data(person), "list": _list_data(lst), "channel": channel},
                          subject=person_subject(person)))


def signed_up(person, lists, how):
    """A new person joined through the signup form (or a website's own form), and confirmed if that is asked."""
    _quietly(lambda: emit("person.signed_up", {
        "person": person_data(person), "lists": ", ".join(lst.display_name() for lst in lists),
        "list_slugs": ", ".join(lst.slug for lst in lists), "how": "website" if how == "api" else "signup_form",
    }, subject=person_subject(person)))


def unsubscribed(person, lst, channel):
    """A subscription that was on was switched off (or removed)."""
    _quietly(lambda: emit("person.unsubscribed", {"person": person_data(person), "list": _list_data(lst), "channel": channel},
                          subject=person_subject(person)))


def telegram_connected(link):
    def build():
        person = link.person
        emit("telegram.connected", {"person": person_data(person, telegram_id=str(link.chat_id)), "bot": _bot_name(link.bot)},
             subject=person_subject(person))

    _quietly(build)


def telegram_disconnected(bot, chat_id, reason, person=None):
    """reason: "disconnected" (they chose to) or "blocked" (Telegram says they blocked the bot)."""
    def build():
        who = person
        if who is None:
            from channels.models import TelegramLink

            link = TelegramLink.objects.filter(bot=bot, chat_id=chat_id).select_related("person").first()
            who = link.person if link else None
        if who is None:
            return
        emit("telegram.disconnected", {"person": person_data(who), "bot": _bot_name(bot), "reason": reason},
             subject=person_subject(who))

    _quietly(build)


def email_bounced(message, reason):
    """An email came back, or was refused, because the address does not work."""
    def build():
        person = message.person
        if person is None:
            return
        emit("email.bounced", {"person": person_data(person), "subject": message.title, "reason": str(reason or ""),
                               "message_id": message.public_id}, subject=person_subject(person))

    _quietly(build)


def message_failed(message):
    """A message to one person failed for good."""
    def build():
        person = message.person
        if person is None:
            return
        emit("message.failed", {"person": person_data(person), "channel": message.channel, "subject": message.title,
                                "reason": str(message.error or ""), "source": message.source,
                                "message_id": message.public_id}, subject=person_subject(person))

    _quietly(build)


def campaign_sent(campaign):
    def build():
        totals = campaign.totals or {}
        emit("campaign.sent", {
            "campaign": {"id": campaign.public_id, "name": campaign.name,
                         "url": f"{settings.PUBLIC_URL}/campaigns/{campaign.public_id}/"},
            "channels": ", ".join(campaign.channels or []),
            "lists": ", ".join(lst.display_name() for lst in campaign.lists.all()),
            "people": int(totals.get("people") or 0), "sent": int(totals.get("sent") or 0),
            "failed": int(totals.get("failed") or 0),
        }, subject={"type": "campaign", "id": campaign.public_id, "name": campaign.name})

    _quietly(build)
