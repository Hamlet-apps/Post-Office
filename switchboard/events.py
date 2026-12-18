"""Sending events to the connected Switchboards (protocol section 4).

    emit("email.bounced", {"person": {...}, "reason": "..."}, subject=person_subject(person))

Each event is posted, signed, to every connection's webhook address after the
database transaction commits and off the request thread. A delivery that fails
is tried again (about 5 s, 30 s, 2 min and 10 min later, five times in all) by
the beat task switchboard.tasks.deliver_due; every try is kept in the delivery
log (Delivery), which the settings page shows and prune() trims.

Emitting never raises: whatever caused the event must not break because a
Switchboard is down.
"""
import hashlib
import hmac
import json
import logging
import threading
import uuid
from dataclasses import dataclass
from datetime import timedelta

import httpx
from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import Organization

from .models import AuthCode, Connection, Delivery, Idempotency, Wait

logger = logging.getLogger(__name__)

BUILDING = "post-office"
USER_AGENT = "PostOffice/1.0 (Switchboard)"
TIMEOUT_SECONDS = 10
RETRY_WAITS = (5, 30, 120, 600)  # seconds after the first, second, third and fourth failed try
RESUME_WAITS = (5, 30, 120)  # an answer to a waiting step: a person is waiting, so give up sooner
FIRST_TRY_GRACE = 15  # the beat task leaves a new delivery alone this long: it is being sent right now
KEEP_LOG_DAYS = 14
KEEP_IDEMPOTENCY_DAYS = 8
BATCH = 200


class SwitchboardError(Exception):
    """A call to Switchboard that did not work. The message is for staff."""


# --------------------------------------------------------------------------- the envelope

def sign(secret, body):
    """The X-Switchboard-Signature value for a raw body (bytes)."""
    return "sha256=" + hmac.new((secret or "").encode(), body, hashlib.sha256).hexdigest()


def encode(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def person_data(person, **extra):
    """A person as events and answers carry them (ids are strings)."""
    if person is None:
        return {"id": "", "name": "", "first_name": "", "email": "", "language": "", "attributed_to": "", **extra}
    return {"id": person.public_id, "name": person.full_name, "first_name": person.first_name or "",
            "email": person.email or "", "language": person.language_code,
            "attributed_to": person.attributed_to or "", **extra}


def person_subject(person):
    if person is None:
        return None
    return {"type": "person", "id": person.public_id, "email": person.email or "", "name": person.display_name}


def envelope(event_type, data, subject=None, workflow=None):
    out = {
        "id": "evt_" + uuid.uuid4().hex[:20],
        "type": event_type,
        "source": {"building": BUILDING, "instance": settings.PUBLIC_URL},
        "occurred_at": Organization.get().local_now().isoformat(timespec="seconds"),
        "subject": subject,
        "data": data,
    }
    if workflow:
        out["workflow"] = str(workflow)
    return out


def post(url, body, secret, event_type="", delivery="", timeout=TIMEOUT_SECONDS):
    """One signed POST to Switchboard. Returns the httpx response; raises httpx.HTTPError."""
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT,
               "X-Switchboard-Signature": sign(secret, body)}
    if event_type:
        headers["X-Switchboard-Event"] = event_type
    if delivery:
        headers["X-Switchboard-Delivery"] = delivery
    return httpx.post(url, content=body, headers=headers, timeout=timeout, follow_redirects=False)


# --------------------------------------------------------------------------- emitting

def emit(event_type, data, subject=None, workflow=None, connection=None):
    """Send an event to every connected Switchboard (or to one). Returns the event id, or None when nobody listens.

    Never raises.
    """
    try:
        connections = Connection.objects.filter(status=Connection.CONNECTED)
        if connection is not None:
            connections = connections.filter(pk=connection.pk)
        ids = list(connections.values_list("pk", flat=True))
        if not ids:
            return None
        _check(event_type, data)
        event = envelope(event_type, data, subject, workflow)
        transaction.on_commit(lambda: _queue(event, ids))
        return event["id"]
    except Exception:  # noqa: BLE001 - an event must never break what caused it
        logger.exception("Could not send the %s event to Switchboard", event_type)
        return None


def _check(event_type, data):
    from . import contract

    for problem in contract.event_problems(event_type, data):
        logger.warning("Switchboard event %s does not match the manifest: %s", event_type, problem)


def _queue(event, connection_ids):
    try:
        soon = timezone.now() + timedelta(seconds=FIRST_TRY_GRACE)
        ids = [Delivery.objects.create(connection_id=pk, kind=Delivery.EVENT, event_id=event["id"], event_type=event["type"],
                                       payload=event, next_attempt_at=soon).pk for pk in connection_ids]
        dispatch(ids)
    except Exception:  # noqa: BLE001
        logger.exception("Could not queue the %s event for Switchboard", event.get("type"))


def dispatch(delivery_ids):
    """Start the first try of each delivery off the request thread."""
    if getattr(settings, "SWITCHBOARD_INLINE", False):  # the tests: on the calling thread
        for pk in delivery_ids:
            attempt(pk)
    elif getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):  # no Redis: a thread stands in for the worker
        threading.Thread(target=_in_thread, args=(list(delivery_ids),), daemon=True).start()
    else:
        from .tasks import deliver

        for pk in delivery_ids:
            try:
                deliver.delay(pk)
            except Exception:  # noqa: BLE001 - deliver_due picks it up
                logger.exception("Could not queue a Switchboard delivery; the beat task will send it")


def _in_thread(delivery_ids):
    close_old_connections()
    try:
        for pk in delivery_ids:
            try:
                attempt(pk)
            except Exception:  # noqa: BLE001
                logger.exception("A Switchboard delivery failed unexpectedly")
    finally:
        close_old_connections()


# --------------------------------------------------------------------------- delivering

def _waits_for(delivery):
    return RESUME_WAITS if delivery.kind == Delivery.RESUME else RETRY_WAITS


def attempt(delivery_id):
    """Try one delivery once. Returns its status afterwards (or None when another worker has it)."""
    delivery = Delivery.objects.select_related("connection", "wait").filter(pk=delivery_id, status="pending").first()
    if delivery is None:
        return None
    waits = _waits_for(delivery)
    tried = delivery.attempts
    next_try = timezone.now() + timedelta(seconds=waits[tried]) if tried < len(waits) else None
    if not Delivery.objects.filter(pk=delivery.pk, status="pending", attempts=tried).update(
            attempts=tried + 1, next_attempt_at=next_try):
        return None  # another worker is sending it
    delivery.attempts, delivery.next_attempt_at = tried + 1, next_try
    connection = delivery.connection
    if not connection.is_connected:
        return _finish(delivery, "dropped", error=_("The connection is no longer in use."))
    status, error = 0, ""
    try:
        response = post(delivery.url or connection.webhook_url, encode(delivery.payload), connection.webhook_secret,
                        event_type=delivery.event_type if delivery.kind != Delivery.RESUME else "",
                        delivery=delivery.event_id)
        status = response.status_code
    except httpx.TimeoutException:
        error = _("Switchboard did not answer within %(seconds)s seconds.") % {"seconds": TIMEOUT_SECONDS}
    except httpx.HTTPError as exc:
        logger.info("Switchboard %s could not be reached (%s)", connection.pk, exc.__class__.__name__)
        error = _("Switchboard could not be reached.")
    except Exception as exc:  # noqa: BLE001 - a malformed address
        logger.info("A Switchboard delivery could not be sent (%s)", exc.__class__.__name__)
        error = _("The delivery could not be sent.")
    if 200 <= status < 300:
        Connection.objects.filter(pk=connection.pk).update(last_delivery_at=timezone.now(), last_error="")
        return _finish(delivery, "delivered", status)
    if status == 410:
        if delivery.kind == Delivery.RESUME:  # the run is no longer waiting: nothing to do
            return _finish(delivery, "dropped", status, _("The workflow was no longer waiting for this answer."))
        mark_broken(connection)
        return _finish(delivery, "failed", status, _("Switchboard no longer knows this connection."))
    error = error or _("Switchboard answered with an error (status %(status)s).") % {"status": status}
    Connection.objects.filter(pk=connection.pk).update(last_error=error[:300])
    if next_try is None:
        _finish(delivery, "failed", status, error)
        if delivery.kind == Delivery.RESUME and delivery.wait is not None:
            from . import waits as waiting

            waiting.gave_up(delivery.wait)
        return "failed"
    Delivery.objects.filter(pk=delivery.pk).update(http_status=status, error=error[:300])
    return "pending"


def _finish(delivery, status, http_status=0, error=""):
    Delivery.objects.filter(pk=delivery.pk).update(status=status, http_status=http_status, error=error[:300],
                                                   next_attempt_at=None, finished_at=timezone.now())
    return status


def mark_broken(connection):
    """Switchboard answered 410: it no longer knows this connection. Kept, shown as not answering."""
    Connection.objects.filter(pk=connection.pk, status=Connection.CONNECTED).update(
        status=Connection.BROKEN, last_error=_("Switchboard no longer knows this connection. Connect it again from Switchboard."))
    connection.status = Connection.BROKEN


def deliver_due(now=None):
    """Beat, every 5 seconds: try again what failed, and what a lost worker never tried. Returns how many."""
    now = now or timezone.now()
    due = list(Delivery.objects.filter(status="pending", next_attempt_at__lte=now).order_by("next_attempt_at")
               .values_list("pk", flat=True)[:BATCH])
    for pk in due:
        try:
            attempt(pk)
        except Exception:  # noqa: BLE001 - one bad delivery must not hold up the others
            logger.exception("Switchboard delivery %s failed unexpectedly", pk)
    return len(due)


def prune(now=None):
    """Beat, daily: keep about two weeks of the delivery log, and the idempotency records a little over a week."""
    now = now or timezone.now()
    Delivery.objects.filter(created_at__lt=now - timedelta(days=KEEP_LOG_DAYS)).delete()
    Idempotency.objects.filter(created_at__lt=now - timedelta(days=KEEP_IDEMPOTENCY_DAYS)).delete()
    AuthCode.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()
    Wait.objects.filter(expires_at__lt=now - timedelta(days=KEEP_IDEMPOTENCY_DAYS)).delete()


# --------------------------------------------------------------------------- events for one workflow

def list_workflows(connection, trigger="telegram.command", timeout=5):
    """The workflows in this Switchboard that start with one of our triggers, read live.

    Returns [{"id", "name", "enabled", "url"}]; raises SwitchboardError with a sentence for staff.
    """
    if not connection.is_connected:
        raise SwitchboardError(_("This Switchboard is not connected any more. Connect it again from Switchboard."))
    body = encode({"trigger": trigger})
    try:
        response = post(connection.webhook_url.rstrip("/") + "/workflows", body, connection.webhook_secret, timeout=timeout)
    except httpx.HTTPError as exc:
        logger.info("Switchboard %s could not be asked for its workflows (%s)", connection.pk, exc.__class__.__name__)
        raise SwitchboardError(_("Switchboard could not be reached. Check that it is running, then try again.")) from exc
    if response.status_code == 410:
        mark_broken(connection)
        raise SwitchboardError(_("Switchboard no longer knows this connection. Connect it again from Switchboard."))
    try:
        found = response.json().get("workflows") if response.status_code == 200 else None
    except (ValueError, AttributeError):
        found = None
    if not isinstance(found, list):
        raise SwitchboardError(_("Switchboard did not send its workflows (status %(status)s). It may need updating.")
                               % {"status": response.status_code})
    out = []
    for item in found:
        if isinstance(item, dict) and item.get("id") not in (None, ""):
            out.append({"id": str(item["id"])[:80], "name": str(item.get("name") or item["id"])[:200],
                        "enabled": item.get("enabled") is not False, "url": _http_url(item.get("url"))})
    return out


def _http_url(value):
    return value if isinstance(value, str) and value.startswith(("http://", "https://")) else ""


@dataclass
class CommandOutcome:
    started: bool
    timed_out: bool = False
    status: int = 0
    detail: str = ""  # a plain-language reason for staff


def send_command(connection, workflow_id, data, subject=None, timeout=TIMEOUT_SECONDS):
    """Send a telegram.command event for one workflow and wait for the answer, which says whether it started.

    Sent on the calling thread, once, with no retries: the person is waiting in the chat. Never raises.
    """
    try:
        return _send_command(connection, workflow_id, data, subject, timeout)
    except Exception:  # noqa: BLE001
        logger.exception("Could not pass a Telegram command to Switchboard")
        return CommandOutcome(False, detail=_("The command could not be passed to Switchboard."))


def _send_command(connection, workflow_id, data, subject, timeout):
    if connection is None or not connection.is_connected:
        return CommandOutcome(False, detail=_("The Switchboard this command goes to is not connected any more."))
    _check("telegram.command", data)
    event = envelope("telegram.command", data, subject, workflow_id)
    delivery = Delivery.objects.create(connection=connection, kind=Delivery.COMMAND, event_id=event["id"],
                                       event_type=event["type"], payload=event, attempts=1)
    try:
        response = post(connection.webhook_url, encode(event), connection.webhook_secret, event_type=event["type"],
                        delivery=event["id"], timeout=timeout)
    except httpx.TimeoutException:
        detail = _("Switchboard did not answer within %(seconds)s seconds.") % {"seconds": timeout}
        _finish(delivery, "failed", 0, detail)
        return CommandOutcome(False, timed_out=True, detail=detail)
    except httpx.HTTPError as exc:
        logger.info("Switchboard %s could not be reached (%s)", connection.pk, exc.__class__.__name__)
        detail = _("Switchboard could not be reached.")
        _finish(delivery, "failed", 0, detail)
        return CommandOutcome(False, detail=detail)
    status = response.status_code
    if status == 410:
        mark_broken(connection)
        detail = _("Switchboard no longer knows this connection.")
        _finish(delivery, "failed", status, detail)
        return CommandOutcome(False, status=status, detail=detail)
    if not 200 <= status < 300:
        detail = _("Switchboard answered with an error (status %(status)s).") % {"status": status}
        _finish(delivery, "failed", status, detail)
        return CommandOutcome(False, status=status, detail=detail)
    Connection.objects.filter(pk=connection.pk).update(last_delivery_at=timezone.now(), last_error="")
    try:
        runs = response.json().get("runs")
    except (ValueError, AttributeError):
        runs = None
    if isinstance(runs, int) and not isinstance(runs, bool) and runs >= 1:
        _finish(delivery, "delivered", status)
        return CommandOutcome(True, status=status)
    detail = _("No workflow started: it is switched off, was deleted, or no longer starts with a Telegram command.")
    _finish(delivery, "delivered", status, detail)
    return CommandOutcome(False, status=status, detail=detail)


def recent_failures(connection, days=7):
    return Delivery.objects.filter(connection=connection, status="failed",
                                   created_at__gte=timezone.now() - timedelta(days=days)).count()
