"""Django settings for the Factory Traffic & Bay Interlock System.

SQLite is used deliberately so the project runs anywhere with no database
server to install (the assessment allows SQLite). Swap DATABASES for
PostgreSQL/MySQL in production — no model code depends on SQLite.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-change-me-in-production")
DEBUG = os.environ.get("DJANGO_DEBUG", "True") == "True"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "corsheaders",
    "traffic",
]

MIDDLEWARE = [
    # Added for production deploys (Render): silences `manage.py check
    # --deploy` warnings W001/W002. CSRF middleware is deliberately NOT
    # added: this is a stateless JSON API with no sessions or login
    # forms, so there is no CSRF token to check — adding it would break
    # every POST from the React console, which sends no CSRF cookie.
    # See DEPLOY.md / README section 4, assumption 7 (no auth).
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
        # The 1s background ticker and request threads both write to this
        # file; a generous busy-timeout lets a writer wait instead of
        # failing immediately with "database is locked".
        "OPTIONS": {"timeout": 30},
    }
}

# No password validation / auth UI needed for this assessment API.
AUTH_PASSWORD_VALIDATORS = []

# Production note (Render): HTTPS is terminated by Render's proxy, so
# SECURE_HSTS_SECONDS / SECURE_SSL_REDIRECT are deliberately NOT set
# here — setting SSL redirect in Django behind a TLS-terminating proxy
# without SECURE_PROXY_SSL_HEADER would redirect-loop. `manage.py check
# --deploy` therefore still reports W004/W008 (and W003 for CSRF, see
# the middleware comment above, and W009 if a short test SECRET_KEY is
# used — Render generates a long random one). None of those four break
# the demo; W001/W002 are fixed by the middleware above.

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Dhaka"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CORS_ALLOWED_ORIGINS = os.environ.get(
    "CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
).split(",")
CORS_ALLOW_ALL_ORIGINS = DEBUG  # dev convenience; set explicit origins in prod
# Live-demo support: the Vercel frontend URL is not known until the user
# deploys it, so in production the backend also accepts any
# https://*.vercel.app origin (django-cors-headers 4.6 supports this
# regex list). This does NOT open CORS to every site — only Vercel
# preview/production subdomains — and it works with DEBUG=False.
# Local dev is unchanged: localhost:5173 is in CORS_ALLOWED_ORIGINS above.
CORS_ALLOWED_ORIGIN_REGEXES = [
    r"^https://.*\.vercel\.app$",
]

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
}
