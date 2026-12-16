"""Connecting a chat that types /start without a link (spec section 12).

    /start            "Have you already signed up for messages from <org>?"  [Yes] [No]
    No                the signup form link
    Yes               "Send me the email address you signed up with."
    <an address>      the connect link is emailed to that address, if we know it

The answer to an address is always the same, so the bot cannot be used to find
out who is signed up, and emails are limited per chat and per address so it
cannot be used to fill someone's inbox.
"""
import logging

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils.translation import gettext as _

from core.models import Organization
from people.models import Person, normalize_email

logger = logging.getLogger(__name__)

YES, NO = "start:yes", "start:no"
WAITING_SECONDS = 15 * 60  # how long the bot waits for an address after "Yes"
CHAT_EMAILS_PER_HOUR = 3
ADDRESS_EMAIL_SECONDS = 10 * 60  # at most one connect email per address in this time


def _waiting_key(bot, chat_id):
    return f"tgwaitemail:{bot.pk}:{chat_id}"


def ask(bot, chat_id):
    """The question /start asks in a chat that is not connected. Returns (html, buttons)."""
    from .builtin import esc

    org = (Organization.get().name or "").strip()
    question = (_("Have you already signed up for messages from %(org)s?") % {"org": org} if org
                else _("Have you already signed up for our messages?"))
    buttons = [[{"text": _("Yes, I have"), "callback_data": YES}, {"text": _("No, not yet"), "callback_data": NO}]]
    return esc(question), buttons


def answer_button(bot, chat_id, data):
    """A press on Yes or No. Returns the html to send."""
    from .builtin import esc, say, signup_url

    if data == NO:
        cache.delete(_waiting_key(bot, chat_id))
        return say(_("Sign up here, and tick Telegram on the form: %(url)s"), signup_url())
    cache.set(_waiting_key(bot, chat_id), 1, WAITING_SECONDS)
    return esc(_("Send me the email address you signed up with, and I will email you a link that connects this chat."))


def is_waiting(bot, chat_id):
    return cache.get(_waiting_key(bot, chat_id)) is not None


def stop_waiting(bot, chat_id):
    cache.delete(_waiting_key(bot, chat_id))


def answer_address(bot, chat_id, text):
    """Text sent while the bot waits for an address. Returns the html to send."""
    from people.signup import send_telegram_connect_email

    from .builtin import esc, say, signup_url

    address = normalize_email(text)
    try:
        validate_email(address or "")
    except ValidationError:
        return esc(_("That does not look like an email address. Send it like name@example.com, or press /start to begin again."))
    stop_waiting(bot, chat_id)

    if not _take(f"tgconnectmail:chat:{bot.pk}:{chat_id}", CHAT_EMAILS_PER_HOUR, 60 * 60):
        return esc(_("I have sent a few emails from this chat already. Please check your inbox, or try again in an hour."))
    person = Person.objects.filter(email=address).first()
    if person is not None and cache.add(f"tgconnectmail:address:{person.pk}", 1, ADDRESS_EMAIL_SECONDS):
        if not send_telegram_connect_email(person, bot):
            logger.warning("The Telegram connect email for person %s could not be sent", person.pk)
    # The same answer whether or not we know the address.
    sentence = _("If %(address)s is signed up with us, a link that connects this chat is on its way there. "
                 "Open it where you use Telegram. Nothing arriving? You may not be signed up yet: %(url)s")
    return say(sentence.replace("%(address)s", address), signup_url())  # say() escapes the address


def _take(key, limit, seconds):
    """Count one use against a limit. True while under it."""
    cache.add(key, 0, seconds)
    try:
        return cache.incr(key) <= limit
    except ValueError:
        cache.set(key, 1, seconds)
        return True
