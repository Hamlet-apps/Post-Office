"""Passing a command on to its target (spec section 12).

A web address: Post Office is a plain proxy. It builds the request the owner
described, waits up to 10 seconds and hands back whatever answer comes.

    values = build_values("shifts", "/shifts saturday", person=person, bot=bot, chat_id=48213377, log=log)
    result = send(command, values)        # ForwardResult(outcome, reply_text, ...)

A Switchboard workflow: Post Office sends the "Telegram command received" event
for that one workflow and waits up to 10 seconds to hear whether it started
(`send_to_switchboard`). The workflow answers in the chat through its own steps
(switchboard/actions.py), so there is no reply text to hand back.

`forward(...)` at the bottom chooses between the two on `Command.target`.

Header values are secrets: they are stored encrypted, decrypted only to build
the outgoing request, and never written to a log or an error message.
"""
import ipaddress
import html as html_lib
import json
import logging
import re
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

import httpx
from django.conf import settings
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.fields import decrypt, encrypt, mask

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
NO_BODY_METHODS = ("GET", "DELETE")
TELEGRAM_TEXT_LIMIT = 4096

# (placeholder, label on the insert button, sample value for the preview)
PLACEHOLDERS = [
    ("command", gettext_lazy("command"), "feedback"),
    ("text", gettext_lazy("full text"), "/feedback more parking please"),
    ("arguments", gettext_lazy("arguments"), "more parking please"),
    ("person.first_name", gettext_lazy("first name"), "Taras"),
    ("person.language", gettext_lazy("language"), "uk"),
    ("person.id", gettext_lazy("person id"), "p_2041"),
    ("person.telegram_id", gettext_lazy("Telegram id"), "48213377"),
    ("bot", gettext_lazy("bot"), "MapleGroveBot"),
]
# Two extra placeholders the suggested default body needs: the arguments as a
# JSON list (inserted as JSON, not as a string) and the address for more messages
# (conversation.py).
RAW_JSON_PLACEHOLDERS = ("arguments.list",)

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-z_.]+)\s*\}\}")

# The standard payload: the suggested default body for a web address.
DEFAULT_BODY = """{
  "command": "{{command}}",
  "text": "{{text}}",
  "arguments": {{arguments.list}},
  "bot": "{{bot}}",
  "person": {"id": "{{person.id}}", "first_name": "{{person.first_name}}", "language": "{{person.language}}", "telegram_id": {{person.telegram_id}}},
  "messages_url": "{{messages_url}}"
}"""


class TargetRefused(Exception):
    """The address is not one Post Office will call. The message is safe to show to staff."""


@dataclass
class PreparedRequest:
    method: str
    url: str
    headers: dict = field(default_factory=dict)  # decrypted values: never log or display
    body: str = ""

    def display(self, masked=True):
        """The request as text for the preview. Header values are masked unless told otherwise."""
        lines = [f"{self.method} {self.url}"]
        for name, value in self.headers.items():
            lines.append(f"{name}: {mask(value) if masked else value}")
        if self.body:
            lines += ["", self.body]
        return "\n".join(lines)


@dataclass
class ForwardResult:
    outcome: str  # answered, no_answer or error (CommandLog.result values)
    reply_text: str = ""  # what to send to the person; empty sends nothing
    status: int = 0
    detail: str = ""  # a plain-language reason for staff; never holds header values
    duration_ms: int = 0

    @property
    def ok(self):
        return self.outcome == "answered"


# --------------------------------------------------------------------------- values

def split_arguments(text):
    """'/name@Bot arg1 arg2' -> (command, arguments string, arguments list)."""
    text = (text or "").strip()
    head, _sep, rest = text.partition(" ")
    if "\n" in head:  # "/name\nmore" counts the rest as arguments too
        head, _nl, tail = head.partition("\n")
        rest = (tail + " " + rest).strip()
    name = head[1:] if head.startswith("/") else head
    name = name.split("@", 1)[0].lower()
    rest = rest.strip()
    return name, rest, rest.split()


def messages_url(log):
    from .conversation import messages_url as url  # conversation imports this module

    return url(log)


def build_values(command, text, *, person=None, bot=None, chat_id=None, log=None, first_name="", language=""):
    """The placeholder values for one incoming message.

    `person` is a people.Person or None (an unknown chat). `first_name` and
    `language` fill in for an unknown person (the test button uses them).
    """
    _name, arguments, argument_list = split_arguments(text)
    return {
        "command": command,
        "text": text,
        "arguments": arguments,
        "arguments.list": argument_list,
        "person.id": person.public_id if person is not None else "",
        "person.first_name": (person.first_name if person is not None else first_name) or "",
        "person.language": (person.language_code if person is not None else language) or "",
        "person.telegram_id": chat_id if chat_id is not None else "",
        "bot": (bot.username or bot.name) if bot is not None else "",
        "messages_url": messages_url(log),
    }


def sample_values(command_name="feedback", bot=None):
    """Values for the live preview: the mockup's sample person, Taras."""
    name = command_name or "feedback"
    values = build_values(name, f"/{name} more parking please", bot=bot, chat_id=48213377,
                          first_name="Taras", language="uk")
    values["person.id"] = "p_2041"
    if bot is None:
        values["bot"] = "MapleGroveBot"
    return values


def standard_payload(values):
    """The standard payload as a dict (spec section 12)."""
    telegram_id = values.get("person.telegram_id")
    return {
        "command": values.get("command", ""),
        "text": values.get("text", ""),
        "arguments": values.get("arguments.list", []),
        "bot": values.get("bot", ""),
        "person": {
            "id": values.get("person.id", ""),
            "first_name": values.get("person.first_name", ""),
            "language": values.get("person.language", ""),
            "telegram_id": telegram_id if telegram_id != "" else None,
        },
        "messages_url": values.get("messages_url", ""),
    }


# --------------------------------------------------------------------------- filling in

def _as_text(value):
    if isinstance(value, (list, tuple)):
        return " ".join(str(v) for v in value)
    return "" if value is None else str(value)


def fill(template, values, mode="raw"):
    """Replace {{name}} placeholders.

    mode "url":  each value is URL-encoded (for the address)
    mode "json": each value is JSON-escaped, to sit inside a JSON string (or as a bare number)
    mode "raw":  values go in as they are
    Unknown names are left alone so a typing mistake shows up in the preview.
    """
    def replace(match):
        name = match.group(1)
        if name not in values:
            return match.group(0)
        value = values[name]
        if mode == "url":
            return quote(_as_text(value), safe="")
        if mode == "json":
            if name in RAW_JSON_PLACEHOLDERS:
                return json.dumps(value, ensure_ascii=False)
            return json.dumps(_as_text(value), ensure_ascii=False)[1:-1]
        return _as_text(value)

    return _PLACEHOLDER_RE.sub(replace, template or "")


def looks_like_json(body, headers=None):
    for name, value in (headers or {}).items():
        if name.lower() == "content-type":
            return "json" in (value or "").lower()
    return (body or "").lstrip()[:1] in ("{", "[")


# --------------------------------------------------------------------------- headers

def plain_headers(stored):
    """Stored header rows -> {name: decrypted value}. For building the request only."""
    out = {}
    for row in stored or []:
        name = (row.get("name") or "").strip()
        if name:
            out[name] = decrypt(row.get("value") or "")
    return out


def store_headers(rows, existing=None):
    """Form rows -> header rows ready to save, with every value encrypted.

    rows: [{"name": ..., "value": ..., "orig": index into `existing` or None}].
    A saved header is shown masked; a row that comes back with an empty or
    still-masked value keeps the value it had.
    """
    existing = existing or []
    out = []
    for row in rows:
        name = (row.get("name") or "").strip()
        if not name or not _HEADER_NAME_RE.match(name):
            continue
        value = row.get("value") or ""
        orig = row.get("orig")
        if value in ("", mask("x")) and isinstance(orig, int) and 0 <= orig < len(existing):
            stored = existing[orig].get("value") or ""
            if stored and not stored.startswith("fernet:"):
                stored = encrypt(stored)
        else:
            stored = encrypt(value.replace("\r", "").replace("\n", ""))
        out.append({"name": name, "value": stored})
    return out


_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+$")


# --------------------------------------------------------------------------- the request

def build_request(command, values):
    """The exact request for these values. `command` is a Command (saved or not)."""
    method = (command.method or "POST").upper()
    headers = plain_headers(command.headers)
    body = ""
    if method not in NO_BODY_METHODS and command.body:
        body = fill(command.body, values, "json" if looks_like_json(command.body, headers) else "raw")
    return PreparedRequest(method=method, url=fill((command.url or "").strip(), values, "url"), headers=headers, body=body)


def check_address(url):
    """Refuse addresses Post Office must not call. Raises TargetRefused.

    Loopback and link-local addresses are refused unless ALLOW_PRIVATE_TARGETS
    is set: the host is resolved and every address it has is checked.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise TargetRefused(_("This is not a web address."))
    if parts.scheme not in ("http", "https") or not host:
        raise TargetRefused(_("The address must start with https:// or http://."))
    if getattr(settings, "ALLOW_PRIVATE_TARGETS", False):
        return
    try:
        infos = socket.getaddrinfo(host, port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise TargetRefused(_("This address could not be found. Check the spelling."))
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        except ValueError:
            continue
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None:
            ip = mapped
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            raise TargetRefused(_(
                "This address points at this server or its local network link, so Post Office will not call it. "
                "If that is what you want, set ALLOW_PRIVATE_TARGETS=1."
            ))


# Fields a reply is looked for in when no reply field is set (n8n, Make, Zapier and hand-written
# endpoints use these names), at the top of the answer or in its first item.
COMMON_REPLY_FIELDS = ("reply", "text", "message", "answer", "output", "response", "result")


def extract_reply(response_text, reply_path, content_type=""):
    """Pick the reply out of an answer. Returns (text, note).

    Any answer works:
    - plain text (or HTML, which is reduced to its text) is sent as it is,
      whether or not a reply field is set;
    - JSON with a reply field set: that field, also inside the first item of a
      list (n8n answers with a list of items). A missing field sends nothing;
    - JSON without one: a bare string or number, else the first of the common
      reply fields, else the JSON itself.
    The note says, for staff, why nothing would be sent; it is empty otherwise.
    """
    text = response_text or ""
    if not text.strip():
        return "", _("The answer was empty.")
    try:
        node = json.loads(text)
    except ValueError:
        if "html" in (content_type or "").lower():
            text = _html_to_text(text)
        return text, ""
    path = (reply_path or "").strip()
    if path:
        for part in path.split("."):
            node = _step(node, part)
            if node is _MISSING:
                return "", _('The answer has no "%(path)s" field, so there was nothing to send.') % {"path": path}
    else:
        node = _guess(node)
    if node is None or node is False or node == "":
        return "", _("The answer was empty.")
    if isinstance(node, (dict, list)):
        return json.dumps(node, ensure_ascii=False), ""
    return str(node), ""


_MISSING = object()


def _step(node, part):
    if isinstance(node, list) and not part.isdigit() and node:
        node = node[0]  # a list of items: look in the first
    if isinstance(node, dict) and part in node:
        return node[part]
    if isinstance(node, list) and part.isdigit() and int(part) < len(node):
        return node[int(part)]
    return _MISSING


def _guess(node):
    if isinstance(node, list) and len(node) == 1:
        node = node[0]
    if isinstance(node, dict):
        for name in COMMON_REPLY_FIELDS:
            if isinstance(node.get(name), (str, int, float)) and not isinstance(node.get(name), bool):
                return node[name]
    return node


def _html_to_text(markup):
    markup = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6])>", "\n", markup)
    plain = html_lib.unescape(re.sub(r"<[^>]+>", "", markup))
    return re.sub(r"\n\s*\n+", "\n\n", plain).strip()


def send(command, values, timeout=TIMEOUT_SECONDS):
    """Call the command's web address and read the answer. Never raises."""
    started = time.monotonic()

    def done(outcome, **kwargs):
        return ForwardResult(outcome=outcome, duration_ms=int((time.monotonic() - started) * 1000), **kwargs)

    request = build_request(command, values)
    try:
        check_address(request.url)
    except TargetRefused as exc:
        return done("error", detail=str(exc))
    try:
        response = httpx.request(
            request.method, request.url, headers=request.headers,
            content=request.body.encode("utf-8") if request.body else None,
            timeout=timeout, follow_redirects=False,
        )
    except httpx.TimeoutException:
        return done("no_answer", detail=_("No answer within %(seconds)s seconds.") % {"seconds": timeout})
    except httpx.HTTPError as exc:
        # Only the kind of failure: the exception text can repeat request details.
        logger.info("Command /%s: could not reach its address (%s)", command.name, exc.__class__.__name__)
        return done("error", detail=_("Could not connect to the address."))
    except Exception as exc:  # a malformed address or header
        logger.info("Command /%s: the request could not be sent (%s)", command.name, exc.__class__.__name__)
        return done("error", detail=_("The request could not be sent. Check the address and the headers."))
    status = response.status_code
    if not 200 <= status < 300:
        return done("error", status=status, detail=_("The address answered with an error (status %(status)s).") % {"status": status})
    text, note = extract_reply(response.text, command.reply_path, response.headers.get("content-type", ""))
    text = text.strip()
    if len(text) > TELEGRAM_TEXT_LIMIT:
        text = text[:TELEGRAM_TEXT_LIMIT - 1].rstrip() + "…"
    return done("answered", status=status, reply_text=text, detail="" if text else note)


# --------------------------------------------------------------------------- Switchboard

def command_event(values, person=None, log=None, connected=None):
    """What a workflow gets: the data of the telegram.command trigger (switchboard/manifest.py)."""
    from switchboard.events import person_data

    telegram_id = values.get("person.telegram_id")
    who = person_data(person, telegram_id="" if telegram_id in ("", None) else str(telegram_id))
    if person is None:  # a chat that is not connected: what Telegram said about them
        who["first_name"] = who["name"] = values.get("person.first_name", "") or ""
        who["language"] = values.get("person.language", "") or ""
    return {
        "command": values.get("command", ""),
        "text": values.get("text", ""),
        "arguments": values.get("arguments", ""),
        "conversation": log.public_id if log is not None else "log_0",
        "bot": values.get("bot", ""),
        "connected": (person is not None) if connected is None else bool(connected),
        "person": who,
    }


def send_to_switchboard(command, values, person=None, log=None, timeout=TIMEOUT_SECONDS):
    """Start the command's workflow and say whether it did start. Never raises."""
    from switchboard import events

    started = time.monotonic()
    outcome = events.send_command(command.connection, command.workflow_id, command_event(values, person, log),
                                  subject=events.person_subject(person), timeout=timeout)
    duration = int((time.monotonic() - started) * 1000)
    if outcome.started:
        return ForwardResult("answered", status=outcome.status, duration_ms=duration)
    return ForwardResult("no_answer" if outcome.timed_out else "error", status=outcome.status, detail=outcome.detail,
                         duration_ms=duration)


def forward(command, values, timeout=TIMEOUT_SECONDS, person=None, log=None):
    """Pass a command to its target: a Switchboard workflow or a web address."""
    if command.target == "switchboard":
        return send_to_switchboard(command, values, person=person, log=log, timeout=timeout)
    return send(command, values, timeout=timeout)
