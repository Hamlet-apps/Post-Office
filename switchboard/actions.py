"""The actions Switchboard can ask for (protocol section 3). One handler per manifest action.

    run("person.find", connection, body)  ->  (status, answer)

A handler gets a Call (the connection, the cleaned params, the address a waiting
step answers to) and returns the answer as a dict, or Waiting(dict) when the
workflow now waits for a person (answered 202). ActionError carries the status,
code and a message written for whoever reads the run log in Switchboard.
"""
import logging
from dataclasses import dataclass, field

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from . import manifest, waits

logger = logging.getLogger(__name__)


class ActionError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def invalid(message):
    return ActionError(422, "invalid_params", message)


def conflict(message):
    return ActionError(409, "conflict", message)


class Waiting(dict):
    """An answer so far, for a step that now waits for a person (202)."""


@dataclass
class Call:
    connection: object
    params: dict
    raw: dict = field(default_factory=dict)
    resume_url: str = ""


HANDLERS = {}


def handler(name):
    def register(function):
        HANDLERS[name] = function
        return function

    return register


# --------------------------------------------------------------------------- params

_TRUE, _FALSE = ("true", "yes", "1", "on"), ("false", "no", "0", "off")


def clean_params(action, body):
    """The action's params from the request body, as the manifest types them. Raises ActionError (422)."""
    out = {}
    for spec in action["params"]:
        key, label, kind = spec["key"], spec["label"], spec["type"]
        value = body.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            if spec.get("required"):
                raise invalid(f"{label} is required.")
            if "default" in spec:
                out[key] = spec["default"]
            continue
        if kind == "string":
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                raise invalid(f"{label} must be text.")
            value = str(value).strip()
            limit = spec.get("max_length")
            if limit and len(value) > limit:
                raise invalid(f"{label} can be at most {limit} characters; this is {len(value)}.")
        elif kind == "bool":
            if isinstance(value, str) and value.strip().lower() in _TRUE + _FALSE:
                value = value.strip().lower() in _TRUE
            if not isinstance(value, bool):
                raise invalid(f"{label} must be true or false.")
        elif kind == "int":
            if isinstance(value, str) and value.strip().lstrip("-").isdigit():
                value = int(value)
            if isinstance(value, bool) or not isinstance(value, int):
                raise invalid(f"{label} must be a whole number.")
            if "min" in spec and value < spec["min"]:
                raise invalid(f"{label} must be at least {spec['min']}.")
            if "max" in spec and value > spec["max"]:
                raise invalid(f"{label} can be at most {spec['max']}.")
        choices = spec.get("choices")
        if choices and value not in [c["value"] for c in choices]:
            raise invalid(f"{label} must be one of: " + ", ".join(str(c["value"]) for c in choices) + ".")
        out[key] = value
    return out


def run(name, connection, body, resume_url=""):
    """Run one action. Returns (status, answer); raises ActionError."""
    action = manifest.action(name)
    if action is None or name not in HANDLERS:
        raise ActionError(404, "unknown_action", f"Post Office has no action called {name}.")
    call = Call(connection=connection, params=clean_params(action, body), raw=body,
                resume_url=resume_url if "waits" in action else "")
    answer = HANDLERS[name](call)
    return (202 if isinstance(answer, Waiting) else 200), dict(answer)


# --------------------------------------------------------------------------- shared pieces

def _email(value):
    address = (value or "").strip().lower()
    try:
        validate_email(address)
    except ValidationError:
        raise invalid(f"Email: “{value}” does not look like an email address.") from None
    return address


def _list(slug):
    from people.models import List

    lst = List.objects.filter(slug=slug).first()
    if lst is None:
        have = ", ".join(List.objects.values_list("slug", flat=True)[:20]) or "none yet"
        raise invalid(f"List: Post Office has no list “{slug}”. It has: {have}.")
    return lst


def _known_person(email):
    from people.services import find_person

    person = find_person(email=email)
    if person is None:
        raise conflict(f"Post Office does not know anyone with the email {email}. Add them first, with "
                       "“Add or update a person” or “Add a person to a list”.")
    return person


def _person(email, first_name="", last_name="", language=None):
    from core.models import Language
    from people.services import find_or_create_person

    code = language if language and Language.objects.filter(code=language).exists() else None
    return find_or_create_person(email=email, first_name=first_name or "", last_name=last_name or "", language_code=code,
                                 source="Switchboard")


def read_variables(value):
    """"Details for the template": lines of name = value (dotted names nest), or a JSON object. Returns a dict."""
    import json

    if value in (None, ""):
        return {}
    if isinstance(value, dict):
        return value
    text = str(value).strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            raise invalid("Details for the template: this looks like JSON but cannot be read. Write one detail per "
                          "line instead, like  order.number = 0142") from None
        if isinstance(data, dict):
            return data
    data = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        name, sep, rest = line.partition("=")
        name = name.strip()
        if not sep or not name or any(not part.strip() for part in name.split(".")):
            raise invalid(f"Details for the template: line {number} (“{line.strip()[:60]}”) is not written as "
                          "name = value, like  order.number = 0142")
        node = data
        parts = [part.strip() for part in name.split(".")]
        for part in parts[:-1]:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[parts[-1]] = rest.strip()
    return data


def _button(params):
    label, url = params.get("button_label", ""), params.get("button_url", "")
    if bool(label) != bool(url):
        raise invalid("A button needs both a label and a link. Fill in both, or leave both empty.")
    if url and not url.startswith(("https://", "http://")):
        raise invalid("Button link must start with https://.")
    return label, url


def _quick_message(text, channels, *, people=(), lists=(), button=("", "")):
    """Send a quick message (content.QuickMessage) the way the dialog in Post Office does. Returns (it, sent count)."""
    from content.models import Content, QuickMessage
    from core.models import Language
    from delivery import pipeline

    newsletter = any(lst.kind == "campaign" for lst in lists)
    with transaction.atomic():
        quick = QuickMessage.objects.create(created_by=None, channels=list(channels),
                                            message_type="newsletter" if newsletter else "service")
        quick.people.set(people)
        quick.lists.set(lists)
        Content.objects.create(quick_message=quick, language=Language.default_code(), form="notification", text=text,
                               button_label=button[0], button_url=button[1])
    return quick, pipeline.send_quick_message(quick)


def _why_nothing(quick):
    from delivery.models import Message

    skipped = Message.objects.filter(quick_message=quick, state="skipped").first()
    return (skipped.error if skipped else "") or "There was no channel to reach them on"


def _going_out_on(quick):
    from delivery.models import Message

    channels = Message.objects.filter(quick_message=quick).exclude(state="skipped").values_list("channel", flat=True)
    return ", ".join(dict.fromkeys(channels))


# --------------------------------------------------------------------------- Telegram: the chat a command came from

def _conversation(call):
    from commands.models import CommandLog

    public_id = call.params["conversation"]
    pk = CommandLog.pk_from_public_id(public_id)
    log = CommandLog.objects.select_related("bot", "person").filter(pk=pk).first() if pk is not None else None
    if log is None:
        raise invalid(f"Conversation: there is no conversation “{public_id}”. Use the Conversation field of the "
                      "Telegram command that started the workflow.")
    return log


def _say(call, log, buttons=None):
    """Send (or put in place of an earlier message) through commands.conversation. Returns the BotMessage."""
    from commands import conversation

    data = {"text": call.params["text"]}
    if buttons:
        data["buttons"] = buttons
    replace = call.params.get("replace")
    if replace:
        data["edit"] = replace
    try:
        message, _created = conversation.post_message(log, data, handler=conversation.SWITCHBOARD_HANDLER if buttons else "")
    except conversation.ConversationError as exc:
        if exc.code == "conversation_closed":
            raise conflict("This chat has been quiet for more than 24 hours, so the bot can no longer write in it "
                           "until the person sends a command again.") from exc
        if exc.code == "not_found":
            raise invalid(f"Put it in place of an earlier message: there is no message “{replace}” in this "
                          "conversation. Use the Message ID an earlier step gave.") from exc
        if exc.code == "telegram_refused":
            if exc.temporary:
                raise ActionError(503, "server_error", f"{exc.message}. Try again in a moment.") from exc
            raise conflict(f"{exc.message}.") from exc
        raise invalid(exc.message) from exc
    if replace:
        waits.message_replaced(message)
    return message


@handler("telegram.reply")
def telegram_reply(call):
    return {"message_id": _say(call, _conversation(call)).public_id}


def _buttons(call):
    """The buttons Switchboard sends for a branching step: [{"value", "label"}], one output each."""
    given = call.raw.get("buttons")
    limit = manifest.MAX_BUTTONS
    if not isinstance(given, list) or not given:
        raise invalid("Buttons: add at least one button.")
    if len(given) > limit:
        raise invalid(f"Buttons: at most {limit} buttons; this has {len(given)}.")
    out, seen = [], set()
    for button in given:
        if not isinstance(button, dict):
            raise invalid("Buttons: each button needs a label.")
        value, label = button.get("value"), button.get("label")
        label = str(label).strip() if isinstance(label, (str, int, float)) and not isinstance(label, bool) else ""
        if not label:
            raise invalid("Buttons: a button has no label. Give every button some text.")
        if len(label) > 60:
            raise invalid(f"Buttons: “{label[:30]}…” is too long. A button's label can be at most 60 characters.")
        if not isinstance(value, str) or not value or len(value) > 64:
            raise invalid(f"Buttons: the button “{label}” came without its code. Open the step in Switchboard and save it again.")
        if value in seen:
            raise invalid(f"Buttons: two buttons share the code of “{label}”. Open the step in Switchboard and save it again.")
        seen.add(value)
        out.append({"label": label, "value": value})
    per_row = 2 if call.params.get("side_by_side") else 1
    return [out[i:i + per_row] for i in range(0, len(out), per_row)]


@handler("telegram.menu")
def telegram_menu(call):
    from .models import Wait

    log = _conversation(call)
    message = _say(call, log, buttons=_buttons(call))
    answer = {"message_id": message.public_id}
    if not call.resume_url:
        return answer  # "Test this step": the buttons are shown, nothing waits for a press
    waits.start(call.connection, Wait.MENU, log, message, call.resume_url)
    return Waiting(answer)


@handler("telegram.question")
def telegram_question(call):
    from .models import Wait

    log = _conversation(call)
    message = _say(call, log)
    answer = {"message_id": message.public_id}
    if not call.resume_url:
        return answer
    waits.start(call.connection, Wait.QUESTION, log, message, call.resume_url)
    return Waiting(answer)


# --------------------------------------------------------------------------- messages to one person

@handler("email.send")
def email_send(call):
    p = call.params
    email = _email(p["email"])
    button = _button(p)
    subject = " ".join(p["subject"].split())
    person, _created = _person(email, p.get("first_name"))
    # A quick message's email takes its first line as the subject (delivery.pipeline._quick_email_content).
    quick, sent = _quick_message(f"{subject}\n{p['text']}", ["email"], people=[person], button=button)
    if not sent:
        raise conflict(f"The email was not sent: {_why_nothing(quick)}.")
    return {"message_id": quick.public_id}


@handler("notification.send")
def notification_send(call):
    p = call.params
    person = _known_person(_email(p["email"]))
    channels = {"telegram": ["telegram"], "email": ["email"], "all": ["email", "telegram"]}[p.get("channel", "telegram")]
    quick, sent = _quick_message(p["text"], channels, people=[person], button=_button(p))
    if not sent:
        raise conflict(f"Nothing was sent: {_why_nothing(quick)}.")
    return {"message_id": quick.public_id, "channels": _going_out_on(quick)}


@handler("message.send_template")
def message_send_template(call):
    from content.models import Template
    from delivery.pipeline import send_app_message

    p = call.params
    template = Template.objects.filter(key=p["template"], kind="app").first()
    if template is None:
        raise invalid(f"Template: Post Office has no app message template “{p['template']}”. Pick one from the list.")
    email = _email(p["email"])
    data = read_variables(p.get("variables"))
    person, _created = _person(email, p.get("first_name"))
    messages = send_app_message(template, person, data)
    going = [m for m in messages if m.state != "skipped"]
    if not going:
        raise conflict(f"Nothing was sent: {messages[0].error if messages else 'this template has nothing written yet'}.")
    return {"message_id": going[0].public_id, "channels": ", ".join(dict.fromkeys(m.channel for m in going))}


# --------------------------------------------------------------------------- messages to lists

@handler("notification.send_list")
def notification_send_list(call):
    p = call.params
    lst = _list(p["list"])
    channel = p.get("channel", "all")
    quick, sent = _quick_message(p["text"], [] if channel == "all" else [channel], lists=[lst], button=_button(p))
    return {"message_id": quick.public_id, "recipients": sent}


@handler("campaign.send")
def campaign_send(call):
    from campaigns import checks, services as campaign_services
    from campaigns.models import Campaign
    from channels.models import EmailSender, PushApp, TelegramBot
    from content.models import Template
    from content.services import copy_content

    p = call.params
    template = Template.objects.filter(key=p["template"], kind="campaign").first()
    if template is None:
        raise invalid(f"Campaign template: Post Office has no campaign template “{p['template']}”. Pick one from the list.")
    slugs = [p["list"]] + [s.strip() for s in p.get("more_lists", "").split(",") if s.strip()]
    lists = [_list(slug) for slug in dict.fromkeys(slugs)]
    channels = {"email": ["email"], "telegram": ["telegram"], "email_telegram": ["email", "telegram"],
                "all": ["email", "telegram", "push"]}[p.get("channel", "email")]
    data = read_variables(p.get("variables"))
    with transaction.atomic():
        campaign = Campaign.objects.create(
            name=p.get("name") or template.name, state="draft", channels=channels, data=data,
            sender=EmailSender.default_newsletter() if "email" in channels else None,
            bot=TelegramBot.default() if "telegram" in channels else None)
        campaign.lists.set(lists)
        if "push" in channels:
            campaign.push_apps.set(PushApp.objects.filter(list__in=lists))
        copy_content(template, campaign)
    problems, started = [], False
    if p.get("send", "now") != "draft":
        ok, problems = checks.can_schedule(campaign, links=False)
        if ok:
            campaign_services.schedule(campaign, timezone.now())
            started = True
            try:
                campaign_services.start(campaign)
            except Exception:  # noqa: BLE001 - the beat task starts it within a minute
                logger.exception("Could not start campaign %s straight away", campaign.pk)
    campaign.refresh_from_db()
    return {"campaign_id": campaign.public_id, "state": campaign.state, "started": started,
            "problems": "; ".join(str(problem) for problem in problems),
            "url": f"{settings.PUBLIC_URL}/campaigns/{campaign.public_id}/"}


@handler("list.members")
def list_members(call):
    from people.models import Subscription

    lst = _list(call.params["list"])
    members = lst.people().order_by("pk")
    count = members.count()
    people = list(members.select_related("language")[:200])
    on = {}
    for person_id, channel in Subscription.objects.filter(list=lst, state="on", person__in=people).order_by("channel") \
            .values_list("person_id", "channel"):
        on.setdefault(person_id, []).append(channel)
    return {"found": count > 0, "count": count, "people": [
        {"person_id": person.public_id, "name": person.full_name, "first_name": person.first_name or "",
         "email": person.email or "", "language": person.language_code, "channels": ", ".join(on.get(person.pk, []))}
        for person in people]}


@handler("list.add")
def list_add(call):
    from people.models import Subscription
    from people.services import ConsentRequired, find_person, record_consent, set_subscription

    p = call.params
    lst, email, channel = _list(p["list"]), _email(p["email"]), p.get("channel", "email")
    known = find_person(email=email)
    sub = Subscription.objects.filter(person=known, list=lst, channel=channel).first() if known else None
    if sub is not None and sub.state == "on":
        return {"person_id": known.public_id, "added": True, "state": "on"}
    if sub is not None and sub.state == "off":
        # They turned it off themselves. A workflow never switches that back on.
        return {"person_id": known.public_id, "added": False, "state": "off",
                "reason": "They unsubscribed from this list, so Post Office did not put them back. Only they can "
                          "rejoin, from the signup form or their preferences page."}
    wording = p.get("consent", "")
    if lst.kind == "campaign" and not wording:
        raise invalid(f"What they agreed to: “{lst.display_name()}” is a newsletter list, so Post Office needs the words "
                      "this person said yes to before adding them. Fill that in, or use a list kept by an app.")
    with transaction.atomic():
        person, _created = _person(email, p.get("first_name"), p.get("last_name"), p.get("language"))
        consent = None
        if lst.kind == "campaign":
            consent = record_consent(person, [lst], "api", wording, confirmed=True,
                                     note=f"Added by a Switchboard workflow ({call.connection})")
        try:
            state = set_subscription(person, lst, channel, True, consent=consent).state
        except ConsentRequired as exc:
            raise invalid(str(exc)) from exc
    return {"person_id": person.public_id, "added": state == "on", "state": state}


@handler("list.remove")
def list_remove(call):
    from people.models import Subscription
    from people.services import find_person, set_subscription

    from . import hooks

    p = call.params
    lst, email, channel = _list(p["list"]), _email(p["email"]), p.get("channel", "all")
    person = find_person(email=email)
    if person is None:
        return {"found": False, "removed": False}
    subs = Subscription.objects.filter(person=person, list=lst)
    if channel != "all":
        subs = subs.filter(channel=channel)
    was_on = [sub.channel for sub in subs if sub.state == "on"]
    if lst.kind == "app":  # an app list holds only who belongs: off the list means no row, as in the API
        subs.delete()
        for gone in was_on:
            hooks.unsubscribed(person, lst, gone)
    else:
        for sub in subs.exclude(state="off"):
            set_subscription(person, lst, sub.channel, False)
    return {"found": True, "person_id": person.public_id, "removed": bool(was_on)}


# --------------------------------------------------------------------------- people

@handler("person.find")
def person_find(call):
    from channels.models import TelegramBot
    from people import tokens
    from people.models import Person, Subscription
    from people.services import find_person, reachable_channels

    p = call.params
    person = None
    if p.get("person_id"):
        pk = Person.pk_from_public_id(p["person_id"])
        person = Person.objects.filter(pk=pk).first() if pk is not None else None
    elif p.get("email"):
        person = find_person(email=_email(p["email"]))
    else:
        raise invalid("Give an Email or a Person ID to look for.")
    if person is None:
        return {"found": False}
    reach = reachable_channels(person)
    rows = {}
    for sub in Subscription.objects.filter(person=person, state="on").select_related("list").order_by("list__position", "channel"):
        rows.setdefault(sub.list, []).append(sub.channel)
    bot = TelegramBot.default()
    return {
        "found": True, "person_id": person.public_id, "name": person.full_name, "first_name": person.first_name or "",
        "last_name": person.last_name or "", "email": person.email or "", "language": person.language_code,
        "attributed_to": person.attributed_to or "",
        "email_works": "email" in reach, "telegram_connected": "telegram" in reach, "push_connected": "push" in reach,
        "preferences_url": tokens.preferences_url(person),
        "telegram_connect_url": tokens.connect_url(person, bot) if bot is not None and bot.username else "",
        "count": len(rows),
        "lists": [{"list": lst.slug, "name": lst.display_name(), "kind": lst.kind, "channels": ", ".join(channels)}
                  for lst, channels in list(rows.items())[:200]],
    }


@handler("person.ensure")
def person_ensure(call):
    p = call.params
    person, created = _person(_email(p["email"]), p.get("first_name"), p.get("last_name"), p.get("language"))
    return {"person_id": person.public_id, "created": created}


@handler("person.unsubscribe")
def person_unsubscribe(call):
    from people.services import find_person, unsubscribe_all_news

    person = find_person(email=_email(call.params["email"]))
    if person is None:
        return {"found": False, "stopped": 0}
    return {"found": True, "person_id": person.public_id, "stopped": unsubscribe_all_news(person)}


# --------------------------------------------------------------------------- options

def options(name):
    """A list a param's `options` names: [{"value", "label"}], or None for a name Post Office does not serve."""
    from content.models import Template
    from core.models import Language
    from people.models import List

    if name == "templates":
        found = Template.objects.filter(kind="app").select_related("building")
        return [{"value": t.key, "label": f"{t.building.name}: {t.name}" if t.building_id else t.name} for t in found[:500]]
    if name == "campaign_templates":
        return [{"value": t.key, "label": t.name} for t in Template.objects.filter(kind="campaign")[:500]]
    if name == "lists":
        return [{"value": lst.slug, "label": f"{lst.display_name()} ({lst.slug})"
                 + ("" if lst.kind == "campaign" else ", kept by an app")} for lst in List.objects.all()[:500]]
    if name == "languages":
        return [{"value": lang.code, "label": lang.english_name or lang.name} for lang in Language.objects.all()[:500]]
    return None
