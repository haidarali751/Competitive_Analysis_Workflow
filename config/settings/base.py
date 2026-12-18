"""Settings read from the inherited .env.

The .env in this repo was carried over verbatim from the predecessor project, so
every variable NAME it already used is honoured here unchanged. Where Django
disagrees with a value's format, the adapter is in this file -- not a request
for the operator to go and edit their working configuration.
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent.parent


# --------------------------------------------------------------------------
# .env loading
# --------------------------------------------------------------------------
def _load_dotenv(path: Path) -> None:
    """Minimal .env reader: real environment always wins.

    Deliberately not python-dotenv -- one less dependency, and the parsing rules
    are visible here rather than implied.
    """
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv(BASE_DIR / ".env")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


def env_list(name: str, default: list[str] | None = None) -> list[str]:
    raw = os.environ.get(name, "")
    if not raw.strip():
        return list(default or [])
    return [item.strip() for item in raw.split(",") if item.strip()]


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------
class DatabaseUrl:
    """Parse a DATABASE_URL into Django's DATABASES dict.

    The inherited value is `postgresql+psycopg2://...` -- a SQLAlchemy dialect
    string. Django has never understood the `+driver` suffix and would raise
    `ImproperlyConfigured: unknown database backend`. Stripping it here is why
    the existing .env works untouched.
    """

    BACKENDS = {
        "postgres": "django.db.backends.postgresql",
        "postgresql": "django.db.backends.postgresql",
        "sqlite": "django.db.backends.sqlite3",
    }

    def __init__(self, url: str) -> None:
        self.raw = (url or "").strip()

    def as_django(self) -> dict:
        if not self.raw:
            return {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": str(BASE_DIR / "db.sqlite3"),
            }

        scheme, _, rest = self.raw.partition("://")
        scheme = scheme.split("+", 1)[0].lower()  # <- drops '+psycopg2'
        engine = self.BACKENDS.get(scheme)
        if engine is None:
            raise ValueError(f"Unsupported DATABASE_URL scheme: {scheme!r}")

        if engine.endswith("sqlite3"):
            return {"ENGINE": engine, "NAME": rest or str(BASE_DIR / "db.sqlite3")}

        parsed = urlparse(f"{scheme}://{rest}")
        return {
            "ENGINE": engine,
            "NAME": (parsed.path or "/").lstrip("/"),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "",
            "PORT": str(parsed.port or ""),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,  # the equivalent of pool_pre_ping
            "ATOMIC_REQUESTS": False,
        }


DATABASES = {"default": DatabaseUrl(env("DATABASE_URL")).as_django()}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# --------------------------------------------------------------------------
# Core Django
# --------------------------------------------------------------------------
AUTH_JWT_SECRET = env("AUTH_JWT_SECRET")
# Falls back to the JWT secret so the inherited .env needs no new value. They are
# used for different things and never interchanged.
SECRET_KEY = env("DJANGO_SECRET_KEY") or AUTH_JWT_SECRET or "insecure-dev-only"
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", ["127.0.0.1", "localhost", "api", "testserver"])

# No auth, sessions, admin, messages or staticfiles: this project has no
# browser UI, no server-rendered forms and no Django user model -- identity is
# its own app with its own token scheme. Each omitted contrib app is a surface
# that would otherwise sit next to a token-bearing API doing nothing.
INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "rest_framework",
    "corsheaders",
    "foundation.apps.FoundationConfig",
    "identity.apps.IdentityConfig",
    "comparisons.apps.ComparisonsConfig",
    "orchestration.apps.OrchestrationConfig",
    "mailboxes.apps.MailboxesConfig",
]

# No sessions, no admin, no CSRF: this is a bearer-token API plus a static demo
# page. Cookies are never issued, so there is no cookie to forge.
MIDDLEWARE = [
    "foundation.http.RequestIdMiddleware",
    "foundation.http.BodySizeCapMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "foundation.http.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
AUTH_USER_MODEL = "identity.Customer"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": False,
        "OPTIONS": {"context_processors": []},
    }
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

APPEND_SLASH = False  # an API 404 beats a surprise redirect that drops the body


# --------------------------------------------------------------------------
# DRF
# --------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["identity.authentication.JwtAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "foundation.errors.drf_exception_handler",
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_THROTTLE_RATES": {
        "identity": env("AUTH_RATE_LIMIT", "10/minute"),
        "hook": "60/minute",
        "sweep": "10/minute",
        "oauth_return": "20/minute",
    },
}


# --------------------------------------------------------------------------
# CORS
# --------------------------------------------------------------------------
# This API has no browser UI of its own, and nothing cross-origin is expected to
# call it, so the default is to allow none. '*' in the inherited .env is
# honoured only with DEBUG on -- a wildcard must never be a production default.
_cors = env_list("CORS_ORIGINS")
CORS_ALLOW_ALL_ORIGINS = DEBUG and ("*" in _cors)
CORS_ALLOWED_ORIGINS = [o for o in _cors if o != "*"]
CORS_ALLOW_CREDENTIALS = False


# --------------------------------------------------------------------------
# Auth / tokens
# --------------------------------------------------------------------------
AUTH_JWT_ALGORITHM = env("AUTH_JWT_ALGORITHM", "HS256")
AUTH_ACCESS_TOKEN_TTL = env_int("AUTH_ACCESS_TOKEN_TTL", 900)
AUTH_REFRESH_TOKEN_TTL = env_int("AUTH_REFRESH_TOKEN_TTL", 2_592_000)
AUTH_MAX_FAILED_SIGNINS = env_int("AUTH_MAX_FAILED_LOGINS", 5)
AUTH_LOCKOUT_MINUTES = env_int("AUTH_LOCKOUT_MINUTES", 15)
TOKEN_ISSUER = env("TOKEN_ISSUER", "competitive-analysis-api")
TOKEN_AUDIENCE = env("TOKEN_AUDIENCE", "competitive-analysis-client")


# --------------------------------------------------------------------------
# n8n bridge
# --------------------------------------------------------------------------
N8N_WEBHOOK_URL = env("N8N_WEBHOOK_URL")
N8N_CALLBACK_SECRET = env("N8N_CALLBACK_SECRET")
N8N_CALLBACK_TOKEN = env("N8N_CALLBACK_TOKEN")
N8N_TIMEOUT_SECONDS = env_int("N8N_TIMEOUT_SECONDS", 10)
PUBLIC_API_BASE_URL = env("PUBLIC_API_BASE_URL", "http://127.0.0.1:8082")
ANALYSIS_RUN_TIMEOUT_MINUTES = env_int("ANALYSIS_RUN_TIMEOUT_MINUTES", 15)


def _derive_api_base(webhook_url: str) -> str:
    """n8n's REST API lives at the same origin as its webhook."""
    if not webhook_url:
        return ""
    parsed = urlparse(webhook_url)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


N8N_API_BASE = env("N8N_API_BASE") or _derive_api_base(N8N_WEBHOOK_URL)
# Optional. Without it the reconciler cannot ask n8n what happened and falls
# back to the time-based sweep, which is the predecessor's behaviour.
N8N_API_KEY = env("N8N_API_KEY")

RECONCILER_ENABLED = env_bool("RECONCILER_ENABLED", True)
RECONCILER_INTERVAL_SECONDS = env_int("RECONCILER_INTERVAL_SECONDS", 60)
# How long after n8n reports `success` we still wait for the callback before
# calling it lost. Covers a callback in flight while the reconciler ticks.
RECONCILER_CALLBACK_GRACE_SECONDS = env_int("RECONCILER_CALLBACK_GRACE_SECONDS", 120)


# --------------------------------------------------------------------------
# Customer-owned Gmail
# --------------------------------------------------------------------------
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET")
# Points at the LEGACY path on purpose: that exact URI is registered on the live
# OAuth client. config/urls.py mounts the view at both the legacy path and the
# versioned one, so this value needs no change. See README to retire the alias.
GOOGLE_REDIRECT_URI = env("GOOGLE_REDIRECT_URI", "http://127.0.0.1:8082/api/email/callback")
EMAIL_ENCRYPTION_KEY = env("EMAIL_ENCRYPTION_KEY")
EMAIL_OAUTH_STATE_TTL = env_int("EMAIL_OAUTH_STATE_TTL", 600)
EMAIL_TIMEOUT_SECONDS = env_int("EMAIL_TIMEOUT_SECONDS", 20)

# NOTE: feature predicates over these values live in foundation/config.py, not
# here. Django's Settings object copies only UPPERCASE module attributes, so a
# function defined in this file would never reach django.conf.settings.


# --------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------
LOG_LEVEL = env("LOG_LEVEL", "INFO").upper()
LOG_DIR = BASE_DIR / "logs"


def _log_file_is_writable() -> bool:
    """Can we actually open logs/app.log for append?

    Django builds the handlers while it configures settings, so an unwritable
    directory raises before a single line of application code runs -- and the
    traceback blames logging rather than the mount. That happens for real: a
    read-only bind mount, a container user without write access to /app, or a
    checkout on a read-only filesystem. None of those is a reason to refuse to
    start, because the console handler still works and compose captures it.

    So: probe once, and fall back to console-only. Losing the file is a
    degradation worth announcing, not a reason to take the service down.
    """
    try:
        LOG_DIR.mkdir(exist_ok=True)
        with open(LOG_DIR / "app.log", "a", encoding="utf-8"):
            return True
    except OSError:
        return False


_LOG_TO_FILE = _log_file_is_writable()
_LOG_HANDLERS = ["console", "file"] if _LOG_TO_FILE else ["console"]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    # The inherited .env sets LOG_LEVEL=DEBUG, so redaction is attached to every
    # handler rather than trusted to call sites.
    "filters": {"redact": {"()": "foundation.logging_filters.CredentialRedactingFilter"}},
    "formatters": {
        "standard": {
            "format": "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            "datefmt": "%Y-%m-%d %H:%M:%S",
        }
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "standard",
                    "filters": ["redact"]},
        # Declared either way: an unreferenced handler is never opened, so this
        # costs nothing when the directory turned out to be unwritable.
        "file": {"class": "logging.FileHandler", "filename": str(LOG_DIR / "app.log"),
                 "encoding": "utf-8", "formatter": "standard", "filters": ["redact"]},
    },
    "root": {"handlers": _LOG_HANDLERS, "level": LOG_LEVEL},
    "loggers": {
        # httpx logs full request URLs at INFO, which can carry a token in a query.
        "httpx": {"handlers": _LOG_HANDLERS, "level": "WARNING", "propagate": False},
        "httpcore": {"handlers": _LOG_HANDLERS, "level": "WARNING", "propagate": False},
    },
}
