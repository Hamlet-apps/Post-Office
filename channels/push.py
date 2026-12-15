"""Push notifications (spec section 6).

Post Office never talks to phones. It asks a building to send:

    POST <endpoint>
    X-PostOffice-Signature: sha256=<hmac of body with the shared secret>

    {"audience": "offers-and-news", "idempotency_key": "cmp_88:push",
     "messages": [{"external_id": "cust_511", "title": "...", "body": "...", "url": "..."}]}

and the building answers {"accepted": ["cust_511"], "rejected": []}.

When a person switches push on or off for a list a building's channel rides on (their
preferences page, an unsubscribe, staff), Post Office tells that building, signed the same way:

    {"type": "preferences", "audience": "news", "idempotency_key": "pref_...",
     "people": [{"external_id": "user_5", "push": "off"}]}

so the app can hold back the notifications it sends itself (order updates, shifts) too.

Connecting an app starts with discovery: GET <address>/api/post-office.
"""
import hashlib
import hmac
import json
import logging
import re
import threading
import uuid

import httpx
from django.db import IntegrityError, transaction
from django.utils.text import slugify
from django.utils.translation import gettext as _

from core.models import Building, Language

from .models import PushApp

TIMEOUT = 15
MAX_BATCH = 500
logger = logging.getLogger(__name__)


class PushError(Exception):
    """A push request that did not work. `temporary` means it is worth retrying."""

    def __init__(self, reason, temporary=False):
        super().__init__(reason)
        self.reason = reason
        self.temporary = temporary


def sign(secret, body):
    """The X-PostOffice-Signature value for a request body (bytes)."""
    if isinstance(body, str):
        body = body.encode()
    return "sha256=" + hmac.new((secret or "").encode(), body, hashlib.sha256).hexdigest()


def signed_post(url, payload, secret, timeout=TIMEOUT):
    """POST JSON signed with the shared secret. Returns the httpx response."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return httpx.post(url, content=body, timeout=timeout, headers={
        "Content-Type": "application/json",
        "X-PostOffice-Signature": sign(secret, body),
        "User-Agent": "PostOffice/1",
    })


def _background(job):
    threading.Thread(target=job, daemon=True).start()


def tell_choice(person, lst):
    """A person's push choice on ``lst`` changed: tell each building whose channel rides on it and knows them
    (a member), after commit, in the background. Never raises."""
    from people.models import Subscription

    from .models import PushMember
    members = list(PushMember.objects.filter(push_app__list=lst, person=person).select_related("push_app"))
    if not members:
        return
    state = Subscription.objects.filter(person=person, list=lst, channel="push").values_list("state", flat=True).first()
    choice = "on" if state == "on" else "off"
    jobs = [(m.push_app.endpoint, m.push_app.secret, {
        "type": "preferences", "audience": m.push_app.audience, "idempotency_key": f"pref_{uuid.uuid4().hex}",
        "people": [{"external_id": m.external_id, "push": choice}]}) for m in members]

    def run():
        for url, secret, payload in jobs:
            try:
                response = signed_post(url, payload, secret)
                if response.status_code >= 400:
                    logger.warning("%s refused a push choice (%s)", url, response.status_code)
            except Exception:  # an app being down never breaks the preferences page
                logger.warning("Couldn't tell %s about a push choice", url, exc_info=True)

    transaction.on_commit(lambda: _background(run))


def send_batch(push_app, messages, idempotency_key):
    """Ask the building to deliver up to 500 notifications in one request.

    messages: [{"external_id", "title", "body", "url"}]
    Returns (accepted, rejected) as sets of external ids. Raises PushError.
    """
    payload = {"audience": push_app.audience, "idempotency_key": idempotency_key, "messages": messages[:MAX_BATCH]}
    try:
        response = signed_post(push_app.endpoint, payload, push_app.secret)
    except httpx.TimeoutException as exc:
        raise PushError(_("The app did not answer in time"), temporary=True) from exc
    except httpx.HTTPError as exc:
        raise PushError(_("Could not reach the app"), temporary=True) from exc
    status = response.status_code
    if status >= 500:
        raise PushError(_("The app had a problem (it answered %(status)s)") % {"status": status}, temporary=True)
    if status == 429:
        raise PushError(_("The app asked us to slow down"), temporary=True)
    if status >= 400:
        if status in (401, 403):
            raise PushError(_("The app did not accept our signature. Check the shared secret."))
        raise PushError(_("The app refused the notifications (it answered %(status)s)") % {"status": status})
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    accepted = {str(x) for x in data.get("accepted") or []}
    rejected = {str(x) for x in data.get("rejected") or []}
    return accepted, rejected


# --------------------------------------------------------------------------- discovery

def normalize_address(address):
    address = (address or "").strip().rstrip("/")
    if address and "://" not in address:
        address = "https://" + address
    return address


def discover(address):
    """GET <address>/api/post-office.

    Returns {"name", "kind", "endpoint", "secret", "audiences": [{"audience", "label"}], "base_url"}.
    """
    base = normalize_address(address)
    if not base:
        raise PushError(_("Enter the app's address"))
    try:
        response = httpx.get(base + "/api/post-office", timeout=TIMEOUT, headers={"User-Agent": "PostOffice/1"})
    except httpx.HTTPError as exc:
        raise PushError(_("Could not reach an app at that address"), temporary=True) from exc
    if response.status_code != 200:
        raise PushError(_("That address did not answer like an app that works with Post Office (it answered %(status)s)")
                        % {"status": response.status_code})
    try:
        data = response.json()
    except ValueError as exc:
        raise PushError(_("That address did not answer like an app that works with Post Office")) from exc
    if not isinstance(data, dict):
        raise PushError(_("That address did not answer like an app that works with Post Office"))
    endpoint = data.get("notification_endpoint") or data.get("endpoint") or ""
    if endpoint.startswith("/"):
        endpoint = base + endpoint
    audiences = []
    for item in data.get("audiences") or data.get("push_audiences") or []:
        if isinstance(item, str):
            item = {"label": item}
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or item.get("name") or item.get("audience") or "").strip()
        slug = slugify(str(item.get("audience") or item.get("slug") or label))
        if slug:
            audiences.append({"audience": slug[:80], "label": label or slug})
    if not endpoint or not audiences:
        raise PushError(_("The app answered, but it did not say where to send notifications or who can get them"))
    kind = data.get("kind") or "other"
    if kind not in dict(Building.KIND_CHOICES):
        kind = "other"
    return {"name": str(data.get("name") or base.split("://", 1)[-1])[:120], "kind": kind, "endpoint": endpoint,
            "secret": str(data.get("secret") or ""), "audiences": audiences, "base_url": base}


def _unique_list_slug(base):
    from people.models import List

    slug = candidate = slugify(base)[:70] or "push"
    n = 2
    while List.objects.filter(slug=candidate).exists():
        candidate = f"{slug}-{n}"
        n += 1
    return candidate


@transaction.atomic
def connect_app(address):
    """Discover an app and create one PushApp, and one campaign list, per audience.

    Returns (building, [PushApp, ...], created_count).
    """
    from people.models import List

    info = discover(address)
    building = (Building.objects.filter(base_url=info["base_url"]).first()
                or Building.objects.filter(kind=info["kind"]).exclude(kind="other").first()
                or Building.objects.filter(name__iexact=info["name"]).first())
    if building is None:
        building = Building.objects.create(name=info["name"], kind=info["kind"], base_url=info["base_url"])
    elif not building.base_url:
        building.base_url = info["base_url"]
        building.save(update_fields=["base_url", "updated_at"])
    apps, created_count = [], 0
    default_code = Language.default_code()
    for item in info["audiences"]:
        app = PushApp.objects.filter(building=building, audience=item["audience"]).first()
        if app is None:
            app = PushApp(building=building, audience=item["audience"])
            created_count += 1
        app.label = item["label"][:120]
        app.endpoint = info["endpoint"]
        if info["secret"]:
            app.secret = info["secret"]
        if app.list_id is None:
            app.list = List.objects.create(
                name={default_code: item["label"]}, slug=_unique_list_slug(f"{building.name}-{item['audience']}"),
                kind="campaign", building=building, on_signup_form=False,
                position=(List.objects.count() + 1),
            )
        app.save()
        apps.append(app)
    return building, apps, created_count


@transaction.atomic
def register_app(building, audience, label, endpoint, list_slug=""):
    """A connected building sets up its push channel with its own key (PUT push-apps/<audience>). Push is a
    channel, not a list: it rides on a list the building already uses (``list_slug``: one of its own lists, or a
    campaign list staff made, such as the one a store picked for its news; without it, the building's only app
    list), and a campaign to that list reaches people's devices next to their email. Calling it again updates the
    label, the address and the list, and keeps the secret. ``endpoint`` may be a path on the building's own address.

    Returns the PushApp. Raises ValueError for an address or a list Post Office can't use."""
    from django.db.models import Q

    from people.models import List

    if endpoint.startswith("/"):
        base = (building.base_url or "").rstrip("/")
        if not base:
            raise ValueError("Your building has no address in Post Office yet; send a full address.")
        endpoint = base + endpoint
    if not re.match(r"^https?://[^/\s]+", endpoint):
        raise ValueError("endpoint must be an http(s) address or a path starting with /.")
    if list_slug:
        target = List.objects.filter(slug=list_slug).filter(
            Q(building=building) | Q(building__isnull=True, kind="campaign")).first()
        if target is None:
            raise ValueError("list must be one of your lists or a campaign list made in Post Office.")
    else:
        found = list(List.objects.filter(building=building, kind="app")[:2])
        if len(found) != 1:
            raise ValueError("Name the list the channel belongs to: \"list\": \"<slug>\".")
        target = found[0]
    try:
        with transaction.atomic():  # two calls at once (a sync and a reconnect) find or make the same row
            PushApp.objects.get_or_create(building=building, audience=audience,
                                          defaults={"label": label[:120], "endpoint": endpoint[:200], "list": target})
    except IntegrityError:
        pass
    app = PushApp.objects.select_for_update().select_related("list").get(building=building, audience=audience)
    app.label = label[:120]
    app.endpoint = endpoint[:200]
    old = app.list
    if old is None or old.pk != target.pk:
        app.list = target
        app.save()
        _move_push_people(app, old, target)
    else:
        app.save()
    return app


def _move_push_people(app, old, target):
    """Carry the channel's members over to the list it now rides on (their push consent comes with them), and take
    push off the list it left."""
    from people.models import Subscription

    for member in app.members.select_related("person"):
        before = Subscription.objects.filter(person=member.person, list=old, channel="push").first() if old else None
        sub, _ = Subscription.objects.get_or_create(person=member.person, list=target, channel="push",
                                                    defaults={"state": "on"})
        changed = []
        if sub.state != "on":
            sub.state = "on"
            changed.append("state")
        if before is not None and before.consent_id and not sub.consent_id:
            sub.consent_id = before.consent_id
            changed.append("consent")
        if changed:
            sub.save(update_fields=changed + ["updated_at"])
        if before is not None and before.state == "on" and not PushApp.objects.filter(
                list=old, members__person=member.person).exists():
            before.state = "off"  # the channel left that list, so its campaigns no longer reach their devices
            before.save(update_fields=["state", "updated_at"])
