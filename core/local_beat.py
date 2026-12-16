"""The background timer, for a Post Office running without Redis (local development).

With Redis, Celery beat runs CELERY_BEAT_SCHEDULE: retries of emails that failed for a
moment, scheduled campaigns, bounce checks. Without it there is no beat, so those
would wait forever. One daemon thread per server process runs the same schedule
in-process: postoffice/wsgi.py starts it when the server starts (runserver and
gunicorn both load it), and LocalBeatMiddleware on the first request in case it was
not. It never starts when REDIS_URL is set, nor when LOCAL_BEAT is off (the tests
turn it off), and management commands such as migrate never load wsgi.py.
"""
import importlib
import logging
import threading
import time

from django.conf import settings
from django.db import close_old_connections

logger = logging.getLogger(__name__)

TICK = 5  # seconds between looks at the schedule
_started = threading.Event()


def _run(task_path):
    module, _sep, name = task_path.rpartition(".")
    task = getattr(importlib.import_module(module), name)
    close_old_connections()
    try:
        task()
    except Exception:  # noqa: BLE001 - one failing job never stops the timer
        logger.warning("The local timer could not run %s", task_path, exc_info=True)
    finally:
        close_old_connections()


def _loop():
    due = {}
    while True:
        now = time.monotonic()
        for key, entry in settings.CELERY_BEAT_SCHEDULE.items():
            if now >= due.get(key, 0):
                due[key] = now + float(entry["schedule"])
                _run(entry["task"])
        time.sleep(TICK)


def enabled():
    return not settings.REDIS_URL and getattr(settings, "LOCAL_BEAT", True)


def start():
    if _started.is_set() or not enabled():
        return
    _started.set()
    threading.Thread(target=_loop, name="post-office-local-beat", daemon=True).start()
    logger.info("No Redis: running the background timer in this process")


class LocalBeatMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start()
        return self.get_response(request)
