"""The background timer without Redis (core/local_beat.py)."""
from unittest import mock

import pytest

from core import local_beat

pytestmark = pytest.mark.django_db


def test_it_runs_the_beat_schedule_and_only_without_redis(settings):
    settings.REDIS_URL = ""
    settings.LOCAL_BEAT = True
    settings.CELERY_BEAT_SCHEDULE = {"due": {"task": "delivery.tasks.send_due_messages", "schedule": 15.0}}
    ran = []
    with mock.patch("delivery.tasks.send_due_messages", lambda: ran.append("due")), \
            mock.patch("core.local_beat.time.sleep", side_effect=StopIteration):
        try:
            local_beat._loop()
        except StopIteration:
            pass
    assert ran == ["due"]

    assert local_beat.enabled()
    settings.REDIS_URL = "redis://localhost:6379/0"
    assert not local_beat.enabled()  # Celery beat does it
    settings.REDIS_URL = ""
    settings.LOCAL_BEAT = False
    assert not local_beat.enabled()  # the tests


def test_the_server_starts_the_timer_without_waiting_for_a_page(settings):
    import importlib

    import postoffice.wsgi

    with mock.patch("core.local_beat.start") as start:
        importlib.reload(postoffice.wsgi)
    start.assert_called_once_with()
