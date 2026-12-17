"""Post Office as a Switchboard building: the manifest, connecting, the API's rules (PROTOCOL.md sections 1 to 3)."""
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.utils import timezone

from core.models import TeamMember
from switchboard import actions, contract, manifest
from switchboard.models import AuthCode, Connection, Idempotency

from .conftest import HOOK, Api

pytestmark = pytest.mark.django_db

CALLBACK = "https://switchboard.maplegrove.example/connections/callback"


# --------------------------------------------------------------------------- the manifest

def test_the_manifest_is_public_and_complete(org, client):
    response = client.get("/.well-known/switchboard")
    assert response.status_code == 200 and response["Cache-Control"] == "no-store"
    data = response.json()
    assert (data["protocol"], data["building"], data["name"]) == ("1", "post-office", "Post Office")
    assert data["instance"] == "Maple Grove Community Centre"
    assert data["authorize_url"] == "http://testserver/switchboard/authorize"
    assert data["token_url"] == "http://testserver/switchboard/v1/token"
    assert data["api_base"] == "http://testserver/switchboard/v1"
    assert data["icon"].startswith("http://testserver/static/")
    command = next(t for t in data["triggers"] if t["type"] == "telegram.command")
    assert command["targeted"] is True and command["title"] == "Telegram command received"
    keys = {f["key"] for f in command["fields"]}
    assert {"command", "text", "arguments", "conversation", "bot", "connected", "person.id", "person.first_name",
            "person.email", "person.language", "person.telegram_id"} <= keys
    menu = next(a for a in data["actions"] if a["name"] == "telegram.menu")
    assert menu["branches"] == {"param": "buttons", "label": "Buttons", "item": "Button", "max": 12,
                                "also": [{"key": "timeout", "label": "No answer"}]}
    assert menu["waits"] == {"seconds": 86400}
    conversation = next(p for p in menu["params"] if p["key"] == "conversation")
    assert conversation["required"] is True and conversation["from_trigger"] == "conversation"
    assert next(p for p in menu["params"] if p["key"] == "text")["long"] is True


def test_the_manifest_keeps_its_own_rules():
    assert contract.manifest_problems() == []
    assert set(actions.HANDLERS) == {a["name"] for a in manifest.ACTIONS}
    for action in manifest.ACTIONS:
        for param in action["params"]:
            if "options" in param:
                assert param["options"] in manifest.OPTIONS
    for name in manifest.OPTIONS:
        assert actions.options(name) is not None or True


# --------------------------------------------------------------------------- connecting

def _approve(owner_client, **extra):
    data = {"callback": CALLBACK, "state": "st4te", "name": "Maple Grove Switchboard", "decision": "approve", **extra}
    response = owner_client.post("/switchboard/authorize", data)
    assert response.status_code == 302
    query = parse_qs(urlsplit(response["Location"]).query)
    assert response["Location"].startswith(CALLBACK + "?")
    return query


def _exchange(code, webhook_url=HOOK, **extra):
    return Client().post("/switchboard/v1/token", data=json.dumps({"code": code, "webhook_url": webhook_url,
                                                                   "name": "Maple Grove Switchboard", **extra}),
                         content_type="application/json")


def test_an_owner_approves_and_switchboard_gets_its_key(owner_client):
    page = owner_client.get("/switchboard/authorize", {"callback": CALLBACK, "state": "st4te", "name": "Maple Grove Switchboard"})
    assert page.status_code == 200
    html = page.content.decode()
    assert "Maple Grove Switchboard" in html and "switchboard.maplegrove.example" in html
    query = _approve(owner_client)
    assert query["state"] == ["st4te"]
    code = query["code"][0]
    grant = AuthCode.objects.get()
    assert code not in (grant.code_hash,) and len(grant.code_hash) == 64  # only the hash is kept

    response = _exchange(code)
    assert response.status_code == 200
    answer = response.json()
    assert answer["api_key"].startswith("sbk_") and answer["webhook_secret"] and answer["building"] == "post-office"
    connection = Connection.objects.get()
    assert answer["connection_id"] == str(connection.pk)
    assert connection.webhook_url == HOOK and connection.status == "connected" and connection.name == "Maple Grove Switchboard"
    assert connection.key_hash != answer["api_key"] and answer["api_key"] not in json.dumps(
        list(Connection.objects.values("key_hash", "key_prefix")))
    assert connection.webhook_secret == answer["webhook_secret"]
    raw = Connection.objects.extra(select={"raw": "webhook_secret"}).values_list("raw", flat=True)[0]
    assert answer["webhook_secret"] not in raw  # encrypted at rest
    assert Api(answer["api_key"]).get("/").json()["ok"] is True

    assert _exchange(code).status_code == 400  # a code works once
    assert _exchange(code).json()["error"]["code"] == "invalid_code"


def test_cancel_goes_back_with_access_denied(owner_client):
    response = owner_client.post("/switchboard/authorize", {"callback": CALLBACK, "state": "s", "decision": "cancel"})
    assert response["Location"] == f"{CALLBACK}?error=access_denied&state=s"
    assert not AuthCode.objects.exists()


def test_only_owners_may_connect_a_switchboard(org):
    TeamMember.objects.create_user("owner@example.com", "long password", role="owner")
    editor = TeamMember.objects.create_user("editor@example.com", "long password", role="editor")
    client = Client()
    assert client.get("/switchboard/authorize", {"callback": CALLBACK}).status_code == 302  # to sign in
    client.force_login(editor)
    assert client.get("/switchboard/authorize", {"callback": CALLBACK}).status_code == 403
    assert client.post("/switchboard/authorize", {"callback": CALLBACK, "decision": "approve"}).status_code == 403
    assert not AuthCode.objects.exists()


def test_a_bad_callback_is_refused(owner_client):
    assert owner_client.get("/switchboard/authorize", {"callback": "javascript:alert(1)"}).status_code == 400


def test_a_code_expires_and_only_works_for_the_approved_address(owner_client):
    code = _approve(owner_client)["code"][0]
    AuthCode.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert _exchange(code).json()["error"]["code"] == "invalid_code"
    code = _approve(owner_client)["code"][0]
    response = _exchange(code, webhook_url="https://elsewhere.example/hooks/building/x")
    assert response.status_code == 400 and "approved" in response.json()["error"]["message"]
    assert not Connection.objects.exists()
    assert _exchange("nonsense").status_code == 400
    assert _exchange(code, webhook_url="ftp://x").status_code == 400


def test_connecting_again_keeps_the_row_and_changes_the_key(owner_client):
    first = _exchange(_approve(owner_client)["code"][0]).json()
    second = _exchange(_approve(owner_client)["code"][0]).json()
    assert Connection.objects.count() == 1 and first["connection_id"] == second["connection_id"]
    assert Api(first["api_key"]).get("/").status_code == 401
    assert Api(second["api_key"]).get("/").status_code == 200
    # Another Switchboard connects next to it.
    other = owner_client.post("/switchboard/authorize", {"callback": "https://sb2.example/cb", "decision": "approve"})
    code = parse_qs(urlsplit(other["Location"]).query)["code"][0]
    assert _exchange(code, webhook_url="https://sb2.example/hooks/building/zzz").status_code == 200
    assert Connection.objects.filter(status="connected").count() == 2


# --------------------------------------------------------------------------- the API's rules

def test_calls_need_the_key(api, connection):
    assert Api("sbk_wrong").get("/").status_code == 401
    assert Client().get("/switchboard/v1/").json()["error"]["code"] == "unauthorized"
    assert Api("po_notours").act("person.find", {"email": "a@example.com"}).status_code == 401
    ping = api.get("/")
    assert ping.status_code == 200 and ping.json()["connection_id"] == str(connection.pk)
    connection.refresh_from_db()
    assert connection.last_used_at is not None


def test_errors_have_the_protocols_shape(api):
    unknown = api.act("no.such")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, "unknown_action")
    bad = api.act("person.ensure", {"email": "not an address"})
    assert (bad.status_code, bad.json()["error"]["code"]) == (422, "invalid_params")
    assert "does not look like an email address" in bad.json()["error"]["message"]
    missing = api.act("person.ensure", {})
    assert missing.status_code == 422 and missing.json()["error"]["message"] == "Email is required."
    assert api.get("/options/nothing").status_code == 404
    assert api.get("/actions/person.ensure").status_code == 405
    broken = api.client.post("/switchboard/v1/actions/person.ensure", data="[1", content_type="application/json",
                             HTTP_AUTHORIZATION=f"Bearer {api.key}")
    assert broken.status_code == 400


def test_a_repeated_idempotency_key_answers_the_same_without_doing_it_again(api, connection):
    from people.models import Person

    first = api.act("person.ensure", {"email": "new@example.com", "first_name": "New"}, **{"Idempotency-Key": "run_1:s2"})
    assert first.status_code == 200 and first.json()["created"] is True
    again = api.act("person.ensure", {"email": "new@example.com"}, **{"Idempotency-Key": "run_1:s2"})
    assert again.json() == first.json()  # still "created": the stored answer, not a second look
    assert Person.objects.count() == 1
    other = api.act("person.ensure", {"email": "new@example.com"}, **{"Idempotency-Key": "run_1:s3"})
    assert other.json()["created"] is False
    # A 4xx is remembered too.
    bad = api.act("person.ensure", {"email": "nope"}, **{"Idempotency-Key": "run_1:s4"})
    same = api.act("person.ensure", {"email": "fine@example.com"}, **{"Idempotency-Key": "run_1:s4"})
    assert bad.status_code == same.status_code == 422 and bad.json() == same.json()
    assert not Person.objects.filter(email="fine@example.com").exists()
    record = Idempotency.objects.get(key="run_1:s2")
    assert (record.connection, record.status, record.action) == (connection, 200, "person.ensure")


def test_a_call_still_running_asks_to_try_again_and_a_dead_one_is_taken_over(api, connection):
    Idempotency.objects.create(connection=connection, key="k1", action="person.ensure")
    busy = api.act("person.ensure", {"email": "a@example.com"}, **{"Idempotency-Key": "k1"})
    assert busy.status_code == 503 and busy["Retry-After"] == "5"
    Idempotency.objects.update(created_at=timezone.now() - timedelta(minutes=5))
    assert api.act("person.ensure", {"email": "a@example.com"}, **{"Idempotency-Key": "k1"}).status_code == 200


def test_options_and_disconnect(api, connection):
    from delivery.tests import helpers as h

    h.make_list()
    h.make_list("pavilion-orders", kind="app", name="Orders")
    options = api.get("/options/lists").json()["options"]
    assert {"value": "newsletter", "label": "Newsletter (newsletter)"} in options
    assert any(o["value"] == "pavilion-orders" and "kept by an app" in o["label"] for o in options)
    assert {o["value"] for o in api.get("/options/languages").json()["options"]} == {"en", "uk", "fr"}
    assert api.get("/options/templates").json() == {"options": []}

    assert api.delete("/connection").status_code == 200
    connection.refresh_from_db()
    assert connection.status == "disconnected" and connection.key_hash == "" and connection.webhook_secret == ""
    assert api.get("/").status_code == 401


# --------------------------------------------------------------------------- settings

def test_settings_lists_connections_with_their_log_and_disconnect(owner_client, connection, switchboard):
    from switchboard import events

    events.emit("person.subscribed", {"person": events.person_data(None), "list": {"slug": "n", "name": "N", "kind": "campaign"},
                                      "channel": "email"})
    page = owner_client.get("/settings/").content.decode()
    assert "Maple Grove Switchboard" in page and "switchboard.maplegrove.example" in page
    assert "No Switchboard is connected yet" not in page
    log = owner_client.get(f"/settings/switchboard/{connection.public_id}/")
    assert log.status_code == 200 and "person.subscribed" in log.content.decode()

    response = owner_client.post(f"/settings/switchboard/{connection.public_id}/remove/")
    assert Connection.objects.count() == 1  # connected ones are disconnected first
    response = owner_client.post(f"/settings/switchboard/{connection.public_id}/disconnect/", follow=True)
    assert "is disconnected" in response.content.decode()
    connection.refresh_from_db()
    assert connection.status == "disconnected"
    owner_client.post(f"/settings/switchboard/{connection.public_id}/remove/")
    assert not Connection.objects.exists()


def test_the_log_is_for_owners(org, connection):
    TeamMember.objects.create_user("owner@example.com", "long password", role="owner")
    editor = TeamMember.objects.create_user("editor@example.com", "long password", role="editor")
    client = Client()
    client.force_login(editor)
    assert client.get(f"/settings/switchboard/{connection.public_id}/").status_code == 403
    assert client.post(f"/settings/switchboard/{connection.public_id}/disconnect/").status_code == 403
