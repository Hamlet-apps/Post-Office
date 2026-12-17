"""Bounce notices: the emails a mail server sends back when a message did not arrive.

Handing an email to the mail server only means it was accepted. When delivery
fails later (no such address, a domain that takes no email, a full mailbox for
good), the server writes a delivery status notification (RFC 3464) to the
sender's own inbox. Post Office reads that inbox over IMAP (Gmail: the same app
password it sends with; another server: the inbox server set on the sender) and,
for each permanent failure:

- the email in the Outbox becomes failed, "did not arrive", with the server's reason;
- the person's address is marked bounced, so nothing more is sent to it.

Notices are matched to an email by its Message-ID, which carries the message's
token (``po-<token>``); notices about emails sent before that are matched by the
address and time instead. Messages in the inbox are only read, never moved or
marked read. Runs every ten minutes (CELERY_BEAT_SCHEDULE) and from the sender's
"Check for bounces" button.
"""
import datetime
import email
import imaplib
import logging
import re
from email import policy
from email.utils import parsedate_to_datetime

from django.utils import timezone
from django.utils.translation import gettext as _

logger = logging.getLogger(__name__)

GMAIL_IMAP = "imap.gmail.com"
LOOK_BACK_DAYS = 14
MAX_NOTICES = 300
TIMEOUT = 20
TOKEN_RE = re.compile(r"\.po-([A-Za-z0-9_-]{8,64})@")


def message_id(token, domain):
    """The Message-ID an email goes out with, so a bounce notice can be matched to it."""
    from email.utils import make_msgid
    return make_msgid(idstring=f"po-{token}", domain=domain)


def imap_host(sender):
    if sender.kind == "gmail":
        return GMAIL_IMAP
    return (sender.imap_host or "").strip()


# --------------------------------------------------------------------------- reading a notice

def _text(part):
    try:
        payload = part.get_payload(decode=True)
    except Exception:  # noqa: BLE001
        payload = None
    if payload is None:
        payload = part.get_payload()
        return payload if isinstance(payload, str) else ""
    return payload.decode(part.get_content_charset() or "utf-8", errors="replace")


def _status_blocks(part):
    """The field blocks of a message/delivery-status part: the per-message one, then one per recipient."""
    payload = part.get_payload()
    if isinstance(payload, list):  # the email package parsed it into header blocks
        return [dict((k.lower(), str(v)) for k, v in block.items()) for block in payload]
    blocks, current = [], {}
    for line in _text(part).splitlines() + [""]:
        if not line.strip():
            if current:
                blocks.append(current)
                current = {}
            continue
        if line[:1] in " \t" and current:
            last = list(current)[-1]
            current[last] += " " + line.strip()
            continue
        name, _sep, value = line.partition(":")
        current[name.strip().lower()] = value.strip()
    return blocks


def _address(value):
    """'rfc822; olena@example.com' -> 'olena@example.com'."""
    value = (value or "").split(";", 1)[-1].strip().strip("<>").strip()
    return value.lower()


def parse(raw):
    """What a bounce notice says: [{"recipient", "token", "reason"}] for each permanent failure.

    Returns [] for anything that is not a delivery status notification, and for
    delays (the server is still trying)."""
    msg = email.message_from_bytes(raw, policy=policy.default) if isinstance(raw, bytes) else raw
    if msg.get_content_type() != "multipart/report":
        return []
    failures, original_ids = [], []
    for part in msg.walk():
        kind = part.get_content_type()
        if kind == "message/delivery-status":
            for block in _status_blocks(part)[1:] or _status_blocks(part):
                action = block.get("action", "").lower()
                status = block.get("status", "")
                if action != "failed" and not status.startswith("5"):
                    continue
                if not block.get("final-recipient") and not block.get("original-recipient"):
                    continue
                reason = block.get("diagnostic-code", "").split(";", 1)[-1].strip() or status
                failures.append({"recipient": _address(block.get("final-recipient") or block.get("original-recipient")),
                                 "reason": " ".join(reason.split())[:500]})
        elif kind in ("message/rfc822", "text/rfc822-headers", "message/rfc822-headers"):
            payload = part.get_payload()
            if isinstance(payload, list) and payload:
                original_ids.append(str(payload[0].get("Message-ID", "")))
            else:
                found = re.search(r"^Message-ID:\s*(\S+)", _text(part), re.I | re.M)
                if found:
                    original_ids.append(found.group(1))
    token = ""
    if isinstance(raw, bytes):
        whole = raw.decode("utf-8", "replace")
    else:
        try:
            whole = msg.as_string()
        except Exception:  # noqa: BLE001
            whole = ""
    for value in original_ids + [whole]:
        found = TOKEN_RE.search(value or "")
        if found:
            token = found.group(1)
            break
    for failure in failures:
        failure["token"] = token
    return failures


# --------------------------------------------------------------------------- applying it

def _find_message(sender, failure, when):
    from delivery.models import Message
    emails = Message.objects.filter(channel="email", state__in=Message.DELIVERED_STATES)
    if failure["token"]:
        return emails.filter(token=failure["token"]).first()
    if not failure["recipient"]:
        return None
    # A notice about an email sent before Message-IDs carried the token: the latest one to that
    # address from this sender in the three days before the notice.
    window = emails.filter(sender=sender, person__email__iexact=failure["recipient"], sent_at__lte=when,
                           sent_at__gte=when - datetime.timedelta(days=3))
    return window.order_by("-sent_at").first()


def apply(sender, failure, when):
    """Mark the email the notice is about as not arrived. Returns True when it changed something."""
    from people.models import Person
    message = _find_message(sender, failure, when)
    if message is None:
        return False
    reason = failure["reason"] or _("no reason given")
    message.state = "failed"
    message.error = _("Did not arrive: the mail server sent it back (%(reason)s)") % {"reason": reason}
    message.save(update_fields=["state", "error", "updated_at"])
    if message.person_id and message.source != "system":
        Person.objects.filter(pk=message.person_id).update(email_state="bounced", updated_at=timezone.now())
    from switchboard import hooks
    hooks.email_bounced(message, reason)
    hooks.message_failed(message)
    return True


# --------------------------------------------------------------------------- the inbox

def _connect(sender, host):
    box = imaplib.IMAP4_SSL(host, 993, timeout=TIMEOUT)
    box.login(sender.username or sender.from_email, sender.password)
    return box


def check(sender, days=LOOK_BACK_DAYS):
    """Read the sender's inbox for bounce notices from the last ``days`` days. Returns how many
    emails turned out not to have arrived. Raises OSError/imaplib.IMAP4.error when it cannot read it."""
    host = imap_host(sender)
    if not host:
        return 0
    since = (timezone.now() - datetime.timedelta(days=days)).strftime("%d-%b-%Y")
    box = _connect(sender, host)
    changed = 0
    try:
        box.select("INBOX", readonly=True)
        status, data = box.search(None, f'(SINCE {since} OR OR FROM "mailer-daemon" FROM "postmaster" '
                                        f'HEADER Content-Type "multipart/report")')
        ids = (data[0] or b"").split()[-MAX_NOTICES:] if status == "OK" else []
        for num in ids:
            status, parts = box.fetch(num, "(BODY.PEEK[])")
            raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), None)
            if status != "OK" or not raw:
                continue
            try:
                notice = email.message_from_bytes(raw, policy=policy.default)
                when = parsedate_to_datetime(str(notice["Date"])) if notice["Date"] else timezone.now()
                if timezone.is_naive(when):
                    when = timezone.make_aware(when, datetime.timezone.utc)
                for failure in parse(notice):
                    changed += apply(sender, failure, when)
            except Exception:  # noqa: BLE001 - one odd message never stops the rest
                logger.warning("Could not read a bounce notice for %s", sender.from_email, exc_info=True)
    finally:
        try:
            box.logout()
        except Exception:  # noqa: BLE001
            pass
    return changed


def check_all():
    """Every sender whose inbox Post Office can read. Keeps when it last looked and what went wrong."""
    from .models import EmailSender
    total = 0
    for sender in EmailSender.objects.all():
        if not imap_host(sender):
            continue
        try:
            total += check(sender)
            EmailSender.objects.filter(pk=sender.pk).update(bounces_checked_at=timezone.now(), bounce_error="")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not check bounces for %s", sender.from_email, exc_info=True)
            EmailSender.objects.filter(pk=sender.pk).update(bounces_checked_at=timezone.now(),
                                                            bounce_error=describe(exc))
    return total


def describe(exc):
    text = str(exc.args[0] if getattr(exc, "args", None) else exc)
    if isinstance(text, bytes):
        text = text.decode(errors="replace")
    if "AUTHENTICATIONFAILED" in text.upper() or "Invalid credentials" in text:
        return _("The inbox did not accept the password, so bounces can't be read.")
    return _("Could not read the inbox: %(error)s") % {"error": text[:200]}
