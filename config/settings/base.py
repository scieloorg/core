"""
Base settings to build other settings files upon.
"""

from datetime import timedelta
from pathlib import Path

import environ
from django.utils.translation import gettext_lazy as _

ROOT_DIR = Path(__file__).resolve(strict=True).parent.parent.parent
# core/
APPS_DIR = ROOT_DIR / "core"
env = environ.Env()

READ_DOT_ENV_FILE = env.bool("DJANGO_READ_DOT_ENV_FILE", default=False)
if READ_DOT_ENV_FILE:
    # OS environment variables take precedence over variables from .env
    env.read_env(str(ROOT_DIR / ".env"))

# GENERAL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#debug
DEBUG = env.bool("DJANGO_DEBUG", False)
# Local time zone. Choices are
# http://en.wikipedia.org/wiki/List_of_tz_zones_by_name
# though not all of them may be available with every OS.
# In Windows, this must be set to your system time zone.
TIME_ZONE = "UTC"
# https://docs.djangoproject.com/en/dev/ref/settings/#language-code
LANGUAGE_CODE = "pt-br"
# https://docs.djangoproject.com/en/dev/ref/settings/#site-id
SITE_ID = 1
# https://docs.djangoproject.com/en/dev/ref/settings/#use-i18n
USE_I18N = True
# https://docs.djangoproject.com/en/dev/ref/settings/#use-l10n
USE_L10N = True
# https://docs.djangoproject.com/en/dev/ref/settings/#use-tz
USE_TZ = True
# https://docs.djangoproject.com/en/dev/ref/settings/#locale-paths
LOCALE_PATHS = [str(ROOT_DIR / "locale")]

# DATABASES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#databases
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = True
DATABASES["default"]["ENGINE"] = "django_prometheus.db.backends.postgresql"
# https://docs.djangoproject.com/en/stable/ref/settings/#std:setting-DEFAULT_AUTO_FIELD
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# URLS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#root-urlconf
ROOT_URLCONF = "config.urls"
# https://docs.djangoproject.com/en/dev/ref/settings/#wsgi-application
WSGI_APPLICATION = "config.wsgi.application"

# APPS
# ------------------------------------------------------------------------------
# wagtail apps
WAGTAIL = [
    "core.home",
    "core.search_site",
    "wagtail.contrib.forms",
    "wagtail.contrib.redirects",
    "wagtail_modeladmin",
    "wagtail.contrib.simple_translation",
    "wagtail_localize",
    "wagtail_localize.modeladmin",
    "wagtail.embeds",
    "wagtail.sites",
    "core.users.apps.CustomUsersAppConfig",
    # "wagtail.users",
    "wagtail.snippets",
    "wagtail.documents",
    "wagtail.images",
    "wagtail.search",
    "wagtail.admin",
    "wagtail",
    "wagtail.locales",
    "wagtail.api.v2",
    "wagtail.contrib.settings",
    "wagtail.contrib.styleguide",
    "wagtail.contrib.routable_page",
    "wagtail.contrib.search_promotions",
    "modelcluster",
    "taggit",
]

DJANGO_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.sites",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",  # Handy template tags
    "django.contrib.admin",
    "django.forms",
    "django_celery_results",
]

THIRD_PARTY_APPS = [
    "crispy_forms",
    "crispy_bootstrap5",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "django_celery_beat",
    # "captcha",
    "wagtailautocomplete",
    "wagtailcaptcha",
    "rest_framework",
    "haystack",
    "maintenance_mode",
    "django_prometheus",
    "rosetta",
    "wagtail_2fa",
    "django_otp",
    "django_otp.plugins.otp_totp",
]

LOCAL_APPS = [
    "core.users",
    "core_settings",
    # Your stuff: custom apps go here
    "altmetric",
    "article",
    "bigbang",
    "book",
    "collection",
    "core",
    "editorialboard",
    "files_storage",
    "institution",
    "issue",
    "journal",
    "location",
    "pid_provider",
    "doi",
    "doi_manager",
    "researcher",
    "thematic_areas",
    "vocabulary",
    "search",
    "reference",
    "tracker",
    "journalpage",
    "report",
    "xml_validation",
    "organization",
]

# https://docs.djangoproject.com/en/dev/ref/settings/#installed-apps
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS + WAGTAIL

# MIGRATIONS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#migration-modules
MIGRATION_MODULES = {"sites": "core.contrib.sites.migrations"}

# AUTHENTICATION
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#authentication-backends
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
# https://docs.djangoproject.com/en/dev/ref/settings/#auth-user-model
AUTH_USER_MODEL = "users.User"
# https://docs.djangoproject.com/en/dev/ref/settings/#login-redirect-url
LOGIN_REDIRECT_URL = "users:redirect"
# https://docs.djangoproject.com/en/dev/ref/settings/#login-url
LOGIN_URL = "account_login"

# PASSWORDS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#password-hashers
PASSWORD_HASHERS = [
    # https://docs.djangoproject.com/en/dev/topics/auth/passwords/#using-argon2-with-django
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
]
# https://docs.djangoproject.com/en/dev/ref/settings/#auth-password-validators
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# MIDDLEWARE
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#middleware
MIDDLEWARE = [
    "django_prometheus.middleware.PrometheusBeforeMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "wagtail_2fa.middleware.VerifyUserPermissionsMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # "django.middleware.common.BrokenLinkEmailsMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "wagtail.contrib.redirects.middleware.RedirectMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "maintenance_mode.middleware.MaintenanceModeMiddleware",
    "django_prometheus.middleware.PrometheusAfterMiddleware",
    "core.middleware.UserCollectionMiddleware",
    "core.utils.profiling_tools.LightweightProfilingMiddleware",
]

# STATIC
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#static-root
STATIC_ROOT = str(ROOT_DIR / "staticfiles")
# https://docs.djangoproject.com/en/dev/ref/settings/#static-url
STATIC_URL = "/static/"
# https://docs.djangoproject.com/en/dev/ref/contrib/staticfiles/#std:setting-STATICFILES_DIRS
STATICFILES_DIRS = [str(APPS_DIR / "static")]
# https://docs.djangoproject.com/en/dev/ref/contrib/staticfiles/#staticfiles-finders
STATICFILES_FINDERS = [
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
]

# MEDIA
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#media-root
MEDIA_ROOT = str(APPS_DIR / "media")
# https://docs.djangoproject.com/en/dev/ref/settings/#media-url
MEDIA_URL = "/media/"

# TEMPLATES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#templates
TEMPLATES = [
    {
        # https://docs.djangoproject.com/en/dev/ref/settings/#std:setting-TEMPLATES-BACKEND
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # https://docs.djangoproject.com/en/dev/ref/settings/#dirs
        "DIRS": [str(APPS_DIR / "templates")],
        # https://docs.djangoproject.com/en/dev/ref/settings/#app-dirs
        "APP_DIRS": True,
        "OPTIONS": {
            # https://docs.djangoproject.com/en/dev/ref/settings/#template-context-processors
            "context_processors": [
                # "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.template.context_processors.i18n",
                "django.template.context_processors.media",
                "django.template.context_processors.static",
                "django.template.context_processors.tz",
                "django.contrib.messages.context_processors.messages",
                "core.users.context_processors.allauth_settings",
                "wagtail.contrib.settings.context_processors.settings",
                "core.home.context_processors.sponsors",
            ],
        },
    }
]

# https://docs.djangoproject.com/en/dev/ref/settings/#form-renderer
FORM_RENDERER = "django.forms.renderers.TemplatesSetting"

# http://django-crispy-forms.readthedocs.io/en/latest/install.html#template-packs
CRISPY_TEMPLATE_PACK = "bootstrap5"
CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"

# FIXTURES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#fixture-dirs
FIXTURE_DIRS = (str(APPS_DIR / "fixtures"),)

# SECURITY
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#session-cookie-httponly
SESSION_COOKIE_HTTPONLY = True
# https://docs.djangoproject.com/en/dev/ref/settings/#csrf-cookie-httponly
CSRF_COOKIE_HTTPONLY = True
# https://docs.djangoproject.com/en/dev/ref/settings/#secure-browser-xss-filter
SECURE_BROWSER_XSS_FILTER = True
# https://docs.djangoproject.com/en/dev/ref/settings/#x-frame-options
X_FRAME_OPTIONS = "DENY"

# EMAIL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#email-backend
EMAIL_BACKEND = env(
    "DJANGO_EMAIL_BACKEND",
    default="django.core.mail.backends.smtp.EmailBackend",
)
# https://docs.djangoproject.com/en/dev/ref/settings/#email-timeout
EMAIL_TIMEOUT = 5

# ADMIN
# ------------------------------------------------------------------------------
# Django Admin URL.
DJANGO_ADMIN_URL = "django-admin/"
WAGTAIL_ADMIN_URL = "admin/"
# https://docs.djangoproject.com/en/dev/ref/settings/#admins
ADMINS = [("""Jamil Atta Junior""", "atta.jamil@innolabs.com.br")]
# https://docs.djangoproject.com/en/dev/ref/settings/#managers
MANAGERS = ADMINS

# LOGGING
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#logging
# See https://docs.djangoproject.com/en/dev/topics/logging for
# more details on how to customize your logging configuration.
logs_path = ROOT_DIR / "logs"
logs_path.mkdir(parents=True, exist_ok=True)

# OpenSearch logging
# ------------------------------------------------------------------------------
# When ``USE_OPENSEARCH_LOGGING=True`` and at least one host is configured,
# log records are shipped asynchronously to the OpenSearch cluster by
# :class:`config.logging_handlers.OpenSearchLogHandler`. Otherwise the
# application logs only to the console (which is collected by the platform's
# stdout/stderr pipeline). The application never emails errors.
#
# The ``OPENSEARCH_LOGGING_ENVIRONMENT`` setting (e.g. ``"prod"``, ``"hml"``,
# ``"dev"``) is used both to compose the index name (e.g.
# ``core-logs-prod-2026.04.28``) and as a top-level field on every document,
# so logs from different environments are kept in separate indexes *and*
# remain semantically tagged inside the document. ``production.py`` and
# ``local.py`` override this default with the appropriate value for each
# environment.
USE_OPENSEARCH_LOGGING = env.bool("USE_OPENSEARCH_LOGGING", default=False)
OPENSEARCH_LOGGING_HOSTS = env.list("OPENSEARCH_LOGGING_HOSTS", default=[])
OPENSEARCH_LOGGING_ENVIRONMENT = env.str(
    "OPENSEARCH_LOGGING_ENVIRONMENT", default="dev"
)
# Base index name (without environment / date suffixes).
OPENSEARCH_LOGGING_INDEX_BASE = env.str(
    "OPENSEARCH_LOGGING_INDEX_BASE", default="core-logs"
)
# Final index prefix is composed from the base + environment, e.g.
# ``core-logs-prod`` or ``core-logs-dev``. When ``OPENSEARCH_LOGGING_INDEX``
# is set explicitly via env, it overrides the composed value (escape hatch).
OPENSEARCH_LOGGING_INDEX = env.str(
    "OPENSEARCH_LOGGING_INDEX",
    default=f"{OPENSEARCH_LOGGING_INDEX_BASE}-{OPENSEARCH_LOGGING_ENVIRONMENT}",
)
OPENSEARCH_LOGGING_INDEX_DATE_FORMAT = env.str(
    "OPENSEARCH_LOGGING_INDEX_DATE_FORMAT", default="%Y.%m.%d"
)
OPENSEARCH_LOGGING_USER = env.str("OPENSEARCH_LOGGING_USER", default="")
OPENSEARCH_LOGGING_PASSWORD = env.str("OPENSEARCH_LOGGING_PASSWORD", default="")
OPENSEARCH_LOGGING_USE_SSL = env.bool("OPENSEARCH_LOGGING_USE_SSL", default=True)
OPENSEARCH_LOGGING_VERIFY_CERTS = env.bool(
    "OPENSEARCH_LOGGING_VERIFY_CERTS", default=True
)
OPENSEARCH_LOGGING_LEVEL = env.str("OPENSEARCH_LOGGING_LEVEL", default="INFO")

_opensearch_handler_enabled = bool(USE_OPENSEARCH_LOGGING and OPENSEARCH_LOGGING_HOSTS)
_opensearch_http_auth = (
    [OPENSEARCH_LOGGING_USER, OPENSEARCH_LOGGING_PASSWORD]
    if OPENSEARCH_LOGGING_USER
    else None
)
# Default handler list used by the root and "django" loggers. The console
# handler is always present so logs remain available locally; the
# ``opensearch`` handler is appended only when enabled.
_default_log_handlers = ["console"] + (
    ["opensearch"] if _opensearch_handler_enabled else []
)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "%(levelname)s %(asctime)s %(module)s "
            "%(process)d %(thread)d %(message)s"
        },
        "simple": {"format": "%(asctime)s - %(name)s - %(levelname)s - %(message)s"},
    },
    "handlers": {
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
        "profiling_file": {
            "level": "DEBUG",
            "class": "logging.handlers.TimedRotatingFileHandler",
            "filename": ROOT_DIR / "logs" / "profiling.log",
            "when": "H",  # Rotaciona a cada hora
            "interval": 1,  # A cada 1 hora
            "backupCount": 168,  # Mantém 168 horas (7 dias)
            "formatter": "simple",
            "encoding": "utf-8",
        },
        # Override Django's default AdminEmailHandler (registered in
        # django.utils.log.DEFAULT_LOGGING) so that ERROR-level log records
        # from the "django" logger (e.g. django.request 500s) are not emailed
        # to ADMINS. The application should not report errors via email.
        "mail_admins": {
            "level": "ERROR",
            "class": "logging.NullHandler",
        },
        # OpenSearch handler. When ``USE_OPENSEARCH_LOGGING`` is False or no
        # hosts are configured the handler is initialised with an empty host
        # list and becomes a no-op (and is not attached to any logger).
        "opensearch": {
            "level": OPENSEARCH_LOGGING_LEVEL,
            "class": "config.logging_handlers.OpenSearchLogHandler",
            "hosts": OPENSEARCH_LOGGING_HOSTS if _opensearch_handler_enabled else [],
            "index": OPENSEARCH_LOGGING_INDEX,
            "index_date_format": OPENSEARCH_LOGGING_INDEX_DATE_FORMAT,
            "http_auth": _opensearch_http_auth,
            "use_ssl": OPENSEARCH_LOGGING_USE_SSL,
            "verify_certs": OPENSEARCH_LOGGING_VERIFY_CERTS,
            # Global fields merged into every document. Per-call fields can
            # be added from application code via ``logger.info(msg,
            # extra={"user_id": ..., "request_id": ...})`` — they are
            # promoted to top-level fields on the OpenSearch document by
            # :class:`config.logging_handlers.OpenSearchLogHandler`.
            "extra_fields": {
                "service": "scielo-core",
                "environment": OPENSEARCH_LOGGING_ENVIRONMENT,
            },
        },
    },
    "loggers": {
        "profiling": {  # <-- Logger usado pelo decorador
            "handlers": ["console"],
            "level": "DEBUG",
            "propagate": False,
        },
        # Keep 500s in container logs without emailing ADMINS via mail_admins.
        "django.request": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },
        # Celery runtime/task lifecycle logs. ``celery.app.trace`` is where
        # task execution failures are reported (e.g. "Task ... raised ...").
        "celery": {
            "handlers": _default_log_handlers,
            "level": "INFO",
            "propagate": False,
        },
        "celery.app.trace": {
            "handlers": _default_log_handlers,
            "level": "ERROR",
            "propagate": False,
        },
        "celery.worker": {
            "handlers": _default_log_handlers,
            "level": "INFO",
            "propagate": False,
        },
        # Override Django's default "django" logger (defined in
        # django.utils.log.DEFAULT_LOGGING) so that the AdminEmailHandler
        # attached to it is removed. Without this explicit override the
        # handler is preserved (disable_existing_loggers=False) and any
        # ERROR logged by django.request would be emailed to ADMINS.
        "django": {
            "handlers": _default_log_handlers,
            "level": "INFO",
            "propagate": False,
        },
        "opensearch": {
            "handlers": ["console"],  # ou [] se preferir silêncio total
            "level": "INFO",
            "propagate": False,
        },
        "opensearchpy": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
    "root": {"level": "INFO", "handlers": _default_log_handlers},
}
PROMETHEUS_LATENCY_BUCKETS = (
    0.1,
    0.2,
    0.5,
    0.6,
    0.8,
    1.0,
    2.0,
    3.0,
    4.0,
    5.0,
    6.0,
    7.5,
    9.0,
    12.0,
    15.0,
    20.0,
    30.0,
    float("inf"),
)
PROMETHEUS_EXPORT_MIGRATIONS = env.bool("PROMETHEUS_EXPORT_MIGRATIONS", True)
# Celery
# ------------------------------------------------------------------------------
if USE_TZ:
    # http://docs.celeryproject.org/en/latest/userguide/configuration.html#std:setting-timezone
    CELERY_TIMEZONE = TIME_ZONE
# http://docs.celeryproject.org/en/latest/userguide/configuration.html#std:setting-broker_url
CELERY_BROKER_URL = env("CELERY_BROKER_URL")
# http://docs.celeryproject.org/en/latest/userguide/configuration.html#std:setting-result_backend
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
# Os resultados não são guardados no Redis, para poupar memória e gravações: o
# acompanhamento das tasks fica no Postgres (TaskTracker e UnexpectedEvent). A
# task cujo resultado é lido declara ignore_result=False
# (ex.: task_provide_pid_for_xml_zip).
CELERY_TASK_IGNORE_RESULT = True
# Tempo (segundos) que os poucos resultados guardados ficam no Redis
CELERY_RESULT_EXPIRES = env.int("CELERY_RESULT_EXPIRES", default=3600)
# Redis broker/backend connection pools are per process. Keep them bounded so
# web, worker, beat and monitoring replicas cannot accumulate thousands of idle
# sockets after traffic or pod churn.
CELERY_BROKER_POOL_LIMIT = env.int("CELERY_BROKER_POOL_LIMIT", default=5)
CELERY_REDIS_MAX_CONNECTIONS = env.int("CELERY_REDIS_MAX_CONNECTIONS", default=20)
# http://docs.celeryproject.org/en/latest/userguide/configuration.html#std:setting-accept_content
CELERY_ACCEPT_CONTENT = ["json"]
# http://docs.celeryproject.org/en/latest/userguide/configuration.html#std:setting-task_serializer
CELERY_TASK_SERIALIZER = "json"
# http://docs.celeryproject.org/en/latest/userguide/configuration.html#std:setting-result_serializer
CELERY_RESULT_SERIALIZER = "json"
# http://docs.celeryproject.org/en/latest/userguide/configuration.html#task-time-limit
# Hard time limit: o worker é terminado (SIGKILL) após este tempo.
# Deve ser MAIOR que o soft time limit.
CELERY_TASK_TIME_LIMIT = env.int("CELERY_TASK_TIME_LIMIT", default=36000)
# http://docs.celeryproject.org/en/latest/userguide/configuration.html#task-soft-time-limit
# Soft time limit: levanta SoftTimeLimitExceeded, permitindo cleanup.
# Deve ser MENOR que o hard time limit.
CELERY_TASK_SOFT_TIME_LIMIT = env.int("CELERY_TASK_SOFT_TIME_LIMIT", default=3600)

# Retomada das tasks longas (tracker.execution.resumable)
# Tasks longas, como a coleta de artigos (article.tasks.task_harvest_articles),
# trabalham com um orçamento de tempo: ao passar dele, param entre dois passos
# (ex.: duas páginas da fonte), gravam o ponto de parada (checkpoint) e
# agendam a continuação em outra execução, ligada a esta.
# - RESUMABLE_TASK_TIME_BUDGET: orçamento de cada execução (segundos); deve
#   ser menor que o soft time limit, com folga para o passo em curso
# - RESUMABLE_TASK_SOFT_TIME_LIMIT / RESUMABLE_TASK_TIME_LIMIT: limites
#   próprios dessas tasks (soft < hard), no lugar dos globais acima; o
#   SoftTimeLimitExceeded também gera continuação
# - RESUMABLE_TASK_MAX_CONTINUATIONS: máximo de continuações encadeadas (uma
#   coleta completa tem centenas, por causa de MAX_QUEUE_LENGTH)
# - RESUMABLE_TASK_PROGRESS_INTERVAL: a cada quantos passos o checkpoint é
#   gravado (também a cada 60 s), para não perder o progresso se o worker
#   morrer
RESUMABLE_TASK_TIME_BUDGET = env.int("RESUMABLE_TASK_TIME_BUDGET", default=3000)
RESUMABLE_TASK_SOFT_TIME_LIMIT = env.int("RESUMABLE_TASK_SOFT_TIME_LIMIT", default=3600)
RESUMABLE_TASK_TIME_LIMIT = env.int("RESUMABLE_TASK_TIME_LIMIT", default=4200)
RESUMABLE_TASK_MAX_CONTINUATIONS = env.int(
    "RESUMABLE_TASK_MAX_CONTINUATIONS", default=1000
)
RESUMABLE_TASK_PROGRESS_INTERVAL = env.int(
    "RESUMABLE_TASK_PROGRESS_INTERVAL", default=100
)
# Retomada automática (tracker.tasks.task_resume_executions)
# - RESUMABLE_TASK_LOST_AFTER: tempo (segundos) sem que a continuação agendada
#   comece para considerá-la perdida (ex.: o Redis perdeu a fila)
# - RESUMABLE_TASK_AUTO_RESUME_DAYS: execuções paradas há mais dias que isso só
#   são retomadas manualmente
RESUMABLE_TASK_LOST_AFTER = env.int("RESUMABLE_TASK_LOST_AFTER", default=21600)
RESUMABLE_TASK_AUTO_RESUME_DAYS = env.int("RESUMABLE_TASK_AUTO_RESUME_DAYS", default=2)

# Envio de tasks em lote (tracker.execution.dispatch)
# - BROKER_MAX_WAIT: tempo máximo (segundos) à espera do broker (Redis) voltar,
#   em cada envio; deve caber entre o soft e o hard time limit das tasks
#   retomáveis, porque a continuação também espera
# - BROKER_RETRY_INTERVAL: intervalo (segundos) entre as tentativas
# - MAX_QUEUE_LENGTH: com esse número de mensagens na fila, a coleta para e
#   agenda a continuação, para não esgotar a memória do broker (cada artigo
#   ocupa cerca de 1,5 KB); 0 desliga o limite
BROKER_MAX_WAIT = env.int("BROKER_MAX_WAIT", default=300)
BROKER_RETRY_INTERVAL = env.int("BROKER_RETRY_INTERVAL", default=5)
MAX_QUEUE_LENGTH = env.int("MAX_QUEUE_LENGTH", default=2000)

# Recicla worker após N tarefas para liberar memória e conexões de banco de dados.
# Cada worker filho é substituído após processar este número de tarefas.
CELERY_WORKER_MAX_TASKS_PER_CHILD = env.int(
    "CELERY_WORKER_MAX_TASKS_PER_CHILD", default=100
)

# Limita a concorrência do Celery worker.
# Controla quantas tarefas cada worker processa simultaneamente.
CELERY_WORKER_CONCURRENCY = env.int("CELERY_WORKER_CONCURRENCY", default=4)
# http://docs.celeryproject.org/en/latest/userguide/configuration.html#beat-scheduler
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
# http://docs.celeryproject.org/en/latest/userguide/configuration.html
DJANGO_CELERY_BEAT_TZ_AWARE = False
# CELERY PROMETHEUS DASHBOARD
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#worker-send-task-events
CELERY_WORKER_SEND_TASK_EVENTS = True
# https://docs.celeryq.dev/en/stable/userguide/configuration.html#std-setting-task_send_sent_event
CELERY_SEND_TASK_SENT_EVENT = True
CELERYD_SEND_EVENTS = True
# Keep Django logging handlers (console/opensearch) intact in Celery workers.
# Celery's default is to hijack the root logger, which can drop custom handlers.
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CE_BUCKETS = 1, 2.5, 5, 10, 30, 60, 300, 600, 900, 1800

# Tempo em segundos para cancelar uma tarefa se ela não começar.
# `env.int()` garante que o valor lido seja um inteiro.
TASK_EXPIRES = env.int("TASK_EXPIRES", default=5 * 60)

# Nome da fila padrão para as tarefas.
TASK_QUEUE = env("TASK_QUEUE", default="high")

# Tempo máximo em segundos que uma tarefa pode levar para ser concluída (timeout "suave").
# `env.int()` garante que o valor lido seja um inteiro.
TASK_TIMEOUT = env.int("TASK_TIMEOUT", default=5 * 60)
RUN_ASYNC = env.bool("RUN_ASYNC", default=1)
# Celery Results
# ------------------------------------------------------------------------------
# https://django-celery-results.readthedocs.io/en/latest/getting_started.html
# NOTA: Não usar "django-db" como result backend em produção.
# O result backend já está configurado como Redis (CELERY_BROKER_URL) acima.
# Manter "django-db" aqui causaria escritas extras no PostgreSQL a cada tarefa concluída.
# CELERY_RESULT_BACKEND = "django-db"  # REMOVIDO: já usa Redis acima
CELERY_CACHE_BACKEND = "django-cache"
CELERY_RESULT_EXTENDED = True

# django-allauth
# ------------------------------------------------------------------------------
ACCOUNT_ALLOW_REGISTRATION = env.bool("DJANGO_ACCOUNT_ALLOW_REGISTRATION", True)
# https://django-allauth.readthedocs.io/en/latest/configuration.html
ACCOUNT_AUTHENTICATION_METHOD = "username"
# https://django-allauth.readthedocs.io/en/latest/configuration.html
ACCOUNT_EMAIL_REQUIRED = True
# https://django-allauth.readthedocs.io/en/latest/configuration.html
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
# https://django-allauth.readthedocs.io/en/latest/configuration.html
ACCOUNT_ADAPTER = "core.users.adapters.AccountAdapter"
# https://django-allauth.readthedocs.io/en/latest/forms.html
ACCOUNT_FORMS = {"signup": "core.users.forms.UserSignupForm"}
# https://django-allauth.readthedocs.io/en/latest/configuration.html
SOCIALACCOUNT_ADAPTER = "core.users.adapters.SocialAccountAdapter"
# https://django-allauth.readthedocs.io/en/latest/forms.html
SOCIALACCOUNT_FORMS = {"signup": "core.users.forms.UserSocialSignupForm"}
# django-compressor
# ------------------------------------------------------------------------------
# https://django-compressor.readthedocs.io/en/latest/quickstart/#installation
INSTALLED_APPS += ["compressor"]
STATICFILES_FINDERS += ["compressor.finders.CompressorFinder"]

# Your stuff...
WAGTAIL_SITE_NAME = "core"
BASE_URL = "https://core"

LANGUAGES = [
    ("pt-br", _("Português (Brasil)")),
    ("es", _("Español")),
    ("en", _("English")),
]

WAGTAIL_I18N_ENABLED = True

WAGTAIL_CONTENT_LANGUAGES = LANGUAGES

WAGTAILIMAGES_EXTENSIONS = ["gif", "jpg", "jpeg", "png", "webp", "svg", "ico"]

NOCAPTCHA = True

RECAPTCHA_PUBLIC_KEY = env.str("RECAPTCHA_PUBLIC_KEY", default="")
RECAPTCHA_PRIVATE_KEY = env.str("RECAPTCHA_PRIVATE_KEY", default="")

# django rest-framework
# ------------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": env.int("DRF_PAGE_SIZE", default=10),
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
}
# JWT
SIMPLE_JWT = {
    "AUTH_HEADER_TYPES": ("Bearer",),  # na doc está JWT mas pode mudar pra Bearer.
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=60),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
    # "AUTH_TOKEN_CLASSES": ("rest_framework_simplejwt.tokens.AccessToken",),
}

# django haystack
# ------------------------------------------------------------------------------
HAYSTACK_CONNECTIONS = {
    "default": {
        "ENGINE": "haystack.backends.solr_backend.SolrEngine",
        "URL": "%s%s" % (env("SOLR_URL", default="http://solr:8983/solr/"), "core"),
        "ADMIN_URL": "http://solr:8983/solr/admin/cores",
        "INCLUDE_SPELLING": True,
        "SILENTLY_FAIL": False,
        "SOLR_TIMEOUT": 10,
        "EXCLUDED_INDEXES": ["article.search_indexes.ArticleOAIIndex"],
    },
    "oai": {
        "ENGINE": "haystack.backends.solr_backend.SolrEngine",
        "URL": "%s%s" % (env("SOLR_URL", default="http://solr:8983/solr/"), "oai"),
        "ADMIN_URL": "http://solr:8983/solr/admin/cores",
        "INCLUDE_SPELLING": True,
        "SILENTLY_FAIL": False,
        "SOLR_TIMEOUT": 10,
        "EXCLUDED_INDEXES": ["article.search_indexes.ArticleIndex"],
    },
}

HAYSTACK_ROUTERS = [
    "core.routers.UpdateEverythingRouter",
]

USE_SOLR = env.bool("USE_SOLR", default=False)

if USE_SOLR:
    HAYSTACK_SIGNAL_PROCESSOR = "haystack.signals.RealtimeSignalProcessor"

SEARCH_PAGINATION_ITEMS_PER_PAGE = 10

SEARCH_FACET_ITEMS_PER_MORE = 5

SEARCH_FACET_LIST = [
    "in",
    "journal_title",
    "la",
    "year_cluster",
    "subject_areas",
    "wok_subject_categories",
    "wok_citation_index",
    "type",
]


# django maintenance mode
# ------------------------------------------------------------------------------

MAINTENANCE_MODE = env.bool("MAINTENANCE_MODE", default=False)
# if True the superuser will not see the maintenance-mode page
MAINTENANCE_MODE_IGNORE_SUPERUSER = env.bool(
    "MAINTENANCE_MODE_IGNORE_SUPERUSER", default=True
)

# if True admin site will not be affected by the maintenance-mode page
MAINTENANCE_MODE_IGNORE_ADMIN_SITE = env.bool(
    "MAINTENANCE_MODE_IGNORE_ADMIN_SITE", default=False
)

# the template that will be shown by the maintenance-mode page
MAINTENANCE_MODE_TEMPLATE = "503.html"

# by default, a file named "maintenance_mode_state.txt" will be created in the settings.py directory
# you can customize the state file path in case the default one is not writable
MAINTENANCE_MODE_STATE_FILE_PATH = "maintenance_mode_state.txt"


# Timeout function fetch_data
FETCH_DATA_TIMEOUT = env.int("FETCH_DATA_TIMEOUT", default=10)

# Disponibilidade de artigos (ArticleAvailability)
# Tentativas por URL ao verificar disponibilidade (timeout / HTTP 5xx)
ARTICLE_AVAILABILITY_CHECK_ATTEMPTS = env.int(
    "ARTICLE_AVAILABILITY_CHECK_ATTEMPTS", default=2
)

ROSETTA_AUTO_COMPILE = True

MODEL_TO_IMPORT_CSV = {
    "organization": {"organization_name", "country_code", "city_name", "state_name"},
    "researcherorcid": {
        "orcid",
        "given_names",
        "last_name",
        "suffix",
        "organization_name",
        "country_code",
        "city_name",
        "state_name",
    },
    "editorialboardmember": {
        "title_journal",
        "organization_name",
        "country_code",
        "city_name",
        "state_name",
        "given_names",
        "last_name",
    },
}


# COLLECTION TEAM AND JOURNAL TEAM
COLLECTION_TEAM = "Collection Team"
JOURNAL_TEAM = "Journal Team"
FREE_PAGE_TEAM = "FreePage"

MONGODB_URI = env.str("MONGODB_URI", default="mongodb://localhost:27017")
MONGODB_DATABASE = env.str("MONGODB_DATABASE", default="articlemeta")

WAGTAIL_2FA_REQUIRED = env.bool("WAGTAIL_2FA_REQUIRED", default=False)
WAGTAIL_2FA_OTP_TOTP_NAME = env.str("WAGTAIL_2FA_OTP_TOTP_NAME", default="SciELO Core")

PROFILING_ENABLED = env.bool("DJANGO_PROFILING_ENABLED", default=False)
PROFILING_LOG_SLOW_REQUESTS = env.float(
    "DJANGO_PROFILING_LOG_SLOW_REQUESTS", default=0.2
)
PROFILING_LOG_HIGH_MEMORY = env.int("DJANGO_PROFILING_LOG_HIGH_MEMORY", default=20)
PROFILING_LOG_ALL = env.bool("DJANGO_PROFILING_LOG_ALL", default=True)


# LINK TO OLD SCIELO
# Habilita/desabilita a exibição do link para o site antigo no cabeçalho
SCIELO_OLD_URL_ENABLED = env.bool("SCIELO_OLD_URL_ENABLED", default=False)
# Deve começar com http:// ou https://; o texto do link é a URL sem o protocolo
SCIELO_OLD_URL = env.str("SCIELO_OLD_URL", default="http://old.scielo.org/")

# Score mínimo (percentual_score) para considerar um candidato de PidProviderXML como aprovado
PID_PROVIDER_MIN_RATE = env.float("PID_PROVIDER_MIN_RATE", default=0.65)

# Completa automaticamente (articlemeta) network_classification das coleções
# (ver Collection.ensure_network_classification)
COLLECTION_ENSURE_NETWORK_CLASSIFICATION = env.bool(
    "COLLECTION_ENSURE_NETWORK_CLASSIFICATION", default=True
)
