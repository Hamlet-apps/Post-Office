import json
from unittest import mock

import httpx
import pytest
from django.core.cache import cache
from django.test import Client

from commands.tests.test_commands import FakeTelegram
from core.models import TeamMember
from delivery.tests import helpers
from switchboard.models import Connection

HOOK = "https://switchboard.maplegrove.example/hooks/building/tok123"


class FakeSwitchboard:
    """Stands in for Switchboard's side: records every signed POST and answers as told."""

    def __init__(self):
        self.calls = []  # (url, payload, headers)
        self.answers = {}  # url ending -> httpx.Response, an exception, or a function of the payload
        self.default = (202, {"ok": True, "runs": 1})

    def answer(self, ending, status=200, body=None, error=None):
        self.answers[ending] = error if error is not None else (status, body if body is not None else {})

    def __call__(self, url, content=b"", headers=None, **kwargs):
        payload = json.loads(content)
        self.calls.append((url, payload, headers or {}))
        self.raw = content
        found = self.default
        for ending, answer in self.answers.items():
            if url.endswith(ending):
                found = answer
        if isinstance(found, Exception):
            raise found
        status, body = found
        return httpx.Response(status, text=json.dumps(body), request=httpx.Request("POST", url))

    def events(self, event_type=None):
        return [p for url, p, _h in self.calls if url == HOOK and (event_type is None or p.get("type") == event_type)]

    def resumes(self):
        return [(url, p) for url, p, _h in self.calls if "/resume/" in url]


@pytest.fixture(autouse=True)
def _settings(settings):
    settings.PUBLIC_URL = "https://post.maplegrove.example"
    settings.SWITCHBOARD_INLINE = True
    settings.ALLOW_PRIVATE_TARGETS = True
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def org(db):
    return helpers.make_org()


@pytest.fixture
def switchboard():
    """Switchboard faked at the HTTP client; events go out at once instead of after the test's transaction."""
    fake = FakeSwitchboard()
    at_once = mock.Mock(on_commit=lambda send: send())
    with mock.patch("switchboard.events.httpx.post", fake), mock.patch("switchboard.events.transaction", at_once):
        yield fake


@pytest.fixture
def telegram():
    FakeTelegram.sent, FakeTelegram.menus, FakeTelegram.callbacks, FakeTelegram.fail_with = [], [], [], None
    FakeTelegram.cleared, FakeTelegram.removed, FakeTelegram.edits = [], [], []
    with mock.patch("channels.telegram.TelegramClient", FakeTelegram):
        yield FakeTelegram


@pytest.fixture
def smtp():
    with helpers.FakeSMTP() as fake:
        yield fake


def make_connection(name="Maple Grove Switchboard", url=HOOK):
    connection = Connection(name=name, webhook_url=url)
    key, _secret = connection.issue_credentials()
    connection.save()
    connection.key = key
    return connection


@pytest.fixture
def connection(org):
    return make_connection()


class Api:
    """Switchboard calling Post Office with its key."""

    def __init__(self, key):
        self.client, self.key = Client(), key

    def _headers(self, extra):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {self.key}"}
        for name, value in (extra or {}).items():
            headers["HTTP_" + name.upper().replace("-", "_")] = value
        return headers

    def get(self, path, **headers):
        return self.client.get("/switchboard/v1" + path, **self._headers(headers))

    def delete(self, path):
        return self.client.delete("/switchboard/v1" + path, **self._headers(None))

    def act(self, name, body=None, **headers):
        return self.client.post(f"/switchboard/v1/actions/{name}", data=json.dumps(body or {}), content_type="application/json",
                                **self._headers(headers))


@pytest.fixture
def api(connection):
    return Api(connection.key)


@pytest.fixture
def owner_client(org):
    owner = TeamMember.objects.create_user("owner@example.com", "long password", role="owner", name="Olena Owner")
    client = Client()
    client.force_login(owner)
    return client
