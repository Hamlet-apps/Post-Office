"""Post Office settings. Everything deploy-specific comes from the environment."""
import base64
import hashlib
import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return str(env(name, "1" if default else "0")).lower() in ("1", "true", "yes", "on")


DEBUG = env_bool("DEBUG", False)
DEV_SECRET_KEY = "dev-only-secret-key-change-me"
SECRET_KEY = env("SECRET_KEY") or DEV_SECRET_KEY

# Used in tracking, unsubscribe and signup links.
PUBLIC_URL = (env("PUBLIC_URL") or "http://localhost:8000").rstrip("/")
CSRF_TRUSTED_ORIGINS = [PUBLIC_URL] if PUBLIC_URL.startswith("http") else []

# A Post Office people reach over https is a real deployment: it needs its own keys, and its
# cookies and pages are https-only. Anything else (http://localhost, the tests, building the
# Docker image) is development.
PRODUCTION = PUBLIC_URL.startswith("https://") and not DEBUG
_public_host = PUBLIC_URL.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
ALLOWED_HOSTS = [h.strip() for h in env("ALLOWED_HOSTS", _public_host if PRODUCTION else "*").split(",") if h.strip()]
if PRODUCTION:
    if SECRET_KEY == DEV_SECRET_KEY or len(SECRET_KEY) < 32:
        raise ImproperlyConfigured("Set SECRET_KEY to a long random string (32 characters or more) in .env.")
    if not env("ENCRYPTION_KEY"):
        raise ImproperlyConfigured(
            "Set ENCRYPTION_KEY in .env (see .env.example) and keep a copy somewhere safe: "
            "it encrypts saved passwords and keys, which can't be read without it.")
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(env("SECURE_HSTS_SECONDS", str(30 * 24 * 3600)))
    SECURE_CONTENT_TYPE_NOSNIFF = True
# HSTS stays on this host only, and off the browsers' preload list: the organization's other apps
# (Pavilion, Town Hall) may live on sibling subdomains, and the preload list is hard to leave.
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]

# Fernet key for secrets at rest. If ENCRYPTION_KEY is not a valid Fernet key,
# one is derived from it (or from SECRET_KEY in development).
_raw_key = env("ENCRYPTION_KEY") or SECRET_KEY
try:
    if len(base64.urlsafe_b64decode(_raw_key.encode())) != 32:
        raise ValueError
    ENCRYPTION_KEY = _raw_key
except Exception:
    ENCRYPTION_KEY = base64.urlsafe_b64encode(hashlib.sha256(_raw_key.encode()).digest()).decode()

TELEGRAM_MODE = env("TELEGRAM_MODE", "polling")  # polling or webhook
TELEGRAM_API_URL = (env("TELEGRAM_API_URL") or "https://api.telegram.org").rstrip("/")
ALLOW_PRIVATE_TARGETS = env_bool("ALLOW_PRIVATE_TARGETS", False)

# TODO(gatehouse): Gatehouse (OpenID Connect) sign-in is not implemented yet.
# Gatehouse itself does not exist yet, so Post Office only offers email and
# password sign-in. These variables are read so deployments can set them ahead
# of time, but nothing uses them. See README.md, "Gatehouse sign-in (to do)".
GATEHOUSE_ISSUER = env("GATEHOUSE_ISSUER", "")
GATEHOUSE_CLIENT_ID = env("GATEHOUSE_CLIENT_ID", "")
GATEHOUSE_CLIENT_SECRET = env("GATEHOUSE_CLIENT_SECRET", "")

# Switchboard (the switchboard app) needs no settings: an owner connects it from Switchboard's Buildings page.
# SWITCHBOARD_INLINE sends events on the calling thread instead of in the background; the tests set it.
SWITCHBOARD_INLINE = False

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "rest_framework",
    "core",
    "people",
    "channels",
    "content",
    "campaigns",
    "delivery",
    "commands",
    "switchboard",
    "public",
    "api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # No LocaleMiddleware: the staff screens are English until their Ukrainian and French
    # catalogues are complete. Reader-facing pages, emails and bot replies choose the
    # reader's language themselves (translation.override).
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.FirstRunMiddleware",
    "core.local_beat.LocalBeatMiddleware",  # without Redis: runs CELERY_BEAT_SCHEDULE in-process
]

ROOT_URLCONF = "postoffice.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context.shell",
            ],
        },
    },
]

WSGI_APPLICATION = "postoffice.wsgi.application"

DATABASES = {
    "default": dj_database_url.parse(
        env("DATABASE_URL") or f"sqlite:///{(BASE_DIR / 'db.sqlite3').as_posix()}",
        conn_max_age=60,
    )
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "core.TeamMember"
LOGIN_URL = "/sign-in/"
LOGIN_REDIRECT_URL = "/"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
]

# --- Redis, cache and Celery -------------------------------------------------
REDIS_URL = env("REDIS_URL", "")
if REDIS_URL:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}
    CELERY_BROKER_URL = REDIS_URL
    CELERY_TASK_ALWAYS_EAGER = False
else:
    # No Redis (local development and tests): run tasks inline, keep counters in memory.
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    CELERY_BROKER_URL = "memory://"
    CELERY_TASK_ALWAYS_EAGER = True
    CELERY_TASK_EAGER_PROPAGATES = True
CELERY_TASK_IGNORE_RESULT = True
CELERY_TIMEZONE = "UTC"
CELERY_BEAT_SCHEDULE = {
    "send-due-messages": {"task": "delivery.tasks.send_due_messages", "schedule": 15.0},
    "start-scheduled-campaigns": {"task": "campaigns.tasks.start_scheduled_campaigns", "schedule": 30.0},
    "recover-stuck-messages": {"task": "delivery.tasks.recover_stuck_messages", "schedule": 300.0},
    "check-bounces": {"task": "channels.tasks.check_bounces", "schedule": 600.0},
    "retention": {"task": "delivery.tasks.apply_retention", "schedule": 24 * 3600.0},
    "delete-unconfirmed": {"task": "people.tasks.delete_unconfirmed_subscriptions", "schedule": 24 * 3600.0},
    "switchboard-deliveries": {"task": "switchboard.tasks.deliver_due", "schedule": 5.0},
    "switchboard-prune": {"task": "switchboard.tasks.prune", "schedule": 24 * 3600.0},
}
if TELEGRAM_MODE == "polling":
    CELERY_BEAT_SCHEDULE["telegram-poll"] = {"task": "channels.tasks.poll_telegram", "schedule": 2.0}

# --- Internationalisation ----------------------------------------------------
LANGUAGE_CODE = "en"
LANGUAGES = [("en", "English"), ("uk", "Українська"), ("fr", "Français")]
# Languages that ship translated built-in wording (footer, public pages, bot replies).
SHIPPED_TRANSLATIONS = ["en", "uk", "fr"]
LOCALE_PATHS = [BASE_DIR / "locale"]
USE_I18N = True
USE_TZ = True
TIME_ZONE = "UTC"

# --- Static and media --------------------------------------------------------
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_USE_FINDERS = True  # serve static files straight from the apps when collectstatic has not run
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(env("MEDIA_ROOT") or BASE_DIR / "media")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
if env("AWS_STORAGE_BUCKET_NAME"):
    # Optional S3-compatible storage for uploaded images.
    STORAGES["default"] = {"BACKEND": "storages.backends.s3.S3Storage"}
    AWS_STORAGE_BUCKET_NAME = env("AWS_STORAGE_BUCKET_NAME")
    AWS_S3_ENDPOINT_URL = env("AWS_S3_ENDPOINT_URL")
    AWS_ACCESS_KEY_ID = env("AWS_ACCESS_KEY_ID")
    AWS_SECRET_ACCESS_KEY = env("AWS_SECRET_ACCESS_KEY")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["api.auth.BearerKeyAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": [],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "api.errors.exception_handler",
    "UNAUTHENTICATED_USER": None,
}

SESSION_COOKIE_SAMESITE = "Lax"
# Post Office's own cookie names: browsers keep cookies per host, not per port, so another Django app on the same
# address (Pavilion on localhost:8001, say) would otherwise share "sessionid" and "csrftoken" and sign people out
# of one when they sign in to the other, in the middle of connecting a building.
SESSION_COOKIE_NAME = "postoffice_session"
CSRF_COOKIE_NAME = "postoffice_csrftoken"
LANGUAGE_COOKIE_NAME = "postoffice_language"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
