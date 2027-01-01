from allauth.account.decorators import secure_admin_login
from django.conf import settings
from django.contrib import admin
from django.http import HttpResponseServerError
from django.template import loader
from django.urls import include, path, re_path
from django.views.generic import RedirectView, TemplateView

from poradnia.letters.views.cbv import ProtectedMediaView
from poradnia.template_mail.views import email_catalog_view
from poradnia.utils.views import messages_catalog_view, ui_mode_view

admin.autodiscover()
# One login page for everyone, with two-factor authentication and rate limits.
admin.site.login = secure_admin_login(admin.site.login)

urlpatterns = [
    path("", TemplateView.as_view(template_name="pages/home.html"), name="home"),
    # Must precede admin.site.urls to take priority over its catch-all.
    path("admin/email-catalog/", email_catalog_view, name="email_catalog"),
    path("admin/messages-catalog/", messages_catalog_view, name="messages_catalog"),
    path("admin/", admin.site.urls),
    path("ui-mode/", ui_mode_view, name="ui_mode_switch"),
    path("navsearch/", include("poradnia.navsearch.urls", namespace="navsearch")),
    # User management
    path("uzytkownik/klucze", include("poradnia.keys.urls", namespace="keys")),
    path("uzytkownik/", include("poradnia.users.urls", namespace="users")),
    path("konta/", include("allauth.urls")),
    # Poradnia
    path("sprawy/", include("poradnia.cases.urls", namespace="cases")),
    path("listy/", include("poradnia.letters.urls", namespace="letters")),
    path("wydarzenia/", include("poradnia.events.urls", namespace="events")),
    path("porady/", include("poradnia.advicer.urls", namespace="advicer")),
    path("uwagi/", include("poradnia.tasty_feedback.urls", namespace="tasty_feedback")),
    path("sprawy_sadowe/", include("poradnia.judgements.urls", namespace="judgements")),
    path("dashboard/", include("poradnia.dashboard.urls", namespace="dashboard")),
    path(
        "ai-assistant/", include("poradnia.ai_assistant.urls", namespace="ai_assistant")
    ),
    path("teryt/", include("poradnia.teryt.urls", namespace="teryt")),
    path("robots.txt", TemplateView.as_view(template_name="robots.txt")),
    path(
        "favicon.ico",
        RedirectView.as_view(
            url=settings.STATIC_URL + "images/favicon-32x26.png", permanent=True
        ),
    ),
    path(
        "strony/regulamin-poradnictwa/",
        TemplateView.as_view(template_name="pages/terms.html"),
        name="terms",
    ),
    path(
        "strony/polityka-prywatnosci/",
        TemplateView.as_view(template_name="pages/privacy.html"),
        name="privacy",
    ),
    path(
        "strony/deklaracja-dostepnosci/",
        TemplateView.as_view(template_name="pages/accessibility_statement.html"),
        name="accessibility_statement",
    ),
    re_path(r"^media/(?P<path>.*)$", ProtectedMediaView.as_view()),
]

if "rosetta" in settings.INSTALLED_APPS:
    urlpatterns += [path("rosetta/", include("rosetta.urls"))]

if "debug_toolbar" in settings.INSTALLED_APPS:
    import debug_toolbar

    urlpatterns += [path("__debug__/", include(debug_toolbar.urls))]


def handler500(request):
    """500 error handler which includes ``request`` in the context.

    Templates: `500.html`
    Context: None
    """

    t = loader.get_template("500.html")
    return HttpResponseServerError(t.render({"request": request}))
