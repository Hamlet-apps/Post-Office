"""Post Office as a Switchboard building: the manifest, the handshake, the API and the settings pages.

The contract is Switchboard's docs/PROTOCOL.md. Everything Switchboard calls is
plain JSON with the protocol's error shape; the pages people see (the approval
screen, the connections under Settings) are owner only, like the rest of Settings.
"""
import hashlib
import json
import logging
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from core.models import Organization, hash_key
from core.permissions import role_required

from . import actions, events, manifest
from .models import KEY_PREFIX, AuthCode, Connection, Delivery, Idempotency

logger = logging.getLogger(__name__)

CODE_MINUTES = 10
KEY_LIMIT = 200
LOG_ROWS = 50
IN_PROGRESS_SECONDS = 120  # a call that has not answered by now is taken to have died


def error(status, code, message, **headers):
    response = JsonResponse({"error": {"code": code, "message": message}}, status=status)
    for name, value in headers.items():
        response[name.replace("_", "-")] = value
    return response


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _http_address(value):
    try:
        parts = urlsplit(value or "")
    except ValueError:
        return None
    return parts if parts.scheme in ("http", "https") and parts.hostname else None


# --------------------------------------------------------------------------- 1. manifest

@require_GET
def well_known(request):
    response = JsonResponse(manifest.build(request))
    response["Cache-Control"] = "no-store"
    return response


# --------------------------------------------------------------------------- 2. connecting

def _back(callback, **params):
    joiner = "&" if "?" in callback else "?"
    return redirect(f"{callback}{joiner}{urlencode(params)}")


@role_required("owner")
def authorize(request):
    """The approval screen Switchboard sends an owner to. Approve hands Switchboard a one-time code."""
    source = request.POST if request.method == "POST" else request.GET
    callback = source.get("callback", "").strip()
    state = source.get("state", "")[:500]
    name = source.get("name", "").strip()[:160]
    parts = _http_address(callback)
    if parts is None or len(callback) > 1000:
        return render(request, "switchboard/authorize.html", {"problem": True}, status=400)
    if request.method != "POST":
        return render(request, "switchboard/authorize.html", {
            "callback": callback, "state": state, "name": name, "host": parts.netloc,
            "already": Connection.objects.filter(status=Connection.CONNECTED, webhook_url__startswith=f"{parts.scheme}://{parts.netloc}/").exists(),
        })
    if request.POST.get("decision") != "approve":
        return _back(callback, error="access_denied", state=state)
    code = secrets.token_urlsafe(32)
    AuthCode.objects.create(code_hash=_hash(code), name=name, callback_host=parts.netloc.lower(), approved_by=request.user,
                            expires_at=timezone.now() + timedelta(minutes=CODE_MINUTES))
    return _back(callback, code=code, state=state)


def _json_body(request):
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


@csrf_exempt
@require_POST
def token(request):
    """Switchboard trades the one-time code for its key and webhook secret, server to server."""
    data = _json_body(request)
    if data is None:
        return error(400, "invalid_request", "The body must be a JSON object.")
    code, webhook_url = data.get("code"), data.get("webhook_url")
    if not isinstance(webhook_url, str) or _http_address(webhook_url) is None or len(webhook_url) > 500:
        return error(400, "invalid_request", "webhook_url must be the http(s) address events are sent to.")
    now = timezone.now()
    grant = AuthCode.objects.filter(code_hash=_hash(code)).first() if isinstance(code, str) and code else None
    # Single use: the conditional update lets only one request through with a code.
    if grant is None or not AuthCode.objects.filter(pk=grant.pk, used_at__isnull=True, expires_at__gt=now).update(used_at=now):
        return error(400, "invalid_code", "This code is wrong, was used already or has expired. Start connecting again.")
    if _http_address(webhook_url).netloc.lower() != grant.callback_host:
        return error(400, "invalid_request", "webhook_url must be on the address that was approved "
                                             f"({grant.callback_host}). Start connecting again.")
    name = str(data.get("name") or grant.name or "")[:160]
    with transaction.atomic():
        # Connecting again from the same Switchboard keeps the row, so commands that point at it keep working.
        connection = Connection.objects.filter(webhook_url=webhook_url).first() or Connection(webhook_url=webhook_url)
        key, secret = connection.issue_credentials()
        connection.name = name or connection.name
        connection.status, connection.last_error = Connection.CONNECTED, ""
        connection.connected_by, connection.connected_at = grant.approved_by, now
        connection.save()
    return JsonResponse({"api_key": key, "webhook_secret": secret, "connection_id": str(connection.pk),
                         "building": manifest.BUILDING, "instance": Organization.get().name or manifest.NAME})


# --------------------------------------------------------------------------- 3. the API

def _connection(request):
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    key = header[7:].strip()
    if not key.startswith(KEY_PREFIX):
        return None
    connection = Connection.objects.filter(key_hash=hash_key(key)).exclude(key_hash="").exclude(
        status=Connection.DISCONNECTED).first()
    if connection is not None:
        Connection.objects.filter(pk=connection.pk).update(last_used_at=timezone.now())
    return connection


def api(view):
    """A call from Switchboard: checks the key, answers errors in the protocol's shape, never an HTML page."""
    @csrf_exempt
    def wrapped(request, *args, **kwargs):
        try:
            connection = _connection(request)
            if connection is None:
                return error(401, "unauthorized", "This key is missing, wrong or no longer in use. Connect Post Office "
                                                  "again in Switchboard.")
            return view(request, connection, *args, **kwargs)
        except actions.ActionError as exc:
            return error(exc.status, exc.code, exc.message)
        except Exception:  # noqa: BLE001
            logger.exception("A Switchboard call failed")
            return error(500, "server_error", "Something went wrong in Post Office. Try again in a moment.")

    wrapped.__name__ = view.__name__
    return wrapped


def _allow(request, *methods):
    if request.method not in methods:
        raise actions.ActionError(405, "invalid_request", "This address takes " + " or ".join(methods) + ".")


@api
def ping(request, connection):
    _allow(request, "GET")
    return JsonResponse({"ok": True, "building": manifest.BUILDING, "instance": Organization.get().name or manifest.NAME,
                         "connection_id": str(connection.pk)})


@api
def options(request, connection, name):
    _allow(request, "GET")
    found = actions.options(name)
    if found is None:
        return error(404, "unknown_options", f"Post Office has no list of options called {name}.")
    return JsonResponse({"options": found})


@api
def disconnect(request, connection):
    """Switchboard disconnecting: the key stops working and events stop."""
    _allow(request, "DELETE")
    connection.revoke()
    return JsonResponse({"ok": True})


def _resume_address(request, connection):
    """The X-Switchboard-Resume header: an address under this connection's webhook address, or nothing."""
    address = request.headers.get("X-Switchboard-Resume", "").strip()
    if not address:
        return ""
    if len(address) > 1000 or not address.startswith(connection.webhook_url.rstrip("/") + "/"):
        raise actions.invalid("The address to answer to is not under this connection's webhook address, so Post "
                              "Office will not use it.")
    return address


@api
def action(request, connection, name):
    """POST /actions/<name>: run one of the manifest's actions.

    A repeated Idempotency-Key answers what the first call answered (also a 4xx, and the 202 of a
    step that waits) without doing the work again.
    """
    _allow(request, "POST")
    spec = manifest.action(name)
    if spec is None:
        return error(404, "unknown_action", f"Post Office has no action called {name}.")
    body = _json_body(request)
    if body is None:
        return error(400, "invalid_request", "The body must be a JSON object.")
    key = request.headers.get("Idempotency-Key", "").strip()[:KEY_LIMIT]
    record = None
    if key and spec["kind"] == "action":
        try:
            with transaction.atomic():
                record = Idempotency.objects.create(connection=connection, key=key, action=name)
        except IntegrityError:
            earlier = Idempotency.objects.filter(connection=connection, key=key).first()
            if earlier is not None and earlier.status:
                return JsonResponse(earlier.body, status=earlier.status)
            stale = timezone.now() - timedelta(seconds=IN_PROGRESS_SECONDS)
            if earlier is None or not Idempotency.objects.filter(pk=earlier.pk, status=0, created_at__lt=stale).update(
                    created_at=timezone.now()):
                # The first call with this key is still running: Switchboard tries a 5xx again.
                return error(503, "server_error", "The first call with this key is still being worked on. Try again "
                                                  "in a moment.", Retry_After="5")
            record = earlier  # the first call died half way, long ago: this one takes over
    try:
        status, answer = actions.run(name, connection, body, _resume_address(request, connection))
    except actions.ActionError as exc:
        status, answer = exc.status, {"error": {"code": exc.code, "message": exc.message}}
    except Exception:
        if record is not None:
            record.delete()  # nothing is known to have been done: a retry starts over
        raise
    if record is not None:
        if status >= 500:
            record.delete()
        else:
            Idempotency.objects.filter(pk=record.pk).update(status=status, body=answer)
    response = JsonResponse(answer, status=status)
    if status == 503:
        response["Retry-After"] = "5"
    return response


# --------------------------------------------------------------------------- the settings pages

def settings_rows():
    """The connections as the Settings page lists them (core/settings_views.py)."""
    rows = list(Connection.objects.all())
    for connection in rows:
        connection.failures = events.recent_failures(connection)
    return rows


def _settings():
    return redirect(f"{reverse('settings')}#st-sb")


@role_required("owner")
def connection_log(request, connection_id):
    """One connection's delivery log: what was sent to this Switchboard and whether it got through."""
    connection = Connection.get_by_public_id(connection_id)
    return render(request, "switchboard/log.html", {
        "connection": connection,
        "deliveries": Delivery.objects.filter(connection=connection)[:LOG_ROWS],
        "failures": events.recent_failures(connection),
        "keep_days": events.KEEP_LOG_DAYS,
    })


@role_required("owner")
@require_POST
def connection_disconnect(request, connection_id):
    connection = Connection.get_by_public_id(connection_id)
    connection.revoke()
    messages.success(request, _("%(name)s is disconnected. It can no longer use Post Office, and no events go to it.")
                     % {"name": connection})
    return _settings()


@role_required("owner")
@require_POST
def connection_remove(request, connection_id):
    connection = Connection.get_by_public_id(connection_id)
    if connection.status == Connection.CONNECTED:
        messages.error(request, _("Disconnect %(name)s first.") % {"name": connection})
        return _settings()
    name = str(connection)
    connection.delete()
    messages.success(request, _("%(name)s is removed.") % {"name": name})
    return _settings()
