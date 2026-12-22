"""
Django settings for poradnia project.

For more information on this file, see
https://docs.djangoproject.com/en/dev/topics/settings/

For the full list of settings and their values, see
https://docs.djangoproject.com/en/dev/ref/settings/
"""

import os
import re
import sys
from urllib.parse import unquote, urlparse

import environ
from django.utils.translation import gettext_lazy as _

from poradnia.mcp.scopes import SCOPE_CHOICES as MCP_SCOPE_CHOICES

ROOT_DIR = environ.Path(__file__) - 3

APPS_DIR = ROOT_DIR.path("poradnia")
env = environ.Env()
env.read_env(str(ROOT_DIR(".env")))
APP_MODE = env.str("APP_MODE", "DEMO")

# APP CONFIGURATION
DJANGO_APPS = (
    # Default Django apps:
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.sites",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Useful template tags:
    "django.contrib.humanize",
    # Admin
    "django.contrib.admin",
)
THIRD_PARTY_APPS = (
    "crispy_forms",  # Form layouts
    "crispy_bootstrap5",  # Bootstrap 5 theme for crispy forms
    "allauth",  # registration
    "allauth.account",  # registration
    "allauth.socialaccount",  # registration
    "allauth.socialaccount.providers.google",
    "allauth.mfa",
    "allauth.idp.oidc",
    "guardian",
    "dal",
    "dal_alight",
    "tinycontent",
    "sorl.thumbnail",
    "django_filters",
    "github_revision",
    "mptt",
    "teryt_tree",
    "tinymce",
    "ajax_datatable",
    "turnstile",
    "rosetta",
    # Celery integration
    "django_celery_beat",
    "django_celery_results",
)

# Apps specific for this project go here.
LOCAL_APPS = (
    "poradnia.users",  # custom users app
    "poradnia.keys",
    "poradnia.cases",
    "poradnia.letters",
    "poradnia.records",
    "poradnia.events",
    "poradnia.advicer",
    "poradnia.feedback_custom",
    "poradnia.tasty_feedback",
    "poradnia.navsearch",
    "poradnia.judgements",
    "poradnia.dashboard",
    "poradnia.teryt",
    "poradnia.utils",
    "poradnia.celery_monitor",
    "poradnia.ai_assistant",
    "poradnia.mcp",
)

# See: https://docs.djangoproject.com/en/dev/ref/settings/#installed-apps
# END APP CONFIGURATION
INSTALLED_APPS = (
    THIRD_PARTY_APPS
    + LOCAL_APPS
    + DJANGO_APPS
    + ("django_cleanup.apps.CleanupConfig",)  # should be placed after all other apps
)

# MIDDLEWARE CONFIGURATION
MIDDLEWARE = (
    # 'django.middleware.locale.LocaleMiddleware',
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "poradnia.utils.middleware.UiModeMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Add the account middleware:
    "allauth.account.middleware.AccountMiddleware",
    "poradnia.users.middleware.EnforceStaffMfaOnPasswordLoginMiddleware",
    "poradnia.users.middleware.ForcePasswordChangeMiddleware",
)
# END MIDDLEWARE CONFIGURATION

# SOCIALACCOUNT PROVIDER SPECIFIC SETTINGS
SOCIALACCOUNT_PROVIDERS = {
    "google": {
        "APP": {
            "client_id": env("GOOGLE_CLIENT_ID", default=""),
            "secret": env("GOOGLE_CLIENT_SECRET", default=""),
            "key": "",
        },
        "SCOPE": ["profile", "email"],
    }
}
SOCIALACCOUNT_ADAPTER = "poradnia.users.adapters.SocialAccountAdapter"
SOCIALACCOUNT_LOGIN_ON_GET = True
# we rely on email verification of the provider, e.g. Google,
# so we don't want allauth to require it again
# change to "mandatory" if you want to require email verification
# for social accounts that do not provide verified email (e.g. Facebook)
SOCIALACCOUNT_EMAIL_VERIFICATION = "none"
SOCIALACCOUNT_EMAIL_AUTHENTICATION = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = True
# END SOCIALACCOUNT PROVIDER SPECIFIC SETTINGS

# AUTHENTICATION CONFIGURATION
AUTHENTICATION_BACKENDS = (
    "django.contrib.auth.backends.ModelBackend",
    "guardian.backends.ObjectPermissionBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
)
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            + "UserAttributeSimilarityValidator"
        ),
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {
            "min_length": 8,
        },
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]
ACCOUNT_DEFAULT_HTTP_PROTOCOL = "https"
ACCOUNT_SIGNUP_FIELDS = ["email*", "username*", "password1*", "password2*"]
ACCOUNT_LOGIN_METHODS = {"username", "email"}
ACCOUNT_UNIQUE_EMAIL = True
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_EMAIL_NOTIFICATIONS = True  # alert users on password/email/MFA changes
ACCOUNT_SESSION_REMEMBER = None
# poradnia.users.views.AccountActivationView is a hand-rolled equivalent of
# allauth's own token-in-URL password views, so it needs its own entry here
# to get the same brute-force throttling those get automatically; matches
# allauth's default "reset_password_from_key" rate (same risk shape).
ACCOUNT_RATE_LIMITS = {
    "account_activation": "20/m/ip",
    # AccountActivationResendView: per-IP limit on hitting the endpoint at
    # all (checked in dispatch(), can 429 - safe to expose since it doesn't
    # depend on whether the uid in the URL is real).
    "account_activation_resend": "20/m/ip",
    # Separate action so this per-account cap (checked in form_valid(),
    # keyed by the target user's pk, never surfaced as a 429) can't be
    # combined with the ip-scoped rate above - allauth requires a `key` for
    # any "/key" rate, which the ip-only check never has.
    "account_activation_resend_target": "5/h/key",
    # poradnia.mcp.views.EndpointView, both per user. The second one counts only
    # the tools that send something to the team.
    "mcp_request": "120/m/key",
    "mcp_write": "20/h/key",
    "mcp_upload": "60/h/key",
}
MFA_ADAPTER = "poradnia.users.adapters.MFAAdapter"
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]
MFA_TOTP_ISSUER = f"Poradnia {APP_MODE} SO MFA"  # shown in authenticator app
MFA_TOTP_DIGITS = 6
MFA_TOTP_PERIOD = 30
MFA_TOTP_TOLERANCE = 0
# END AUTHENTICATION CONFIGURATION

# MCP SERVER CONFIGURATION
# Lets clients connect an assistant such as Claude to their own cases, see
# docs/modules/mcp.rst. Without MCP_ENABLED none of its URLs exist.
MCP_ENABLED = env.bool("MCP_ENABLED", default=False)
# Hosts whose applications may ask for access. An application is identified by
# the URL of its Client ID Metadata Document, so this is an allow list of
# publishers.
MCP_CLIENT_HOSTS = env.list("MCP_CLIENT_HOSTS", default=["claude.ai"])
IDP_OIDC_ADAPTER = "poradnia.mcp.adapter.OIDCAdapter"
IDP_OIDC_CIMD_ENABLED = True
IDP_OIDC_CIMD_ALLOWED_HOSTS = MCP_CLIENT_HOSTS
IDP_OIDC_SCOPE_CHOICES = MCP_SCOPE_CHOICES
IDP_OIDC_DEFAULT_SCOPES = ["cases:read"]
IDP_OIDC_ACCESS_TOKEN_EXPIRES_IN = 60 * 60
# Counted from the last use, because every refresh issues a new token.
IDP_OIDC_REFRESH_TOKEN_EXPIRES_IN = 30 * 24 * 60 * 60
# END MCP SERVER CONFIGURATION

# Custom user app defaults
# Select the correct user model
AUTH_USER_MODEL = "users.User"
ACCOUNT_SIGNUP_FORM_CLASS = "poradnia.users.forms.SignupForm"
# allauth shows the username by default, e.g. "signed in as jan123".
ACCOUNT_USER_DISPLAY = "poradnia.users.utils.user_display"
ACCOUNT_FORMS = {"login": "poradnia.users.login_form.CustomLoginForm"}
LOGIN_REDIRECT_URL = "home"
LOGIN_URL = "account_login"
# END Custom user app defaults

# SITE CONFIGURATION
# Hosts/domain names that are valid for this site
# See https://docs.djangoproject.com/en/1.6/ref/settings/#allowed-hosts
ALLOWED_HOSTS = ["*"]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
# END SITE CONFIGURATION

# MIGRATIONS CONFIGURATION
MIGRATION_MODULES = {"sites": "poradnia.contrib.sites.migrations"}
# END MIGRATIONS CONFIGURATION

# DEBUG
# See: https://docs.djangoproject.com/en/dev/ref/settings/#debug
DEBUG = env.bool("DJANGO_DEBUG", default=False)

# SECRET CONFIGURATION
# See: https://docs.djangoproject.com/en/dev/ref/settings/#secret-key
# Note: This key only used for development and testing.
#       In production, this is changed to a values.SecretValue() setting
SECRET_KEY = env.str("SECRET_KEY", default="CHANGEME!!!")
# END SECRET CONFIGURATION

# FIXTURE CONFIGURATION
# See: https://docs.djangoproject.com/en/dev/ref/settings/#std:setting-FIXTURE_DIRS
FIXTURE_DIRS = (str(APPS_DIR.path("fixtures")),)
# END FIXTURE CONFIGURATION

# EMAIL
EMAIL_BACKEND = env.str(
    "DJANGO_EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = env.str("DJANGO_EMAIL_HOST", "")
EMAIL_HOST_PASSWORD = env.str("DJANGO_EMAIL_HOST_PASSWORD", "")
EMAIL_HOST_USER = env.str("DJANGO_EMAIL_HOST_USER", "")
EMAIL_PORT = env.str("DJANGO_EMAIL_PORT", "")

DEFAULT_FROM_EMAIL = env.str(
    "DJANGO_DEFAULT_FROM_EMAIL", "poradnia <noreply@porady.siecobywatelska.pl>"
)
EMAIL_SUBJECT_PREFIX = env.str("DJANGO_EMAIL_SUBJECT_PREFIX", "[poradnia] ")
EMAIL_USE_TLS = env.bool("DJANGO_EMAIL_USE_TLS", True)
SERVER_EMAIL = env.str("DJANGO_SERVER_EMAIL", "")
# END EMAIL

# MANAGER CONFIGURATION
# See: https://docs.djangoproject.com/en/dev/ref/settings/#admins
ADMINS = [
    ("Admninistratorzy", "admins@siecobywatelska.pl"),
]

# See: https://docs.djangoproject.com/en/dev/ref/settings/#managers
MANAGERS = ADMINS
# END MANAGER CONFIGURATION

# DATABASE CONFIGURATION
# See: https://docs.djangoproject.com/en/dev/ref/settings/#databases
DATABASES = {"default": env.db(default="mysql:///porady")}

DATABASES["default"]["TEST"] = {
    "NAME": "test_poradnia",
    "OPTIONS": {
        "charset": "utf8mb4",
        "init_command": "SET NAMES 'utf8mb4' COLLATE 'utf8mb4_polish_ci'",
    },
}

DATABASES["default"]["OPTIONS"] = {
    "charset": "utf8mb4",
    "init_command": "SET NAMES 'utf8mb4' COLLATE 'utf8mb4_polish_ci'",
    "connect_timeout": 5,
    # Long-running DDL (e.g. dropping an FK/indexed column on a large table
    # during a migration) can legitimately take well past the 20s default
    # that's appropriate for normal request-response queries. Override via
    # DB_READ_TIMEOUT/DB_WRITE_TIMEOUT for one-off long migrations instead
    # of raising the default for all app traffic.
    "read_timeout": env.int("DB_READ_TIMEOUT", 20),
    "write_timeout": env.int("DB_WRITE_TIMEOUT", 20),
}

DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", 60)
# END DATABASE CONFIGURATION

# CACHING
# Do this here because thanks to django-pylibmc-sasl and pylibmc
# memcacheify (used on heroku) is painful to install on windows.
CACHES = {"default": env.cache_url(default="locmemcache://")}
# END CACHING

# GENERAL CONFIGURATION
# See: https://docs.djangoproject.com/en/dev/ref/settings/#time-zone
TIME_ZONE = "Europe/Warsaw"

# See: https://docs.djangoproject.com/en/dev/ref/settings/#language-code
LANGUAGE_CODE = "pl"

# See: https://docs.djangoproject.com/en/dev/ref/settings/#site-id
SITE_ID = 1

# See: https://docs.djangoproject.com/en/dev/ref/settings/#use-i18n
USE_I18N = True

# See: https://docs.djangoproject.com/en/dev/ref/settings/#use-tz
USE_TZ = True
# END GENERAL CONFIGURATION


# See: http://django-crispy-forms.readthedocs.org/en/latest/install.html#template-packs
CRISPY_ALLOWED_TEMPLATE_PACKS = [
    "bootstrap5",
]
CRISPY_TEMPLATE_PACK = "bootstrap5"
CRISPY_FAIL_SILENTLY = False

# END TEMPLATE CONFIGURATION

# STATIC FILE CONFIGURATION
# See: https://docs.djangoproject.com/en/dev/ref/settings/#static-ROOT_DIR
STATIC_ROOT = str(ROOT_DIR.path("staticfiles"))

# See: https://docs.djangoproject.com/en/dev/ref/settings/#static-url
STATIC_URL = "/static/"

# See: https://docs.djangoproject.com/en/dev/ref/
#      contrib/staticfiles/#std:setting-STATICFILES_DIRS
STATICFILES_DIRS = (str(APPS_DIR.path("static")),)

# See: https://docs.djangoproject.com/en/dev/ref/
#      contrib/staticfiles/#staticfiles-finders
STATICFILES_FINDERS = (
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
)
# END STATIC FILE CONFIGURATION

# MEDIA CONFIGURATION
# See: https://docs.djangoproject.com/en/dev/ref/settings/#media-ROOT_DIR
MEDIA_ROOT = str(APPS_DIR.path("media"))

# See: https://docs.djangoproject.com/en/dev/ref/settings/#media-url
MEDIA_URL = "/media/"
# END MEDIA CONFIGURATION

# URL Configuration
ROOT_URLCONF = "config.urls"

# See: https://docs.djangoproject.com/en/dev/ref/settings/#wsgi-application
WSGI_APPLICATION = "config.wsgi.application"
# End URL Configuration

# SLUGLIFIER
AUTOSLUG_SLUGIFY_FUNCTION = "poradnia.utils.utils.slugify_unicode"
# END SLUGLIFIER

# LOGGING CONFIGURATION
# See: https://docs.djangoproject.com/en/dev/ref/settings/#logging
# A sample logging configuration. The only tangible logging
# performed by this configuration is to send an email to
# the site admins on every HTTP 500 error when DEBUG=False.
# See http://docs.djangoproject.com/en/dev/topics/logging for
# more details on how to customize your logging configuration.
#
# TODO add proper file logging configuration when loggers added to code
#   as for now all stdout and stderr captured by gunicorn logs
LOG_FILE_ENV = env("LOG_FILE_ENV", default="logs/poradnia.log")
LOG_FILE = str(ROOT_DIR(LOG_FILE_ENV))

# Auto-create the log directory (e.g. a fresh checkout) and fall back to
# console-only logging if it isn't writable, instead of crashing on startup.
LOG_DIR = os.path.dirname(LOG_FILE)
try:
    os.makedirs(LOG_DIR, exist_ok=True)
except OSError:
    pass
FILE_LOGGING_ENABLED = os.access(LOG_DIR, os.W_OK)
if not FILE_LOGGING_ENABLED:
    sys.stderr.write(
        f"WARNING: log directory {LOG_DIR} is not writable; "
        "file logging disabled, using console only.\n"
    )

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    # "filters": {"require_debug_false": {"()": "django.utils.log.RequireDebugFalse"}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "app",
        },
        **(
            {
                "file": {
                    # "level": "INFO",
                    "class": "logging.FileHandler",
                    "filename": LOG_FILE,
                    "formatter": "app",
                },
            }
            if FILE_LOGGING_ENABLED
            else {}
        ),
    },
    "loggers": {
        # "django.request": {"handlers": [], "level": "ERROR", "propagate": True},
        "": {
            "handlers": (["file", "console"] if FILE_LOGGING_ENABLED else ["console"]),
            "level": "INFO",
            "propagate": True,
        },
        "feder.letters.models": {
            "handlers": ["console"] if "test" not in environ.sys.argv else [],
            "level": "INFO",
        },
    },
    "formatters": {
        "app": {
            "format": (
                "%(asctime)s [%(levelname)-7s] "
                # "(%(module)s.%(funcName)s) %(message)s"
                "(%(pathname)s:%(lineno)s) %(message)s"
            ),
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
    },
}
# END LOGGING CONFIGURATION

# Your common stuff: Below this line define 3rd party library settings
# Guardian settings
ANONYMOUS_USER_ID = -1
ANONYMOUS_USER_NAME = "AnonymousUser"
GUARDIAN_MONKEY_PATCH_USER = False
JUDGEMENT_BOT_USERNAME = env.str("JUDGEMENT_BOT_USERNAME", "JudgementBot")
JUDGEMENT_BOT_EMAIL = env.str("JUDGEMENT_BOT_EMAIL", "judgementbot@judgement.bot")
AI_ASSISTANT_USERNAME = env.str("AI_ASSISTANT_USERNAME", "AIAssistant")
AI_ASSISTANT_EMAIL = env.str("AI_ASSISTANT_EMAIL", "aiassistant@ai.assistant")

LANGUAGES = (("pl", _("Polish")), ("en", _("English")))

LOCALE_PATHS = (str(APPS_DIR.path("templates/locale")),)

# APP_MODE used to differentiate dev, demo and production environments
# use DEV, DEMO and PROD values in env variable APP_MODE
# A lot of hardcoded templates and testing data contains "@porady.siecobywatelska.pl"
TESTING = (len(sys.argv) > 1 and sys.argv[1] == "test") or env("TEST", default=False)
# To bypass MFA in E2E tests, we use a custom header and secret.
E2E_MFA_BYPASS_ENABLED = TESTING
E2E_MFA_BYPASS_SECRET = env.str("E2E_MFA_BYPASS_SECRET", "")

# Email settings for cases. Uses different email addresses in different environments
# to avoid sending emails to real users. PORADNIA_EMAIL_DOMAIN is also the domain
# ReceiveEmailView.is_allowed_recipient() accepts inbound mail for.
PORADNIA_EMAIL_DOMAIN = "porady.siecobywatelska.pl"
if APP_MODE == "DEV" and not TESTING:
    PORADNIA_EMAIL_DOMAIN = "dev.porady.siecobywatelska.pl"
elif APP_MODE == "DEMO" and not TESTING:
    PORADNIA_EMAIL_DOMAIN = "staging.porady.siecobywatelska.pl"
PORADNIA_EMAIL_OUTPUT = f"sprawa-%(id)s@{PORADNIA_EMAIL_DOMAIN}"
PORADNIA_EMAIL_INPUT = rf"sprawa-(?P<pk>\d+)@{re.escape(PORADNIA_EMAIL_DOMAIN)}"

# Other Poradnia settings
ATOMIC_REQUESTS = True

AVATAR_GRAVATAR_DEFAULT = "retro"
FEEDBACK_FILTER = "poradnia.feedback_custom.filters.AtomFeedbackFilter"
FEEDBACK_FORM_SUBMIT = "poradnia.feedback_custom.forms.FeedbackForm"
FEEDBACK_GITHUB_REPO = "https://github.com/watchdogpolska/poradnia"

DJANGO_MAILBOX_STORE_ORIGINAL_MESSAGE = True

TEST_RUNNER = "django.test.runner.DiscoverRunner"

EMAIL_BACKEND = env.str(
    "DJANGO_EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [str(APPS_DIR.path("templates"))],
        "OPTIONS": {
            "context_processors": (
                "django.contrib.auth.context_processors.auth",
                "django.template.context_processors.debug",
                "django.template.context_processors.i18n",
                "django.template.context_processors.media",
                "django.template.context_processors.static",
                "django.template.context_processors.tz",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.request",
                "poradnia.utils.context_processors.ui_mode",
            ),
            "loaders": [
                "django.template.loaders.filesystem.Loader",
                "django.template.loaders.app_directories.Loader",
            ],
            "debug": DEBUG,
            "libraries": {  # Adding this section should work around the issue.
                "staticfiles": "django.templatetags.static",
                "i18n": "django.templatetags.i18n",
            },
        },
    }
]
FILTERS_HELP_TEXT_FILTER = False

FILE_UPLOAD_PERMISSIONS = 0o644

# Enable rich text formatting. Reverts to legacy plain text display when disabled.
RICH_TEXT_ENABLED = env.bool("DJANGO_RICH_TEXT_ENABLED", True)

# Django-GitHub-Revision
GITHUB_REVISION_REPO_URL = "https://github.com/watchdogpolska/poradnia"

LETTER_RECEIVE_SECRET = env.str("LETTER_RECEIVE_SECRET", "")

LETTER_RECEIVE_WHITELISTED_ADDRESS = env.str(
    "LETTER_RECEIVE_WHITELISTED_ADDRESS", "porady@siecobywatelska.pl,"
).split(",")

# IPs allowed to call the inbound-mail webhook (e.g. the imap-to-webhook host).
# Empty means no IP restriction is enforced (only the shared secret gates access).
LETTER_RECEIVE_ALLOWED_IPS = [
    ip for ip in env.str("LETTER_RECEIVE_ALLOWED_IPS", "").split(",") if ip
]

DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

TINYMCE_DEFAULT_CONFIG = {
    "theme": "silver",
    "promotion": False,
    # This project uses the open-source (GPL) release of TinyMCE, not a
    # commercial license - without this, TinyMCE 6+ assumes evaluation
    # mode and logs a console warning on every page it loads on.
    "license_key": "gpl",
    "height": 500,
    "menubar": True,
    "lineheight": 1,
    "plugins": "advlist,autolink,lists,link,image,charmap,preview,anchor,"
    "searchreplace,visualblocks,code,fullscreen,insertdatetime,media,table,"
    "code,help,wordcount",
    "toolbar": "undo redo | formatselect | lineheight | fontsizeselect |"
    "bold italic backcolor | alignleft aligncenter "
    "alignright alignjustify | bullist numlist outdent indent | "
    "charmap | removeformat | help",
}

# Use the TinyMCE rich text editor for tinycontent's admin content field
# instead of the default plain textarea.
TINYCONTENT_USE_TINYMCE = True

# Scan templates for {% tinycontent %}/{% tinycontent_simple %} usages and
# auto-create blank content blocks for names that don't exist yet. Runs
# after `migrate` (DEBUG=False) or on app startup (DEBUG=True); this is
# the only way new blocks get created now that manual admin "Add" is
# disabled. Set explicitly (matches the library default) since our
# tinycontent_add.html override relies on this running to populate `obj`.
TINYCONTENT_AUTO_INDEX = True


ROSETTA_SHOW_AT_ADMIN_PANEL = True

# Rosetta translation settings
ROSETTA_ENABLE_TRANSLATION_SUGGESTIONS = True
ROSETTA_EXCLUDED_APPLICATIONS = (
    "django.contrib.admin",  # for some reason does not exclue admin app
    "django.contrib.auth",
    "constance",
    "allauth",
    "dal_alight",
    "django_tables2",
    "rosetta",
    "simple_history",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "django_filters",
    "vies",
)
AZURE_CLIENT_SECRET = env.str("ROSETTA_AZURE_CLIENT_SECRET", "")

# Cloudflare Turnstile CAPTCHA settings
TURNSTILE_SITEKEY = env.str("TURNSTILE_SITE_KEY", "")
TURNSTILE_SECRET = env.str("TURNSTILE_SECRET_KEY", "")
# When False, removes the Turnstile CAPTCHA field from NewCaseForm.
# Set to False in local development to skip CAPTCHA without configuring Turnstile keys.
TURNSTILE_ENABLE = env.bool("TURNSTILE_ENABLE", True)

# When False, EnforceStaffMfaOnPasswordLoginMiddleware is fully disabled.
# Set to False in local development to allow staff (including superusers) to log in
# with password only, without configuring TOTP.
MFA_ENFORCE_ENABLED = env.bool("MFA_ENFORCE_ENABLED", True)

# Send notifications to case or letter change/addition author
NOTIFY_AUTHOR = env.bool("NOTIFY_AUTHOR", True)

# The number of years after which cases will be listed to delete
YEARS_TO_STORE_CASES = env.int("YEARS_TO_STORE_CASES", 6)

BLEACH_ALLOWED_TAGS = {
    "a",
    "abbr",
    "acronym",
    "b",
    "blockquote",
    "code",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "strong",
    "em",
    "p",
    "ul",
    "ol",
    "i",
    "li",
    "br",
    "sub",
    "sup",
    "hr",
    "pre",
    "img",
    "div",
    "span",
    "u",
    "s",
    "table",
    "caption",
    "thead",
    "tbody",
    "tfoot",
    "tr",
    "th",
    "td",
}

BLEACH_ALLOWED_ATTRIBUTES = ALLOWED_ATTRIBUTES = {
    "a": ["href", "title", "target", "rel"],
    "abbr": ["title"],
    "acronym": ["title"],
    "img": ["alt", "src", "title", "width", "height"],
    "table": ["border"],
    "th": ["colspan", "rowspan", "scope"],
    "td": ["colspan", "rowspan"],
}

# Inline styles TinyMCE writes into letters. Layout properties that can take an
# element out of the letter's box (position, margin, transform, z-index...) and
# anything loading a URL (background, background-image...) must stay out.
BLEACH_ALLOWED_CSS_PROPERTIES = {
    "background-color",
    "border-collapse",
    "border-color",
    "border-style",
    "border-width",
    "color",
    "font-family",
    "font-size",
    "font-style",
    "font-weight",
    "height",
    "line-height",
    "padding-left",
    "text-align",
    "text-decoration",
    "vertical-align",
    "width",
}

# CELERY CONFIGURATION
# Celery settings for background task processing
# Using RabbitMQ as message broker and database for result backend

CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# None = infinite retries on startup; override via env for finite retry count
CELERY_BROKER_CONNECTION_MAX_RETRIES = env.int(
    "CELERY_BROKER_CONNECTION_MAX_RETRIES", default=None
)
# Timeout (seconds) used by healthcheck_task when probing the broker
CELERY_BROKER_CONNECTION_TIMEOUT = env.int(
    "CELERY_BROKER_CONNECTION_TIMEOUT", default=15
)
CELERY_BROKER_HEARTBEAT = 30  # helps detect dead connections faster
CELERY_BROKER_URL = env.str("CELERY_BROKER_URL", "amqp://guest:guest@localhost:5672//")
CELERY_TIMEZONE = TIME_ZONE  # Use Django's timezone setting
CELERY_ENABLE_UTC = USE_TZ  # Use Django's UTC setting

# Task routing and execution
CELERY_TASK_ALWAYS_EAGER = TESTING  # Execute tasks synchronously during testing
CELERY_TASK_EAGER_PROPAGATES = TESTING
CELERY_TASK_STORE_EAGER_RESULT = TESTING

# Task result settings
CELERY_RESULT_EXPIRES = 604_800  # Results expire after 1 week
CELERY_TASK_IGNORE_RESULT = False
CELERY_TASK_TRACK_STARTED = True
CELERY_RESULT_EXTENDED = True
CELERY_WORKER_SEND_TASK_EVENTS = True
CELERY_TASK_SEND_SENT_EVENT = True

# Task retry configuration
CELERY_TASK_DEFAULT_RETRY_DELAY = 60  # Default retry delay in seconds
CELERY_TASK_MAX_RETRIES = 3

# Worker settings
CELERY_WORKER_PREFETCH_MULTIPLIER = 1  # Disable prefetching for better load balancing
CELERY_WORKER_MAX_TASKS_PER_CHILD = env.int("CELERY_WORKER_MAX_TASKS_PER_CHILD", 100)
CELERY_TASK_ACKS_LATE = False  # keep default
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_TASK_SOFT_TIME_LIMIT = 330
CELERY_TASK_TIME_LIMIT = 360

# Serialization
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]

# Logging integration
CELERY_WORKER_HIJACK_ROOT_LOGGER = False  # Don't hijack Django's logging

# Task routing
CELERY_TASK_DEFAULT_QUEUE = "poradnia"

# Beat schedule configuration (using database scheduler)
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"

# Example periodic tasks schedule (for reference and testing)
# In production, tasks are managed via Django admin interface
CELERY_BEAT_SCHEDULE = {
    # Example: Test task every 30 seconds (for development testing)
    # "test-every-30-seconds": {
    #     "task": "config.celery.test_task",
    #     "schedule": 30.0,
    #     "args": ("Scheduled test result task",),
    # },
}

# Rabbit MQ monitoring settings
RABBITMQ_API_URL = env.str("RABBITMQ_API_URL", "http://localhost:15672")
broker = urlparse(CELERY_BROKER_URL)
RABBITMQ_API_USER = env.str("RABBITMQ_API_USER", "")
RABBITMQ_API_PASSWORD = env.str("RABBITMQ_API_PASSWORD", "")
CELERY_MONITOR_VHOST = env.str(
    "CELERY_MONITOR_VHOST",
    unquote(broker.path.lstrip("/")),
)
CELERY_MONITOR_QUEUES = [
    CELERY_TASK_DEFAULT_QUEUE,
]
CELERY_WORKER_STALE_AFTER_SECONDS = 180
CELERY_MONITOR_WORKER_CLEANUP_AFTER_SECONDS = 3600
CELERY_MONITOR_MIN_WORKERS = env.int("CELERY_MONITOR_MIN_WORKERS", 1)
# ### Uused settings
# RABBITMQ_QUEUE_WARNING_THRESHOLD = env.int("RABBITMQ_QUEUE_WARNING_THRESHOLD", 50)
# RABBITMQ_QUEUE_CRITICAL_THRESHOLD = env.int("RABBITMQ_QUEUE_CRITICAL_THRESHOLD", 100)
# RABBITMQ_WORKER_WARNING_THRESHOLD = env.int("RABBITMQ_WORKER_WARNING_THRESHOLD", 1)
# RABBITMQ_WORKER_CRITICAL_THRESHOLD = env.int("RABBITMQ_WORKER_CRITICAL_THRESHOLD", 0)
CELERY_QUEUE_READY_WARN = env.int("CELERY_QUEUE_READY_WARN", 50)
CELERY_QUEUE_READY_CRIT = env.int("CELERY_QUEUE_READY_CRIT", 200)
CELERY_QUEUE_UNACK_WARN = env.int("CELERY_QUEUE_UNACK_WARN", 5)
CELERY_QUEUE_UNACK_CRIT = env.int("CELERY_QUEUE_UNACK_CRIT", 20)
CELERY_MONITOR_SLA_WARN_MS = env.int("CELERY_MONITOR_SLA_WARN_MS", 15000)
CELERY_MONITOR_SLA_CRIT_MS = env.int("CELERY_MONITOR_SLA_CRIT_MS", 60000)

# END CELERY CONFIGURATION

FILE_TO_TEXT_URL = env("FILE_TO_TEXT_URL", default="http://localhost:9980/")
FILE_TO_TEXT_TOKEN = env("FILE_TO_TEXT_TOKEN", default="")
FILE_TO_TEXT_CONNECT_TIMEOUT = 10
FILE_TO_TEXT_READ_TIMEOUT = (
    CELERY_TASK_SOFT_TIME_LIMIT - FILE_TO_TEXT_CONNECT_TIMEOUT - 5
)
FILE_TO_TEXT_REQUEST_TIMEOUTS = (
    FILE_TO_TEXT_CONNECT_TIMEOUT,
    FILE_TO_TEXT_READ_TIMEOUT,
)

# n8n API settings for workflow automation
N8N_ADVICE_WEBHOOK_URL = env("N8N_ADVICE_WEBHOOK_URL", default="")
N8N_ADVICE_WEBHOOK_TOKEN = env("N8N_ADVICE_WEBHOOK_TOKEN", default="")
N8N_ADVICE_WEBHOOK_TIMEOUT = env.int("N8N_ADVICE_WEBHOOK_TIMEOUT", default=30)
N8N_ARTICLES_SEARCH_WEBHOOK = env("N8N_ARTICLES_SEARCH_WEBHOOK", default="")
N8N_ARTICLES_SEARCH_WEBHOOK_TOKEN = env("N8N_ARTICLES_SEARCH_WEBHOOK_TOKEN", default="")
N8N_ARTICLES_SEARCH_CALLBACK = env("N8N_ARTICLES_SEARCH_CALLBACK", default="")
N8N_ARTICLES_SEARCH_CALLBACK_TOKEN = env(
    "N8N_ARTICLES_SEARCH_CALLBACK_TOKEN", default=""
)
N8N_ARTICLES_SEARCH_WEBHOOK_TIMEOUT = env.int(
    "N8N_ARTICLES_SEARCH_WEBHOOK_TIMEOUT", default=10
)
N8N_CASE_TAGS_WEBHOOK = env("N8N_CASE_TAGS_WEBHOOK", default="")
N8N_CASE_TAGS_WEBHOOK_TOKEN = env("N8N_CASE_TAGS_WEBHOOK_TOKEN", default="")
N8N_CASE_TAGS_WEBHOOK_TIMEOUT = env.int("N8N_CASE_TAGS_WEBHOOK_TIMEOUT", default=10)
N8N_CASE_TAGS_CALLBACK = env("N8N_CASE_TAGS_CALLBACK", default="")
N8N_CASE_TAGS_CALLBACK_TOKEN = env("N8N_CASE_TAGS_CALLBACK_TOKEN", default="")
N8N_SIMILAR_CASES_WEBHOOK = env("N8N_SIMILAR_CASES_WEBHOOK", default="")
N8N_SIMILAR_CASES_WEBHOOK_TOKEN = env("N8N_SIMILAR_CASES_WEBHOOK_TOKEN", default="")
N8N_SIMILAR_CASES_WEBHOOK_TIMEOUT = env.int(
    "N8N_SIMILAR_CASES_WEBHOOK_TIMEOUT", default=10
)
N8N_SIMILAR_CASES_CALLBACK_TOKEN = env("N8N_SIMILAR_CASES_CALLBACK_TOKEN", default="")
N8N_SIMILAR_CASES_INDEX_WEBHOOK = env("N8N_SIMILAR_CASES_INDEX_WEBHOOK", default="")
N8N_SIMILAR_CASES_INDEX_WEBHOOK_TOKEN = env(
    "N8N_SIMILAR_CASES_INDEX_WEBHOOK_TOKEN", default=""
)
N8N_SIMILAR_CASES_INDEX_WEBHOOK_TIMEOUT = env.int(
    "N8N_SIMILAR_CASES_INDEX_WEBHOOK_TIMEOUT", default=180
)

# Similar closed cases: Django pushes eligible closed cases to the n8n index
# webhook. SIMILAR_CASES_INDEX_ENABLED is the kill switch for the signals and
# the periodic sync task.
SIMILAR_CASES_INDEX_ENABLED = env.bool("SIMILAR_CASES_INDEX_ENABLED", default=False)
SIMILAR_CASES_TEXT_MAX_CHARS = env.int("SIMILAR_CASES_TEXT_MAX_CHARS", default=12000)
SIMILAR_CASES_MIN_TEXT_CHARS = env.int("SIMILAR_CASES_MIN_TEXT_CHARS", default=200)
SIMILAR_CASES_SYNC_PAUSE_SECONDS = env.int(
    "SIMILAR_CASES_SYNC_PAUSE_SECONDS", default=3
)

# Whether new cases created from received e-mail should automatically trigger
# AI tagging / FOI article search as a background follow-up.
AUTO_REQUEST_AI_TAGS_FOR_NEW_CASES = env.bool(
    "AUTO_REQUEST_AI_TAGS_FOR_NEW_CASES", default=False
)
AUTO_SEARCH_ARTICLES_FOR_NEW_CASES = env.bool(
    "AUTO_SEARCH_ARTICLES_FOR_NEW_CASES", default=False
)
