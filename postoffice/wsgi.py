import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "postoffice.settings")
application = get_wsgi_application()

# Without Redis, start the background timer (Telegram polling, retries, scheduled
# campaigns) as soon as the server is up, not on the first page load: after a
# restart nobody may open a page for a while, and the bot would go quiet.
from core import local_beat  # noqa: E402  (needs Django set up first)

local_beat.start()
