"""Django settings for the FRANK Hackathon claims assistant.

Every secret and every deploy-specific value comes from the environment (see .env.example).
"""

import os
from datetime import timedelta
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-key")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS", "")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "apps.advisors",
    "apps.clients",
    "apps.cases",
    "apps.agent",
    "apps.rag",
    "apps.channels",
    "apps.evals",
    "apps.stats",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

DATABASES = {
    "default": dj_database_url.parse(
        env("DATABASE_URL", f"sqlite:///{BASE_DIR / 'db.sqlite3'}"), conn_max_age=60
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
]

LANGUAGE_CODE = "pt-pt"
TIME_ZONE = "Europe/Lisbon"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/api/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/api/media/"
MEDIA_ROOT = Path(env("MEDIA_ROOT", str(BASE_DIR / "media")))
DATA_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:5173")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "UNAUTHENTICATED_USER": None,
    "URL_FORMAT_OVERRIDE": None,  # ?format=pdf|json is ours (case export)
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=8),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
}

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# --- Anthropic -------------------------------------------------------------------------------
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
ANTHROPIC_MODEL = env("ANTHROPIC_MODEL", "claude-opus-5-5")
# Effort is the only depth control on the current models (thinking cannot be disabled).
ANTHROPIC_EFFORT = env("ANTHROPIC_EFFORT", "medium")
# Server-side refusal fallback ("default" routes by refusal category). Empty disables it.
ANTHROPIC_FALLBACKS = env("ANTHROPIC_FALLBACKS", "default")
ANTHROPIC_MAX_TOKENS = int(env("ANTHROPIC_MAX_TOKENS", "8000"))
ANTHROPIC_TIMEOUT_S = float(env("ANTHROPIC_TIMEOUT_S", "90"))

# --- Agent harness ---------------------------------------------------------------------------
AGENT_MAX_STEPS = int(env("AGENT_MAX_STEPS", "6"))
AGENT_MAX_ATTEMPTS = int(env("AGENT_MAX_ATTEMPTS", "3"))

# --- RAG -------------------------------------------------------------------------------------
# "ardumaker" uses the real ArduMaker RAG API; "local" is an in-database keyword index used by
# unit tests and offline development. Isolation is enforced the same way in both.
RAG_BACKEND = env("RAG_BACKEND", "ardumaker")
ARDUMAKER_RAG_API_URL = env("ARDUMAKER_RAG_API_URL", "https://api.ardumaker.com")
ARDUMAKER_RAG_API_KEY = env("ARDUMAKER_RAG_API_KEY")
ARDUMAKER_COMPANY_ID = int(env("ARDUMAKER_COMPANY_ID", "778"))

# --- n8n -------------------------------------------------------------------------------------
N8N_WEBHOOK_BASE = env("N8N_WEBHOOK_BASE")
N8N_SHARED_SECRET = env("N8N_SHARED_SECRET")

# --- Public demo -----------------------------------------------------------------------------
# "sessions_per_ip_hour=80,messages_per_session=40,messages_per_ip_day=1200"
DEMO_RATE_LIMIT = env("DEMO_RATE_LIMIT", "sessions_per_ip_hour=80,messages_per_session=40,messages_per_ip_day=1200")
DEMO_RESET_KEY = env("DEMO_RESET_KEY")
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", "https://frank.arducloud.com")

DEMO_ADVISOR_USERNAME = env("DEMO_ADVISOR_USERNAME", "mediador.demo")
EVALS_REPORT_DIR = BASE_DIR / "evals" / "reports"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
}
