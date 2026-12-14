"""Connecting a building with one click (INTEGRATION.md section 0).

Post Office starts it; the building shows its own approval screen:

1. An owner types the building's address and presses Connect. Post Office reads
   GET <address>/.well-known/post-office (discover) for the building's name, kind,
   approval page and token address.
2. The owner's browser goes to the building's approval page with our callback, a
   state and our organization's name (start). They sign in there and approve.
3. The building sends the browser back to our callback with a one-time code
   (finish). Post Office makes the building key and posts it to the building's
   token address together with the code, server to server, so the key never
   shows on screen. Only when the building accepts it is the key saved here; a
   building that was already connected keeps working on its old key until then.
"""
import logging
import secrets
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit

import httpx
from django.conf import settings
from django.urls import reverse
from django.utils.translation import gettext as _

from .models import Building, Organization, generate_key

log = logging.getLogger(__name__)

TIMEOUT = 15
SESSION_KEY = "po_building_connect"
DISCOVERY_PATH = "/.well-known/post-office"


class LinkError(Exception):
    """Something a staff member should read, in plain words."""


def normalize_address(address):
    address = (address or "").strip().rstrip("/")
    if address and "://" not in address:
        address = "https://" + address
    try:
        parts = urlsplit(address)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def _host(url):
    return (urlsplit(url or "").netloc or "").lower()


def _absolute(base, value):
    """An http(s) address from the building's answer (absolute, or a path on its own address)."""
    value = str(value or "").strip()
    if not value:
        return ""
    url = urljoin(base + "/", value)
    parts = urlsplit(url)
    return url if parts.scheme in ("http", "https") and parts.hostname else ""


def discover(address):
    """GET <address>/.well-known/post-office. Returns {"name", "kind", "authorize_url", "token_url", "base_url"}."""
    base = normalize_address(address)
    if not base:
        raise LinkError(_("Enter the app's address, such as https://pavilion.example.org."))
    try:
        response = httpx.get(base + DISCOVERY_PATH, timeout=TIMEOUT, follow_redirects=True,
                             headers={"User-Agent": "PostOffice/1", "Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise LinkError(_("Could not reach an app at %(address)s. Check the address and that the app is running.")
                        % {"address": base}) from exc
    try:
        data = response.json() if response.status_code == 200 else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise LinkError(_("%(address)s did not answer like a Hamlet app that can connect to Post Office. "
                          "If it has no Connect screen, get a key to paste instead.") % {"address": base})
    authorize_url = _absolute(base, data.get("authorize_url"))
    token_url = _absolute(base, data.get("token_url"))
    if not authorize_url or not token_url:
        raise LinkError(_("%(address)s answered, but did not say where to approve the connection.") % {"address": base})
    kind = data.get("kind") if data.get("kind") in dict(Building.KIND_CHOICES) else "other"
    name = str(data.get("name") or "").strip()
    if not name and kind != "other":
        name = dict(Building.KIND_CHOICES)[kind]
    return {"name": (name or _host(base))[:120], "kind": kind, "authorize_url": authorize_url,
            "token_url": token_url, "base_url": base[:200]}


def callback_url():
    return settings.PUBLIC_URL + reverse("settings_building_callback")


def matching_building(base_url, kind):
    """The building a connection to this address re-keys, or None for a new one."""
    host = _host(base_url)
    for building in Building.objects.exclude(base_url=""):
        if _host(building.base_url) == host:
            return building
    if kind != "other":
        return Building.objects.filter(kind=kind, base_url="").first()
    return None


def start(request, address, back, building=None, return_to=""):
    """Remember the attempt in the session and return the building's approval address.

    `return_to` is where to send the owner when the building itself started connecting (its "Connect to Post
    Office" button): used only when it is on the building's own host, else they come back to `back`.
    """
    public = urlsplit(settings.PUBLIC_URL)
    if request.get_host().lower() != public.netloc.lower():
        # The building sends the browser back to PUBLIC_URL; on any other address this browser's session (and the
        # attempt in it) isn't there.
        raise LinkError(_("Open Post Office at %(address)s to connect a building: that’s the address buildings send "
                          "you back to.") % {"address": settings.PUBLIC_URL})
    info = discover(address)
    if return_to and _host(return_to) == _host(info["base_url"]) and urlsplit(return_to).scheme in ("http", "https"):
        back = return_to
    state = secrets.token_urlsafe(24)
    request.session[SESSION_KEY] = {
        "state": state, "back": back, "building": building.pk if building else None, **info,
    }
    query = urlencode({
        "callback": callback_url(), "state": state, "name": Organization.get().name or "Post Office",
        "post_office": settings.PUBLIC_URL,
    })
    joiner = "&" if urlsplit(info["authorize_url"]).query else "?"
    return info["authorize_url"] + joiner + query


def pending(request):
    return request.session.get(SESSION_KEY) or {}


def finish(request):
    """Handle the building sending the owner back. Returns (building, None) or (None, message)."""
    attempt = request.session.pop(SESSION_KEY, None)
    state = request.GET.get("state", "")
    if not attempt:
        return None, _("This browser lost the connection you started, so nothing was connected. That happens when "
                       "you had to sign in again on the way. Press Connect again.")
    if not state or not secrets.compare_digest(state, attempt.get("state", "")):
        return None, _("That approval did not match a connection started here. Press Connect again.")
    if request.GET.get("error"):
        if request.GET["error"] == "access_denied":
            return None, _("%(name)s was not connected: the approval was cancelled.") % {"name": attempt["name"]}
        return None, _("%(name)s could not approve the connection (%(error)s). Press Connect again.") % {
            "name": attempt["name"], "error": request.GET["error"][:60]}
    code = request.GET.get("code", "")
    if not code:
        return None, _("%(name)s sent you back without approving. Press Connect again.") % {"name": attempt["name"]}

    building = None
    if attempt.get("building"):
        building = Building.objects.filter(pk=attempt["building"]).first()
    building = building or matching_building(attempt["base_url"], attempt["kind"])
    key, prefix, digest = generate_key("bld")
    try:
        response = httpx.post(attempt["token_url"], timeout=TIMEOUT, headers={"User-Agent": "PostOffice/1"}, json={
            "code": code, "api_key": key, "api_url": settings.PUBLIC_URL + "/api/v1/",
            "name": Organization.get().name or "Post Office", "post_office": settings.PUBLIC_URL,
        })
    except httpx.HTTPError:
        log.warning("Could not reach %s to finish connecting", attempt["token_url"], exc_info=True)
        return None, _("Could not reach %(name)s to finish connecting. Press Connect again.") % {"name": attempt["name"]}
    if response.status_code != 200:
        log.warning("%s refused the connection: %s %s", attempt["token_url"], response.status_code, response.text[:300])
        return None, _("%(name)s did not accept the connection (it answered %(status)s). Press Connect again.") % {
            "name": attempt["name"], "status": response.status_code}
    try:
        answer = response.json()
    except ValueError:
        answer = {}
    answer = answer if isinstance(answer, dict) else {}

    if building is None:
        building = Building(name=str(answer.get("name") or attempt["name"])[:120], kind=attempt["kind"])
    if not building.base_url:
        building.base_url = attempt["base_url"]
    building.key_prefix, building.key_hash = prefix, digest  # the old key stops working now
    building.save()
    return building, None
