import os
from pathlib import Path

from celery.schedules import crontab
from decouple import RepositoryEnv

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env_file = BASE_DIR / ".env"
if env_file.exists():
    for key, val in RepositoryEnv(env_file).data.items():
        os.environ.setdefault(key, val)

# Security
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "insecure-dev-key-change-in-production")
DEBUG = False
ALLOWED_HOSTS: list[str] = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

# Application definition
INSTALLED_APPS = [
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "corsheaders",
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "django_celery_beat",
    "channels",
    # Local apps
    "apps.users",
    "apps.market",
    "apps.securities",
    "apps.prices",
    "apps.indices",
    "apps.sectors",
    "apps.fundamentals",
    "apps.corporate_actions",
    "apps.ipo",
    "apps.news",
    "apps.watchlist",
    "apps.portfolio",
    "apps.paper_trading",
    "apps.alerts",
    "apps.notifications",
    "apps.learning",
    "apps.technical_analysis",
    "apps.brokers",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.http.ConditionalGetMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# CORS Settings
CORS_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
CORS_ALLOW_CREDENTIALS = True

# CSRF Settings
CSRF_TRUSTED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Channel Layers
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [os.environ.get("REDIS_URL", "redis://localhost:6379/0")],
        },
    },
}

# Database
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "nepse_platform"),
        "USER": os.environ.get("POSTGRES_USER", "nepse"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "nepse"),
        "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 600,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {},
    }
}

# Cache
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        "KEY_PREFIX": "nepse",
        "TIMEOUT": 300,
    }
}

# Session
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"
SESSION_CACHE_ALIAS = "default"
SESSION_COOKIE_AGE = 60 * 60 * 24 * 30  # 30 days
SESSION_SAVE_EVERY_REQUEST = False

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kathmandu"
USE_I18N = True
USE_TZ = True

# Static files
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Media files
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Default primary key
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Auth
AUTH_USER_MODEL = "users.User"

# REST Framework
REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "1000/hour",
        "user": "5000/hour",
    },
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.users.authentication.CsrfExemptSessionAuthentication",
        "rest_framework.authentication.BasicAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.AllowAny",
    ],
}

# DRF Spectacular
SPECTACULAR_SETTINGS = {
    "TITLE": "NEPSE Platform API",
    "DESCRIPTION": "Market-data platform for the Nepal Stock Exchange",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": r"/api/v1/",
}

# Celery
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/1")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/2")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "Asia/Kathmandu"
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_SOFT_TIME_LIMIT = 300
CELERY_TASK_TIME_LIMIT = 360
CELERY_RESULT_EXPIRES = 3600
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True

CELERY_BEAT_SCHEDULE = {
    "sync-daily-prices": {
        "task": "prices.sync_daily_prices",
        "schedule": crontab(minute="*/5", hour="11-15", day_of_week="0-4"),
    },
    "sync-intraday-prices": {
        "task": "prices.sync_intraday_prices",
        "schedule": crontab(minute="*/5", hour="11-15", day_of_week="0-4"),
    },
    "sync-market-snapshot": {
        "task": "market.sync_market_snapshot",
        "schedule": crontab(minute="*/5", hour="11-15", day_of_week="0-4"),
    },
    "evaluate-alerts": {
        "task": "apps.notifications.tasks.evaluate_alerts_task",
        "schedule": crontab(minute="*/2", hour="11-15", day_of_week="0-4"),
    },
    "match-paper-limit-orders": {
        "task": "paper_trading.match_limit_orders",
        "schedule": crontab(minute="*/2", hour="11-15", day_of_week="0-4"),
    },
    "sync-daily-index-snapshots": {
        "task": "indices.sync_all_index_snapshots",
        "schedule": crontab(minute="10", hour="15", day_of_week="0-4"),
    },
    "sync-daily-floorsheet": {
        "task": "brokers.sync_daily_floorsheet",
        "schedule": crontab(minute="20", hour="15", day_of_week="0-4"),
    },
    "calculate-daily-technical-analysis": {
        "task": "technical_analysis.calculate_daily",
        "schedule": crontab(minute="30", hour="15", day_of_week="0-4"),
    },
    "send-daily-rebound-digest": {
        "task": "apps.notifications.tasks.send_daily_rebound_digest_task",
        "schedule": crontab(minute="35", hour="15", day_of_week="0-4"),
    },
    "run-ai-fund-daily": {
        "task": "paper_trading.run_ai_fund_daily",
        "schedule": crontab(minute="40", hour="15", day_of_week="0-4"),
    },
}

# NEPSE API
NEPSE_API_BASE_URL = os.environ.get("NEPSE_API_BASE_URL", "https://www.nepalstock.com")
NEPSE_SSL_VERIFY = os.environ.get("NEPSE_SSL_VERIFY", "true").lower() == "true"
NEPSE_TIMEOUT = int(os.environ.get("NEPSE_TIMEOUT", "30"))
NEPSE_MAX_RETRIES = int(os.environ.get("NEPSE_MAX_RETRIES", "3"))
NEPSE_BACKOFF_FACTOR = float(os.environ.get("NEPSE_BACKOFF_FACTOR", "1.0"))

# Web Push (VAPID) — must be provided via environment
VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "")
VAPID_ADMIN_EMAIL = os.environ.get("VAPID_ADMIN_EMAIL", "mailto:admin@nepse.local")

# Telegram Bot — must be provided via environment
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "stock_napal_bot")

# Logging
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "integrations.nepse": {
            "handlers": ["console"],
            "level": "DEBUG",
            "propagate": False,
        },
    },
}

# Google OAuth
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
