"""What Post Office offers Switchboard: its manifest (protocol section 1).

TRIGGERS are the events switchboard.events.emit sends; ACTIONS are run by
switchboard.actions (one handler per name). Types, keys and examples here are a
promise: switchboard.contract and the tests hold every event and answer to it.
Names are stable, because workflows store them. Titles, descriptions and help
are for people who build workflows, in plain English.
"""
from django.templatetags.static import static
from django.urls import reverse

from core.models import Organization

PROTOCOL = "1"
BUILDING = "post-office"
NAME = "Post Office"
TEXT_LIMIT = 4096  # Telegram's limit for one message
WAIT_SECONDS = 24 * 60 * 60  # how long a chat stays open: the conversation window (commands/conversation.py)
MAX_BUTTONS = 12
CHANNELS = [{"value": "email", "label": "Email"}, {"value": "telegram", "label": "Telegram"},
            {"value": "push", "label": "Push"}]


def field(key, type_, label, example, **extra):
    return {"key": key, "type": type_, "label": label, "example": example, **extra}


def param(key, type_, label, required=False, help="", **extra):
    out = {"key": key, "type": type_, "label": label, "required": required, **extra}
    if help:
        out["help"] = help
    return out


def person_fields(prefix="person."):
    return [
        field(prefix + "id", "string", "Person ID", "p_2041"),
        field(prefix + "name", "string", "Name", "Taras Melnyk"),
        field(prefix + "first_name", "string", "First name", "Taras"),
        field(prefix + "email", "string", "Email", "taras@example.com"),
        field(prefix + "language", "string", "Language", "uk"),
        field(prefix + "attributed_to", "string", "Signup attributed to", "olena.k@example.com"),
    ]


LIST_FIELDS = [
    field("list.slug", "string", "List", "newsletter"),
    field("list.name", "string", "List name", "Newsletter"),
    field("list.kind", "string", "Kind of list (campaign or app)", "campaign"),
    field("channel", "string", "Channel (email, telegram or push)", "email"),
]

TRIGGERS = [
    {
        "type": "telegram.command", "group": "Telegram", "targeted": True,
        "title": "Telegram command received",
        "description": "Starts when someone sends one of your bot's commands that is passed to this workflow. "
                       "Choose the workflow for each command in Post Office, under Commands.",
        "summary": "/{command} from {person.first_name}",
        "fields": [
            field("command", "string", "Command", "order"),
            field("text", "string", "Whole message", "/order 0142"),
            field("arguments", "string", "Text after the command", "0142"),
            field("conversation", "string", "Conversation", "log_9912"),
            field("bot", "string", "Bot", "MapleGroveBot"),
            field("connected", "bool", "The person is connected", True),
            *person_fields(),
            field("person.telegram_id", "string", "Telegram ID", "48213377"),
        ],
    },
    {
        "type": "telegram.connected", "group": "Telegram",
        "title": "Someone connected Telegram",
        "description": "Starts when a person connects their Telegram chat to one of your bots.",
        "summary": "{person.name} connected Telegram",
        "fields": [*person_fields(), field("person.telegram_id", "string", "Telegram ID", "48213377"),
                   field("bot", "string", "Bot", "MapleGroveBot")],
    },
    {
        "type": "telegram.disconnected", "group": "Telegram",
        "title": "Someone disconnected Telegram",
        "description": "Starts when a person disconnects their chat from a bot, or blocks the bot in Telegram.",
        "summary": "{person.name} disconnected Telegram",
        "fields": [*person_fields(), field("bot", "string", "Bot", "MapleGroveBot"),
                   field("reason", "string", "Why (disconnected or blocked)", "disconnected")],
    },
    {
        "type": "person.signed_up", "group": "Lists",
        "title": "Someone new signed up",
        "description": "Starts once when a new person signs up through the signup form or your website's own form, "
                       "after they confirm their email if you ask for that. \"Signup attributed to\" is whatever "
                       "was put in the signup link they used (often the email of the person who shared it), and is "
                       "empty when they used the plain link. Not for people who were already known.",
        "summary": "{person.email} signed up",
        "fields": [*person_fields(),
                   field("lists", "string", "Lists they joined", "Newsletter, Events"),
                   field("list_slugs", "string", "Lists they joined (short names)", "newsletter, events"),
                   field("how", "string", "How (signup_form or website)", "signup_form")],
    },
    {
        "type": "person.subscribed", "group": "Lists",
        "title": "Someone joined a list",
        "description": "Starts when a person starts getting a list on a channel: they signed up and confirmed, ticked it "
                       "on their preferences page, or staff or an app added them. Not for people brought in by an import.",
        "summary": "{person.email} joined {list.name}",
        "fields": [*person_fields(), *LIST_FIELDS],
    },
    {
        "type": "person.unsubscribed", "group": "Lists",
        "title": "Someone left a list",
        "description": "Starts when a person stops getting a list on a channel: they unsubscribed, or staff or an app "
                       "took them off.",
        "summary": "{person.email} left {list.name}",
        "fields": [*person_fields(), *LIST_FIELDS],
    },
    {
        "type": "email.bounced", "group": "Messages",
        "title": "An email bounced",
        "description": "Starts when an email comes back because the address does not work. Post Office stops emailing "
                       "that address until someone fixes it.",
        "summary": "Email to {person.email} bounced",
        "fields": [*person_fields(), field("subject", "string", "Subject of the email", "Your order is ready"),
                   field("reason", "string", "Reason", "The mailbox does not exist"),
                   field("message_id", "string", "Message ID", "m_81233")],
    },
    {
        "type": "message.failed", "group": "Messages",
        "title": "A message could not be delivered",
        "description": "Starts when an email, Telegram message or push notification to one person fails for good, "
                       "after any retries. A bounced email starts this too.",
        "summary": "{channel} to {person.email} failed",
        "fields": [*person_fields(), field("channel", "string", "Channel (email, telegram or push)", "telegram"),
                   field("subject", "string", "What was sent", "Your order is ready"),
                   field("reason", "string", "Reason", "Telegram says this person has blocked the bot"),
                   field("source", "string", "Where it came from (campaign, building, quick or system)", "building"),
                   field("message_id", "string", "Message ID", "m_81233")],
    },
    {
        "type": "campaign.sent", "group": "Campaigns",
        "title": "A campaign finished sending",
        "description": "Starts when the last message of a campaign has gone out (or failed).",
        "summary": "{campaign.name} went to {people} people",
        "fields": [
            field("campaign.id", "string", "Campaign ID", "cmp_88"),
            field("campaign.name", "string", "Campaign", "March newsletter"),
            field("campaign.url", "string", "Link to the campaign", "https://post.example.org/campaigns/cmp_88/"),
            field("channels", "string", "Channels", "email, telegram"),
            field("lists", "string", "Lists", "Newsletter, Events"),
            field("people", "int", "People it went to", 812),
            field("sent", "int", "Messages sent", 1004),
            field("failed", "int", "Messages that failed", 6),
        ],
    },
]

# --------------------------------------------------------------------------- actions

MARKS = "*bold*, _italic_ and [links](https://example.org) work."
CONVERSATION = param(
    "conversation", "string", "Conversation", True,
    "The chat to write in: the Conversation field of the Telegram command that started the workflow. "
    "It stays open for 24 hours after the command or the last answer.",
    from_trigger="conversation", max_length=40)
REPLACE = param(
    "replace", "string", "Put it in place of an earlier message", False,
    "The Message ID an earlier step in this chat gave. That message changes to this one instead of a new message "
    "arriving, the way a menu moves from one screen to the next.", max_length=40)
MESSAGE_ID = field("message_id", "string", "Message ID", "tgm_12")
EMAIL = param("email", "string", "Email", True, "The person's email address. People are matched by email.", max_length=254)
VARIABLES = param(
    "variables", "string", "Details for the template", False,
    "What the template's placeholders show, one per line, like:  order.number = 0142  (the name the template uses, "
    "an equals sign, the value). Leave empty when the template needs none.", long=True, max_length=8000)
LIST = param("list", "string", "List", True, "One of your lists in Post Office.", options="lists", max_length=80)
BUTTON_LABEL = param("button_label", "string", "Button label", False,
                     "Optional: a button under the message that opens a link. Needs the link below.", max_length=60)
BUTTON_URL = param("button_url", "string", "Button link", False, "Where the button leads, starting with https://.",
                   max_length=500)
GOING_ON = field("channels", "string", "Channels it is going out on", "email, telegram")

ACTIONS = [
    # ----- Telegram: talking in the chat a command came from
    {
        "name": "telegram.reply", "kind": "action", "group": "Telegram",
        "title": "Reply in the chat",
        "description": "Sends a message to the person who sent the command, in the same chat.",
        "params": [CONVERSATION, param("text", "string", "Message", True, MARKS, long=True, max_length=TEXT_LIMIT), REPLACE],
        "output": [MESSAGE_ID],
    },
    {
        "name": "telegram.menu", "kind": "action", "group": "Telegram",
        "title": "Send buttons and wait for a choice",
        "description": "Sends a message with buttons under it and waits, up to 24 hours, for the person to press one. "
                       "The workflow carries on down the path of the button they pressed.",
        "branches": {"param": "buttons", "label": "Buttons", "item": "Button", "max": MAX_BUTTONS,
                     "also": [{"key": "timeout", "label": "No answer"}]},
        "waits": {"seconds": WAIT_SECONDS},
        "params": [
            CONVERSATION,
            param("text", "string", "Message", True, "The question above the buttons. " + MARKS, long=True,
                  max_length=TEXT_LIMIT),
            param("side_by_side", "bool", "Two buttons to a row", False,
                  "Off: one button per row, best for longer labels.", default=False),
            REPLACE,
        ],
        "output": [MESSAGE_ID, field("choice", "string", "Button pressed", "My last order"),
                   field("value", "string", "Button's code", "c4f1a2")],
    },
    {
        "name": "telegram.question", "kind": "action", "group": "Telegram",
        "title": "Ask a question and wait for the answer",
        "description": "Sends a message and waits, up to 24 hours, for the person to type an answer. Their next message "
                       "in the chat is the answer. A new command, or a newer question or buttons, ends the wait.",
        "waits": {"seconds": WAIT_SECONDS},
        "params": [CONVERSATION, param("text", "string", "Question", True, MARKS, long=True, max_length=TEXT_LIMIT),
                   REPLACE],
        "output": [MESSAGE_ID, field("answer", "string", "Their answer", "0142")],
    },
    # ----- Messages to one person
    {
        "name": "email.send", "kind": "action", "group": "Messages",
        "title": "Send an email",
        "description": "Sends one person a plain email with your subject and text, in your organization's look. "
                       "No template needed. It goes out from the sender for app messages. The step fails, saying "
                       "why, when the email cannot be sent (the address bounced before, or no sender is set up).",
        "params": [
            EMAIL,
            param("first_name", "string", "First name", False, "Used when this person is new to Post Office.", max_length=120),
            param("subject", "string", "Subject", True, max_length=150),
            param("text", "string", "Text", True, "Leave an empty line between paragraphs. " + MARKS, long=True,
                  max_length=10000),
            BUTTON_LABEL, BUTTON_URL,
        ],
        "output": [field("message_id", "string", "Message ID", "qm_311")],
    },
    {
        "name": "message.send_template", "kind": "action", "group": "Messages",
        "title": "Send a message from a template",
        "description": "Sends one person an app message template, by email and by Telegram where the template has "
                       "both and the person can be reached, in their language. The step fails, saying why, when "
                       "they cannot be reached at all.",
        "params": [
            param("template", "string", "Template", True, "One of the app message templates in Post Office.",
                  options="templates", max_length=120),
            EMAIL,
            param("first_name", "string", "First name", False, "Used when this person is new to Post Office.", max_length=120),
            VARIABLES,
        ],
        "output": [field("message_id", "string", "Message ID", "m_81233"), GOING_ON],
    },
    {
        "name": "notification.send", "kind": "action", "group": "Messages",
        "title": "Send a notification to a person",
        "description": "Sends one person a short message by Telegram, by email, or by both. They must already be "
                       "known to Post Office. The step fails, saying why, when they cannot be reached that way "
                       "(for example, they have not connected Telegram).",
        "params": [
            EMAIL,
            param("text", "string", "Message", True, MARKS + " In an email the first line becomes the subject.",
                  long=True, max_length=TEXT_LIMIT),
            param("channel", "string", "Send it by", False, default="telegram",
                  choices=[{"value": "telegram", "label": "Telegram"}, {"value": "email", "label": "Email"},
                           {"value": "all", "label": "Email and Telegram, whichever they use"}]),
            BUTTON_LABEL, BUTTON_URL,
        ],
        "output": [field("message_id", "string", "Message ID", "qm_311"), GOING_ON],
    },
    # ----- Messages to lists
    {
        "name": "notification.send_list", "kind": "action", "group": "Lists",
        "title": "Send a notification to a list",
        "description": "Sends everyone on a list a short message. To a newsletter list it counts as a newsletter: "
                       "only people who subscribed on that channel get it. Push reaches a list an app's "
                       "notifications are connected to.",
        "params": [
            LIST,
            param("text", "string", "Message", True, MARKS + " In an email the first line becomes the subject.",
                  long=True, max_length=TEXT_LIMIT),
            param("channel", "string", "Send it by", False, default="all",
                  choices=[{"value": "all", "label": "Every channel they use"}, *CHANNELS]),
            BUTTON_LABEL, BUTTON_URL,
        ],
        "output": [field("message_id", "string", "Message ID", "qm_311"),
                   field("recipients", "int", "Messages on their way", 212)],
    },
    {
        "name": "campaign.send", "kind": "action", "group": "Lists",
        "title": "Send a newsletter to lists",
        "description": "Makes a campaign from one of your campaign templates and sends it to one or more lists, to "
                       "the people subscribed there. It can also be left as a draft for staff to check and send.",
        "params": [
            param("template", "string", "Campaign template", True, "One of the campaign templates in Post Office.",
                  options="campaign_templates", max_length=120),
            LIST,
            param("more_lists", "string", "More lists", False,
                  "Other lists to send to as well: their short names (as in the List dropdown's brackets), "
                  "separated by commas.", max_length=500),
            param("channel", "string", "Send it by", False, default="email",
                  choices=[{"value": "email", "label": "Email"}, {"value": "telegram", "label": "Telegram"},
                           {"value": "email_telegram", "label": "Email and Telegram"},
                           {"value": "all", "label": "Email, Telegram and push"}]),
            param("name", "string", "Name of the campaign", False, "Shown in Post Office. Without one, the template's name.",
                  max_length=200),
            param("send", "string", "When", False, default="now",
                  choices=[{"value": "now", "label": "Send it now"},
                           {"value": "draft", "label": "Leave a draft for staff to send"}]),
            VARIABLES,
        ],
        "output": [
            field("campaign_id", "string", "Campaign ID", "cmp_88"),
            field("state", "string", "State (draft, scheduled, sending or sent)", "sending"),
            field("started", "bool", "It is being sent", True),
            field("problems", "string", "Why it stayed a draft", "Nothing is written in English yet"),
            field("url", "string", "Link to the campaign", "https://post.example.org/campaigns/cmp_88/"),
        ],
    },
    {
        "name": "list.members", "kind": "lookup", "group": "Lists",
        "title": "Get the people on a list",
        "description": "Finds everyone subscribed to a list on at least one channel, so a workflow can go through "
                       "them one by one. At most 200 people; Count says how many there are in all.",
        "params": [LIST],
        "output": [
            field("found", "bool", "The list has people", True),
            field("count", "int", "People on the list", 212),
            field("people", "list", "People", [{"person_id": "p_2041", "name": "Taras Melnyk", "first_name": "Taras",
                                               "email": "taras@example.com", "language": "uk",
                                               "channels": "email, telegram"}],
                  items=[field("person_id", "string", "Person ID", "p_2041"),
                         field("name", "string", "Name", "Taras Melnyk"),
                         field("first_name", "string", "First name", "Taras"),
                         field("email", "string", "Email", "taras@example.com"),
                         field("language", "string", "Language", "uk"),
                         field("channels", "string", "Channels they get this list on", "email, telegram")]),
        ],
    },
    {
        "name": "list.add", "kind": "action", "group": "Lists",
        "title": "Add a person to a list",
        "description": "Puts a person on a list, adding them to Post Office if they are new. Someone who "
                       "unsubscribed from a newsletter list is never put back: only they can come back.",
        "params": [
            LIST, EMAIL,
            param("first_name", "string", "First name", False, max_length=120),
            param("last_name", "string", "Last name", False, max_length=120),
            param("language", "string", "Language", False, "For a new person, like en or uk. Without it, your default "
                  "language.", options="languages", max_length=16),
            param("channel", "string", "Channel", False, default="email", choices=CHANNELS[:2]),
            param("consent", "string", "What they agreed to", False,
                  "Newsletter lists only, and required for them: the words the person said yes to, such as the tick "
                  "box on your form (\"Send me the monthly newsletter\"). Post Office keeps it as proof of consent. "
                  "Without it Post Office refuses, because the law asks for that yes. Lists kept by an app need none.",
                  long=True, max_length=2000),
        ],
        "output": [
            field("person_id", "string", "Person ID", "p_2041"),
            field("added", "bool", "They get this list now", True),
            field("state", "string", "Where they stand (on or off)", "on"),
            field("reason", "string", "Why they were not added", "They unsubscribed from this list"),
        ],
    },
    {
        "name": "list.remove", "kind": "action", "group": "Lists",
        "title": "Remove a person from a list",
        "description": "Takes a person off a list, on one channel or on all of them. Nothing happens when they were "
                       "not on it.",
        "params": [
            LIST, EMAIL,
            param("channel", "string", "Channel", False, default="all",
                  choices=[{"value": "all", "label": "Every channel"}, *CHANNELS]),
        ],
        "output": [field("found", "bool", "Post Office knows this person", True),
                   field("person_id", "string", "Person ID", "p_2041"),
                   field("removed", "bool", "They were on the list", True)],
    },
    # ----- People
    {
        "name": "person.find", "kind": "lookup", "group": "People",
        "title": "Find a person",
        "description": "Looks a person up by email (or by their Person ID) and says how they can be reached and "
                       "which lists they get.",
        "params": [
            param("email", "string", "Email", False, "The person's email address.", max_length=254),
            param("person_id", "string", "Person ID", False, "Instead of the email: an ID Post Office gave, like p_2041.",
                  max_length=40),
        ],
        "output": [
            field("found", "bool", "Found", True),
            field("person_id", "string", "Person ID", "p_2041"),
            field("name", "string", "Name", "Taras Melnyk"),
            field("first_name", "string", "First name", "Taras"),
            field("last_name", "string", "Last name", "Melnyk"),
            field("email", "string", "Email", "taras@example.com"),
            field("language", "string", "Language", "uk"),
            field("attributed_to", "string", "Signup attributed to", "olena.k@example.com"),
            field("email_works", "bool", "Email can reach them", True),
            field("telegram_connected", "bool", "Telegram is connected", True),
            field("push_connected", "bool", "Has push notifications in an app", False),
            field("preferences_url", "string", "Link to their preferences page", "https://post.example.org/p/abc123"),
            field("telegram_connect_url", "string", "Link that connects their Telegram",
                  "https://t.me/MapleGroveBot?start=abc123"),
            field("count", "int", "Lists they get", 2),
            field("lists", "list", "Lists they get",
                  [{"list": "newsletter", "name": "Newsletter", "kind": "campaign", "channels": "email, telegram"}],
                  items=[field("list", "string", "List", "newsletter"), field("name", "string", "List name", "Newsletter"),
                         field("kind", "string", "Kind of list (campaign or app)", "campaign"),
                         field("channels", "string", "Channels they get it on", "email, telegram")]),
        ],
    },
    {
        "name": "person.ensure", "kind": "action", "group": "People",
        "title": "Add or update a person",
        "description": "Makes sure Post Office knows this person: adds them if they are new, otherwise fills in "
                       "their name. It does not subscribe them to anything.",
        "params": [
            EMAIL,
            param("first_name", "string", "First name", False, max_length=120),
            param("last_name", "string", "Last name", False, max_length=120),
            param("language", "string", "Language", False, "For a new person, like en or uk. Someone already known "
                  "keeps the language they chose.", options="languages", max_length=16),
        ],
        "output": [field("person_id", "string", "Person ID", "p_2041"),
                   field("created", "bool", "They are new", False)],
    },
    {
        "name": "person.unsubscribe", "kind": "action", "group": "People",
        "title": "Unsubscribe a person from all news",
        "description": "Turns off every newsletter list for a person, on every channel. Messages about things they "
                       "did (an order, a shift) still arrive.",
        "params": [EMAIL],
        "output": [field("found", "bool", "Post Office knows this person", True),
                   field("person_id", "string", "Person ID", "p_2041"),
                   field("stopped", "int", "Subscriptions turned off", 3)],
    },
]

OPTIONS = ("templates", "campaign_templates", "lists", "languages")


def trigger(event_type):
    return next((t for t in TRIGGERS if t["type"] == event_type), None)


def action(name):
    return next((a for a in ACTIONS if a["name"] == name), None)


def build(request):
    """The manifest as served at /.well-known/switchboard: absolute addresses from the request's host."""
    def absolute(path):
        return request.build_absolute_uri(path)

    api_base = absolute(reverse("switchboard:ping")).rstrip("/")
    return {
        "protocol": PROTOCOL,
        "building": BUILDING,
        "name": NAME,
        "instance": Organization.get().name or NAME,
        "icon": absolute(static("img/icon.svg")),
        "authorize_url": absolute(reverse("switchboard:authorize")),
        "token_url": absolute(reverse("switchboard:token")),
        "api_base": api_base,
        "triggers": TRIGGERS,
        "actions": [{**a, "method": "POST", "path": f"/actions/{a['name']}"} for a in ACTIONS],
    }
