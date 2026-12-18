from django.urls import path

from . import views

urlpatterns = [
    path("", views.CaseListView.as_view(), name="list"),
    path(
        "table/",
        views.CaseTableView.as_view(),
        name="table",
    ),
    path(
        "case_table_ajax_data/",
        views.CaseAjaxDatatableView.as_view(),
        name="case_table_ajax_data",
    ),
    path("sprawa-<int:pk>/edytuj/", views.CaseUpdateView.as_view(), name="edit"),
    path("sprawa-<int:pk>/zamknij/", views.CaseCloseView.as_view(), name="close"),
    path("sprawa-<int:pk>/otworz/", views.CaseReopenView.as_view(), name="reopen"),
    path("sprawa-<int:pk>/scal/", views.CaseMergeView.as_view(), name="merge"),
    path(
        "sprawa-<int:pk>/szukaj-artykulow/",
        views.CaseSearchArticlesView.as_view(direct_search=True),
        name="search_articles",
    ),
    path(
        "sprawa-<int:pk>/klasyfikuj-szukaj-artykulow/",
        views.CaseSearchArticlesView.as_view(direct_search=False),
        name="classify_and_search_articles",
    ),
    path(
        "sprawa-<int:pk>/podobne-sprawy/",
        views.CaseFindSimilarCasesView.as_view(),
        name="find_similar_cases",
    ),
    path(
        "sprawa-<int:pk>/taguj-sprawa/",
        views.CaseRequestAiTagsView.as_view(),
        name="request_ai_tags",
    ),
    path(
        "sprawa-<int:pk>/uprawnienia/",
        views.UserPermissionCreateView.as_view(),
        name="permission_add",
    ),
    path(
        "sprawa-<int:pk>/uprawnienia-<username>/",
        views.UserPermissionUpdateView.as_view(),
        name="permission_update",
    ),
    path(
        "sprawa-<int:pk>/uprawnienia-<username>/~remove",
        views.UserPermissionRemoveView.as_view(),
        name="permission_remove",
    ),
    path(
        "sprawa-<int:pk>/uprawnienia/przyznaj/",
        views.CaseGroupPermissionView.as_view(),
        name="permission_grant",
    ),
    path(
        "sprawa-<int:pk>/podsumowanie-porady/",
        views.CaseAdviceSummaryModalView.as_view(),
        name="advice_summary_modal",
    ),
    path("sprawa-<int:pk>/", views.CaseDetailView.as_view(), name="detail"),
    path("~autocomplete", views.CaseAutocomplete.as_view(), name="autocomplete"),
]

app_name = "poradnia.cases"
