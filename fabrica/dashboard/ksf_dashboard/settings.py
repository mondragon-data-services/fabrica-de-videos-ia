"""Django settings for the local dashboard. No database: it reads the pipeline's SQLite index and manifests."""

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent.parent

SECRET_KEY = os.environ.get("DASHBOARD_SECRET_KEY") or secrets.token_urlsafe(48)
DEBUG = os.environ.get("DASHBOARD_DEBUG", "false").lower() == "true"
# Local tool: only loopback hosts by default.
ALLOWED_HOSTS = os.environ.get("DASHBOARD_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
# Optional shared token (?token=... once, then cookie) when exposing beyond localhost.
DASHBOARD_TOKEN = os.environ.get("DASHBOARD_TOKEN", "")

INSTALLED_APPS = ["ksf_dashboard"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "ksf_dashboard.views.TokenMiddleware",
]
ROOT_URLCONF = "ksf_dashboard.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": False,
    "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
}]
WSGI_APPLICATION = "ksf_dashboard.wsgi.application"
DATABASES: dict = {}
USE_TZ = True
TIME_ZONE = "UTC"
CSRF_COOKIE_HTTPONLY = False
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
