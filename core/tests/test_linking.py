"""Connecting a building with one click (core/linking.py, INTEGRATION.md section 0).

The building is faked: httpx.get answers its /.well-known/post-office and
httpx.post its token address.
"""
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from django.core.cache import cache
from django.test import Client

from core.models import Building, Organization, TeamMember, hash_key

pytestmark = pytest.mark.django_db

PAVILION = "https://pavilion.maplegrove.example"
WELL_KNOWN = {"name": "Maple Grove Café", "kind": "pavilion",
              "authorize_url": "/post-office/authorize", "token_url": "/post-office/v1/token"}


@pytest.fixture(autouse=True)
def _fresh(settings):
    cache.clear()
    settings.PUBLIC_URL = "https://post.maplegrove.example"


@pytest.fixture
def client():
    org = Organization.get()
    org.name = "Maple Grove Community Centre"
    org.setup_complete = True
    org.save()
    owner = TeamMember.objects.create_user("andrew@maplegrove.example", "long password", role="owner", name="Andrew")
    c = Client(HTTP_HOST="post.maplegrove.example")  # the address buildings send people back to (PUBLIC_URL)
    c.force_login(owner)
    return c


def _response(status, data=None, url=PAVILION):
    return httpx.Response(status, json=data, request=httpx.Request("GET", url))


def _start(client, answer=None, address="pavilion.maplegrove.example"):
    with mock.patch("core.linking.httpx.get", return_value=_response(200, answer or WELL_KNOWN)) as get:
        response = client.post("/settings/buildings/connect/", {"base_url": address})
    return response, get


def _query(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def _come_back(client, state, status=200, answer=None, **params):
    sent = {}

    def post(url, json=None, **kwargs):
        sent.update(url=url, body=json)
        return _response(status, answer if answer is not None else {"ok": True, "name": "Maple Grove Café"}, url)

    with mock.patch("core.linking.httpx.post", side_effect=post):
        response = client.get("/settings/buildings/callback/", {"state": state, **params})
    return response, sent


def test_connect_sends_the_owner_to_the_apps_approval_screen(client):
    response, get = _start(client)
    assert get.call_args.args[0] == PAVILION + "/.well-known/post-office"
    assert response.status_code == 302
    location = response["Location"]
    assert location.startswith(PAVILION + "/post-office/authorize?")
    query = _query(location)
    assert query["callback"] == "https://post.maplegrove.example/settings/buildings/callback/"
    assert query["name"] == "Maple Grove Community Centre" and query["state"]
    assert not Building.objects.exists()  # nothing until the app accepts the key


def test_approving_hands_the_key_to_the_app_and_saves_it(client):
    state = _query(_start(client)[0]["Location"])["state"]
    response, sent = _come_back(client, state, code="one-time")
    assert response.status_code == 302 and response["Location"].endswith("/settings/#st-bld")
    assert sent["url"] == PAVILION + "/post-office/v1/token"
    body = sent["body"]
    assert body["code"] == "one-time" and body["api_key"].startswith("po_bld_")
    assert body["api_url"] == "https://post.maplegrove.example/api/v1/"
    building = Building.objects.get()
    assert (building.name, building.kind, building.base_url) == ("Maple Grove Café", "pavilion", PAVILION)
    assert building.key_hash == hash_key(body["api_key"])
    page = client.get("/settings/").content.decode()
    assert "is connected" in page and body["api_key"] not in page


def test_the_key_works_on_the_api(client):
    state = _query(_start(client)[0]["Location"])["state"]
    _, sent = _come_back(client, state, code="c")
    api = Client().put("/api/v1/lists/customers", {"name": "Customers", "kind": "app"}, content_type="application/json",
                       HTTP_AUTHORIZATION=f"Bearer {sent['body']['api_key']}")
    assert api.status_code in (200, 201)


def test_cancelling_in_the_app_saves_nothing(client):
    state = _query(_start(client)[0]["Location"])["state"]
    response, sent = _come_back(client, state, error="access_denied")
    assert not sent and not Building.objects.exists()
    assert "approval was cancelled" in client.get(response["Location"]).content.decode()


def test_a_wrong_state_is_refused(client):
    _start(client)
    _, sent = _come_back(client, "forged", code="c")
    assert not sent and not Building.objects.exists()


def test_a_state_is_used_once(client):
    state = _query(_start(client)[0]["Location"])["state"]
    _come_back(client, state, code="c")
    _, sent = _come_back(client, state, code="c")
    assert not sent and Building.objects.count() == 1


def test_if_the_app_refuses_the_code_nothing_changes(client):
    building = Building.objects.create(name="Pavilion", kind="pavilion", base_url=PAVILION)
    old_key = building.issue_key()
    state = _query(_start(client)[0]["Location"])["state"]
    response, _ = _come_back(client, state, status=400, answer={"error": {"code": "invalid_code"}}, code="c")
    building.refresh_from_db()
    assert building.key_hash == hash_key(old_key)
    assert "did not accept the connection" in client.get(response["Location"]).content.decode()


def test_reconnecting_rekeys_the_same_building(client):
    building = Building.objects.create(name="Our café", kind="pavilion", base_url=PAVILION)
    old_key = building.issue_key()
    with mock.patch("core.linking.httpx.get", return_value=_response(200, WELL_KNOWN)):
        location = client.post(f"/settings/buildings/{building.public_id}/reconnect/")["Location"]
    _, sent = _come_back(client, _query(location)["state"], code="c")
    building.refresh_from_db()
    assert Building.objects.count() == 1 and building.name == "Our café"
    assert building.key_hash == hash_key(sent["body"]["api_key"]) != hash_key(old_key)


def test_a_hand_made_building_without_an_address_is_matched_by_kind(client):
    building = Building.objects.create(name="Pavilion", kind="pavilion")
    state = _query(_start(client)[0]["Location"])["state"]
    _come_back(client, state, code="c")
    building.refresh_from_db()
    assert Building.objects.count() == 1 and building.base_url == PAVILION and building.key_hash


def test_an_address_that_is_not_a_hamlet_app_says_so(client):
    with mock.patch("core.linking.httpx.get", return_value=_response(404, {})):
        response = client.post("/settings/buildings/connect/", {"base_url": "example.org"})
    assert response.status_code == 422 and "did not answer like a Hamlet app" in response.content.decode()
    with mock.patch("core.linking.httpx.get", side_effect=httpx.ConnectError("nope")):
        response = client.post("/settings/buildings/connect/", {"base_url": "example.org"})
    assert response.status_code == 422 and "Could not reach" in response.content.decode()


def test_only_owners_can_connect(client):
    TeamMember.objects.create_user("editor@maplegrove.example", "long password", role="editor")
    editor = Client()
    editor.force_login(TeamMember.objects.get(email="editor@maplegrove.example"))
    assert editor.post("/settings/buildings/connect/", {"base_url": PAVILION}).status_code == 403
    assert editor.get("/settings/buildings/callback/", {"state": "x", "code": "c"}).status_code == 403


def test_setup_connects_the_same_way_and_comes_back_to_step_four(client):
    org = Organization.get()
    org.setup_complete = False
    org.save()
    from core.views import save_languages

    save_languages(["en"], "en")
    with mock.patch("core.linking.httpx.get", return_value=_response(200, WELL_KNOWN)):
        location = client.post("/setup/4/", {"base_url": PAVILION, "connect": "1"})["Location"]
    response, _ = _come_back(client, _query(location)["state"], code="c")
    assert response["Location"] == "/setup/4/"
    assert "Maple Grove Café" in client.get("/setup/4/").content.decode()


def test_a_building_can_start_connecting_and_gets_the_owner_back(client):
    page = client.get("/settings/buildings/connect/", {"address": PAVILION, "return_to": PAVILION + "/admin/email"})
    body = page.content.decode()
    assert page.status_code == 200 and "asked to connect to Post Office" in body
    assert f'value="{PAVILION}/admin/email"' in body
    with mock.patch("core.linking.httpx.get", return_value=_response(200, WELL_KNOWN)):
        location = client.post("/settings/buildings/connect/", {"base_url": PAVILION, "return_to": PAVILION + "/admin/email"})["Location"]
    response, _ = _come_back(client, _query(location)["state"], code="c")
    assert response["Location"] == PAVILION + "/admin/email?post_office=connected"
    assert Building.objects.get().key_hash


def test_return_to_on_another_host_is_ignored(client):
    with mock.patch("core.linking.httpx.get", return_value=_response(200, WELL_KNOWN)):
        location = client.post("/settings/buildings/connect/", {"base_url": PAVILION, "return_to": "https://evil.example/x"})["Location"]
    response, _ = _come_back(client, _query(location)["state"], code="c")
    assert response["Location"].endswith("/settings/#st-bld")


def test_connecting_from_another_address_than_the_public_one_says_where_to_go(client):
    other = Client(HTTP_HOST="127.0.0.1")
    other.force_login(TeamMember.objects.get())
    with mock.patch("core.linking.httpx.get") as get:
        response = other.post("/settings/buildings/connect/", {"base_url": "pavilion.maplegrove.example"})
    get.assert_not_called()
    assert "Open Post Office at https://post.maplegrove.example" in response.content.decode()


def test_a_lost_session_says_so(client):
    fresh = Client(HTTP_HOST="post.maplegrove.example")
    fresh.force_login(TeamMember.objects.get())  # signed in again on the way: the attempt is gone
    response = fresh.get("/settings/buildings/callback/?code=abc&state=xyz", follow=True)
    assert "lost the connection you started" in response.content.decode()


def test_post_office_has_its_own_cookie_names(settings):
    from django.conf import settings as live
    assert (live.SESSION_COOKIE_NAME, live.CSRF_COOKIE_NAME) == ("postoffice_session", "postoffice_csrftoken")

