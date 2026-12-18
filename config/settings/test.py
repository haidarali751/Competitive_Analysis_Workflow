"""Hermetic test settings: SQLite, no threads, no network, no real crypto cost.

Deliberately NOT Postgres by default -- the suite stays fast and needs no
container. `pytest --ds=config.settings.dev` runs the same tests against the
compose Postgres to prove the migrations and the JSONField/ArrayField usage.
"""
from config.settings.base import *  # noqa: F401,F403
from foundation.background import tasks

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}

DEBUG = False
RECONCILER_ENABLED = False

# Deterministic: a background POST that lands after an assertion is a flaky test.
tasks.set_eager(True)

# Fixed, valid, and used nowhere else. A test must never depend on the real .env.
AUTH_JWT_SECRET = "test-jwt-secret-that-is-long-enough-abcdefghijklmnop"
SECRET_KEY = AUTH_JWT_SECRET
EMAIL_ENCRYPTION_KEY = "Yb7xZnGk3Qv1sJd8TpLw0RcMfHeUaIoN5yB2xKjVtQs="
N8N_CALLBACK_TOKEN = "test-callback-token"
N8N_CALLBACK_SECRET = "test-callback-secret"
N8N_WEBHOOK_URL = "http://n8n.invalid/webhook/competitive-analysis"
N8N_API_BASE = "http://n8n.invalid"
N8N_API_KEY = ""
PUBLIC_API_BASE_URL = "http://api.invalid"
GOOGLE_CLIENT_ID = "test-client-id.apps.googleusercontent.com"
GOOGLE_CLIENT_SECRET = "test-client-secret"
GOOGLE_REDIRECT_URI = "http://127.0.0.1:8082/api/email/callback"

# Throttles off: they key on client IP, and every test shares 127.0.0.1.
REST_FRAMEWORK = {**REST_FRAMEWORK, "DEFAULT_THROTTLE_RATES": {  # noqa: F405
    "identity": None, "hook": None, "sweep": None, "oauth_return": None}}

LOGGING = {**LOGGING, "root": {**LOGGING["root"], "level": "CRITICAL"}}  # noqa: F405
