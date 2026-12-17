"""The Commands screen with "Pass it to: Switchboard": choosing a workflow, read live from Switchboard."""
import httpx
import pytest

from channels.models import TelegramBot
from commands.models import Command
from core.views import save_languages
from switchboard import events

from .conftest import HOOK, make_connection

pytestmark = pytest.mark.django_db

WORKFLOWS = [{"id": "wf_12", "name": "My shifts", "enabled": True, "url": "https://switchboard.maplegrove.example/workflows/12/"},
             {"id": "wf_13", "name": "Feedback", "enabled": False, "url": "https://switchboard.maplegrove.example/workflows/13/"}]


@pytest.fixture
def bot(org, telegram):
    save_languages(["en", "uk", "fr"], "en")
    return TelegramBot.objects.create(name="Maple Grove", username="MapleGroveBot", token="123:test-token")


@pytest.fixture
def listed(switchboard):
    switchboard.answer("/workflows", 200, {"workflows": WORKFLOWS})
    return switchboard


def _picker(client, bot, command=None):
    cmd = f"&cmd={command.public_id}" if command else ""
    return client.get(f"/commands/workflows/?bot={bot.public_id}{cmd}").content.decode()


def test_the_picker_reads_the_workflows_from_switchboard(bot, connection, owner_client, listed):
    html = _picker(owner_client, bot)
    url, payload, headers = listed.calls[0]
    assert url == HOOK + "/workflows" and payload == {"trigger": "telegram.command"}
    assert headers["X-Switchboard-Signature"] == events.sign(connection.webhook_secret, listed.raw)
    assert f'value="{connection.public_id}:wf_12"' in html and ">My shifts<" in html
    assert "Feedback (switched off)" in html
    assert 'data-url="https://switchboard.maplegrove.example/workflows/12/"' in html and "Open in Switchboard" in html


def test_the_picker_explains_what_to_do_when_there_is_nothing_to_choose(bot, owner_client, switchboard):
    html = _picker(owner_client, bot)
    assert "No Switchboard is connected yet" in html and "Telegram command received" in html
    assert not switchboard.calls
    make_connection()
    switchboard.answer("/workflows", 200, {"workflows": []})
    html = _picker(owner_client, bot)
    assert "No workflow starts with a Telegram command yet" in html
    assert "make a workflow that starts with “Telegram command received”" in html and "Check again" in html
    switchboard.answer("/workflows", error=httpx.ConnectError("down"))
    assert "Switchboard could not be reached" in _picker(owner_client, bot)
    switchboard.answer("/workflows", 404, {})
    assert "It may need updating" in _picker(owner_client, bot)


def test_saving_a_switchboard_command_keeps_the_workflow_and_its_name(bot, connection, owner_client, listed, telegram):
    page = owner_client.get(f"/commands/?bot={bot.public_id}&new=1").content.decode()
    assert "Pass it to" in page and "Web address" in page
    data = {"bot": bot.public_id, "name": "shifts", "target": "switchboard", "workflow": f"{connection.public_id}:wf_12",
            "desc_en": "My upcoming shifts", "enabled": "on", "url": "", "method": "POST"}
    response = owner_client.post("/commands/save/", data)
    assert response.status_code == 302
    command = Command.objects.get()
    assert (command.target, command.connection, command.workflow_id, command.workflow_name) == (
        "switchboard", connection, "wf_12", "My shifts")
    assert (command.url, command.body) == ("", "")

    page = owner_client.get(f"/commands/?bot={bot.public_id}").content.decode()
    assert "Switchboard" in page and 'Workflow "My shifts"' in page  # the list
    editor = owner_client.get(f"/commands/?bot={bot.public_id}&cmd={command.public_id}").content.decode()
    assert f'value="{connection.public_id}:wf_12" data-url="https://switchboard.maplegrove.example/workflows/12/" selected' in editor

    # Nothing chosen, or a workflow Switchboard does not have: not saved.
    assert owner_client.post("/commands/save/", {**data, "name": "other", "workflow": ""}).status_code == 422
    refused = owner_client.post("/commands/save/", {**data, "name": "other", "workflow": f"{connection.public_id}:wf_99"})
    assert refused.status_code == 422 and "no longer in Switchboard" in refused.content.decode()
    assert Command.objects.count() == 1

    # Back to a web address: the workflow is forgotten.
    owner_client.post("/commands/save/", {**data, "id": command.public_id, "target": "http",
                                          "url": "https://hooks.maplegrove.example/shifts"})
    command.refresh_from_db()
    assert (command.target, command.connection, command.workflow_id, command.workflow_name) == ("http", None, "", "")


def test_a_saved_workflow_that_switchboard_no_longer_lists_is_shown_as_missing(bot, connection, owner_client, switchboard):
    command = Command.objects.create(bot=bot, name="shifts", target="switchboard", connection=connection, workflow_id="wf_12",
                                     workflow_name="My shifts")
    switchboard.answer("/workflows", 200, {"workflows": WORKFLOWS[1:]})
    editor = owner_client.get(f"/commands/?bot={bot.public_id}&cmd={command.public_id}").content.decode()
    assert "My shifts (not found in Switchboard)" in editor and "The saved workflow was not found" in editor
    # Saving the other fields while Switchboard is down keeps the workflow as it was.
    switchboard.answer("/workflows", error=httpx.ConnectError("down"))
    response = owner_client.post("/commands/save/", {"bot": bot.public_id, "id": command.public_id, "name": "shifts",
                                                     "target": "switchboard", "workflow": f"{connection.public_id}:wf_12",
                                                     "desc_en": "Shifts"})
    assert response.status_code == 302
    command.refresh_from_db()
    assert command.workflow_name == "My shifts" and command.descriptions == {"en": "Shifts"}


def test_send_a_test_checks_the_workflow_without_starting_it(bot, connection, owner_client, listed):
    data = {"bot": bot.public_id, "name": "shifts", "target": "switchboard", "workflow": f"{connection.public_id}:wf_12"}
    html = owner_client.post("/commands/test/", data).content.decode()
    assert "“My shifts” is switched on in Switchboard" in html and "/shifts" in html
    html = owner_client.post("/commands/test/", {**data, "workflow": f"{connection.public_id}:wf_13"}).content.decode()
    assert "“Feedback” is switched off in Switchboard" in html
    html = owner_client.post("/commands/test/", {**data, "workflow": f"{connection.public_id}:wf_99"}).content.decode()
    assert "no longer in Switchboard" in html
    html = owner_client.post("/commands/test/", {**data, "workflow": ""}).content.decode()
    assert "Choose the workflow" in html
    assert all(url.endswith("/workflows") for url, _p, _h in listed.calls)  # no event was sent


def test_the_preview_shows_what_the_workflow_gets(bot, connection, owner_client, listed):
    html = owner_client.post("/commands/preview/", {"bot": bot.public_id, "name": "shifts", "target": "switchboard",
                                                    "workflow": f"{connection.public_id}:wf_12"}).content.decode()
    assert "conversation" in html and "telegram_id" in html and "taras@example.com" in html


def test_a_disconnected_switchboard_shows_in_the_list_and_cannot_be_chosen(bot, connection, owner_client, listed):
    command = Command.objects.create(bot=bot, name="shifts", target="switchboard", connection=connection, workflow_id="wf_12",
                                     workflow_name="My shifts")
    connection.revoke()
    page = owner_client.get(f"/commands/?bot={bot.public_id}&cmd={command.public_id}")
    assert page.status_code == 200 and "No Switchboard is connected yet" in page.content.decode()
    response = owner_client.post("/commands/save/", {"bot": bot.public_id, "name": "new", "target": "switchboard",
                                                     "workflow": f"{connection.public_id}:wf_12"})
    assert response.status_code == 422
