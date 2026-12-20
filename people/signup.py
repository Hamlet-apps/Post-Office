"""Signing a person up for campaign lists (spec sections 8 and 11).

The public form at /join and the REST API's POST /subscribe both call
process_signup(); nothing else writes a signup.

    result = process_signup(email="olena.k@example.com", first_name="Olena", language_code="uk",
                            list_slugs=["newsletter"], wording="I agree to receive these messages...",
                            ip="203.0.113.9", user_agent="...", link_params={})

Rules kept here:
- The caller passes the exact consent wording the person saw; it is stored as proof.
- With Organization.confirm_by_email on, new email subscriptions start unconfirmed and
  one confirmation email is sent.
- An address that already exists keeps its name, language and choices. Lists it asked for
  and does not get by email yet wait for the confirm button, always, whatever
  confirm_by_email says: only the owner of the address may add to it. So filling in the
  form again sends the confirmation email again.
- When it already gets every list it asked for, nothing changes: the result says
  already_subscribed, so the page can say so, and the person gets an email with a link
  to their preferences.
- attributed_to (the ?attr= of a shared signup link) is kept on a new person only. Switchboard
  hears "someone new signed up" once: at once, or after they confirm when confirmation is on.
"""
import logging
from dataclasses import dataclass, field

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import translation
from django.utils.translation import gettext as _

from core.models import Language, Organization

from . import services
from .models import ConsentRecord, List, Person, Subscription, clean_attribution, normalize_email
from .tokens import confirm_token, connect_url, preferences_url

log = logging.getLogger(__name__)

RATE_LIMIT = 10  # signups per IP address ...
RATE_WINDOW = 60 * 60  # ... per hour


@dataclass
class SignupResult:
    person: Person
    existing: bool
    consent: ConsentRecord | None
    lists: list = field(default_factory=list)
    confirmation_sent: bool = False
    already_subscribed: bool = False  # known, and already gets every list asked for by email


def wording_language(code):
    """The catalogue to use for built-in wording: the person's language when it ships, else English."""
    base = (code or "").split("-")[0]
    return base if base in settings.SHIPPED_TRANSLATIONS else "en"


def consent_wording(code, prefilled=False):
    """The consent sentence shown on the signup form, in the reader's language.

    On the normal form it sits beside a tick box. On a pre-filled link there is no
    tick box: the sentence sits beside the Subscribe button, and pressing it is the consent.
    """
    with translation.override(wording_language(code)):
        if prefilled:
            return _("By pressing Subscribe, I agree to receive these messages. I can unsubscribe at any time.")
        return _("I agree to receive these messages. I can unsubscribe at any time.")


def too_many_signups(ip, limit=RATE_LIMIT, window=RATE_WINDOW):
    """Count one attempt for this IP address; true when it is over the limit."""
    if not ip:
        return False
    key = f"signup-rate:{ip}"
    if cache.add(key, 1, window):
        return False
    try:
        count = cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.set(key, 1, window)
        return False
    return count > limit


def process_signup(*, email, first_name="", language_code=None, list_slugs=(), telegram=False, wording,
                   ip=None, user_agent="", link_params=None, method="signup_form", attributed_to="") -> SignupResult:
    """Create the person, their subscriptions and the proof of consent.

    list_slugs names campaign lists (app lists and unknown slugs are ignored).
    telegram also switches the same lists on for Telegram; the person still has to
    connect a bot before anything arrives there.
    """
    email = normalize_email(email)
    if not email:
        raise ValueError("An email address is needed to sign up.")
    slugs = [s for s in (list_slugs or []) if s]
    lists = list(List.objects.filter(kind="campaign", slug__in=slugs))

    if language_code and not Language.objects.filter(code=language_code).exists():
        language_code = None

    existing = Person.objects.filter(email=email).first()
    if existing is not None:
        return _signup_again(existing, lists, telegram=telegram, wording=wording, language_code=language_code,
                             ip=ip, user_agent=user_agent, link_params=link_params, method=method)

    with transaction.atomic():
        person, _created = services.find_or_create_person(
            email=email, first_name=(first_name or "").strip()[:120], language_code=language_code, source=method)
        attributed_to = clean_attribution(attributed_to)
        if attributed_to:
            person.attributed_to = attributed_to
            person.save(update_fields=["attributed_to", "updated_at"])
        consent = None
        unconfirmed = services.needs_email_confirmation()
        if lists:
            consent = services.record_consent(
                person, lists, method, wording, language=language_code or person.language_code,
                ip=ip, user_agent=user_agent, link_params=link_params or {})
            for lst in lists:
                services.set_subscription(person, lst, "email", True, consent=consent, unconfirmed=unconfirmed)
                if telegram:
                    services.set_subscription(person, lst, "telegram", True, consent=consent)
    sent = False
    if consent is not None and unconfirmed:
        sent = send_confirmation_email(person, consent)
    elif consent is not None:
        from switchboard import hooks
        hooks.signed_up(person, lists, method)
    return SignupResult(person=person, existing=False, consent=consent, lists=lists, confirmation_sent=sent)


def _signup_again(person, lists, *, telegram, wording, language_code, ip, user_agent, link_params, method):
    """Someone we already know filled in the form: see the rules at the top of this file."""
    states = dict(Subscription.objects.filter(person=person, channel="email", list__in=lists).values_list("list_id", "state"))
    missing = [lst for lst in lists if states.get(lst.pk) != "on"]
    if not missing:
        send_preferences_email(person, telegram=telegram)
        return SignupResult(person=person, existing=True, consent=None, lists=lists, already_subscribed=bool(lists))
    with transaction.atomic():
        consent = services.record_consent(
            person, missing, method, wording, language=language_code or person.language_code,
            ip=ip, user_agent=user_agent, link_params=link_params or {})
        for lst in missing:
            # A list they unsubscribed from stays off until they press the button (services.confirm_consent),
            # so nobody else can wipe out their "no" by typing their address into the form.
            if states.get(lst.pk) != "off":
                services.set_subscription(person, lst, "email", True, consent=consent, unconfirmed=True)
    sent = send_confirmation_email(person, consent, telegram=telegram)
    return SignupResult(person=person, existing=True, consent=consent, lists=lists, confirmation_sent=sent)


# --------------------------------------------------------------------------- the emails

def _send(person, subject, blocks, text, lang):
    """Send one email from the app sender. False when nothing could be sent."""
    try:
        from content.render import build_context, render_blocks, wrap_email
        from delivery.pipeline import send_system_email

        org = Organization.get()
        context = build_context(person, {}, {"preferences": preferences_url(person)})
        html = wrap_email(render_blocks(blocks, context), org=org, lang=lang, preview_text=subject)
        return send_system_email(person.email, subject, html, text, person=person) is not None
    except Exception:  # a failed email must not change what the public page shows
        log.exception("Could not send a signup email")
        return False


def send_confirmation_email(person, consent, telegram=False):
    """The one email with a confirm button.

    telegram: someone already known ticked "also on Telegram", so the email also carries
    the link that connects the bot (a new person gets that link on the thank-you page).
    """
    url = f"{settings.PUBLIC_URL}/confirm/{confirm_token(consent)}"
    org = Organization.get()
    code = consent.language or person.language_code
    with translation.override(wording_language(code)):
        names = ", ".join(lst.display_name(code) for lst in consent.lists.all())
        subject = _("Please confirm your email address")
        greeting = _("Hi %(name)s,") % {"name": person.first_name} if person.first_name else _("Hi,")
        body = _("You asked to hear from %(org)s about: %(lists)s. Press the button to confirm this is your email address.") % {
            "org": org.name, "lists": names}
        ignore = _("If this was not you, ignore this email and you will hear nothing more.")
        button = _("Confirm my email address")
    blocks = [
        {"id": "h", "type": "heading", "text": _escape(subject)},
        {"id": "t", "type": "text", "text": _escape(f"{greeting}\n\n{body}")},
        {"id": "b", "type": "button", "text": _escape(button), "href": url},
    ]
    text = f"{greeting}\n\n{body}\n\n{button}: {url}"
    if telegram:
        telegram_blocks, telegram_text = _telegram_part(person, code)
        blocks += telegram_blocks
        text += telegram_text
    blocks.append({"id": "i", "type": "text", "text": _escape(ignore)})
    text += f"\n\n{ignore}\n\n{org.name}"
    return _send(person, subject, blocks, text, code)


def send_preferences_email(person, telegram=False):
    """Sent when someone submits the signup form with an address we already have.

    telegram: they ticked "also on Telegram". The email then carries the link that
    connects the bot, which only the owner of the address can open.
    """
    url = preferences_url(person)
    org = Organization.get()
    code = person.language_code
    with translation.override(wording_language(code)):
        subject = _("Your choices at %(org)s") % {"org": org.name}
        greeting = _("Hi %(name)s,") % {"name": person.first_name} if person.first_name else _("Hi,")
        body = _("Someone, probably you, just filled in our signup form with this email address. "
                 "You are already with us, so nothing was changed. "
                 "Press the button to see and change what you hear about.")
        ignore = _("If this was not you, there is nothing you need to do.")
        button = _("Choose what I hear about")
    blocks = [
        {"id": "h", "type": "heading", "text": _escape(subject)},
        {"id": "t", "type": "text", "text": _escape(f"{greeting}\n\n{body}")},
        {"id": "b", "type": "button", "text": _escape(button), "href": url},
    ]
    text = f"{greeting}\n\n{body}\n\n{button}: {url}"
    if telegram:
        telegram_blocks, telegram_text = _telegram_part(person, code)
        blocks += telegram_blocks
        text += telegram_text
    blocks.append({"id": "i", "type": "text", "text": _escape(ignore)})
    text += f"\n\n{ignore}\n\n{org.name}"
    return _send(person, subject, blocks, text, code)


def send_telegram_connect_email(person, bot):
    """Sent when someone types this address into the bot: the link that connects that bot to them."""
    url = connect_url(person, bot)
    org = Organization.get()
    code = person.language_code
    with translation.override(wording_language(code)):
        subject = _("Connect Telegram to %(org)s") % {"org": org.name}
        greeting = _("Hi %(name)s,") % {"name": person.first_name} if person.first_name else _("Hi,")
        body = _("Someone, probably you, asked our Telegram bot to send messages to the chat they wrote from. "
                 "Open this email where you use Telegram and press the button to connect it.")
        ignore = _("If this was not you, ignore this email and nothing will be connected.")
        button = _("Connect Telegram")
    blocks = [
        {"id": "h", "type": "heading", "text": _escape(subject)},
        {"id": "t", "type": "text", "text": _escape(f"{greeting}\n\n{body}")},
        {"id": "b", "type": "button", "text": _escape(button), "href": url},
        {"id": "i", "type": "text", "text": _escape(ignore)},
    ]
    text = f"{greeting}\n\n{body}\n\n{button}: {url}\n\n{ignore}\n\n{org.name}"
    return _send(person, subject, blocks, text, code)


def _telegram_part(person, code):
    """The blocks and the plain text that offer the bot's connect link; nothing when there is no link to offer."""
    url = _telegram_connect_url(person)
    if not url:
        return [], ""
    with translation.override(wording_language(code)):
        body = _("To get our messages on Telegram too, open this email where you use Telegram "
                 "and press Connect Telegram.")
        button = _("Connect Telegram")
    blocks = [
        {"id": "tt", "type": "text", "text": _escape(body)},
        {"id": "tb", "type": "button", "text": _escape(button), "href": url},
    ]
    return blocks, f"\n\n{body}\n{button}: {url}"


def _telegram_connect_url(person):
    """The default bot's connect link, or "" when there is no bot or they are already connected to it."""
    from channels.models import TelegramBot

    bot = TelegramBot.default()
    if bot is None or not bot.username or person.telegram_links.filter(bot=bot).exists():
        return ""
    return connect_url(person, bot)


def _escape(text):
    """Block text treats {name} as a placeholder and [label](url) as a link.

    A first name typed into the public form ends up in these emails, so neither may
    survive: otherwise anyone could put their own link into an email we send.
    """
    return (text or "").translate(str.maketrans({"{": "(", "}": ")", "[": "(", "]": ")"}))
