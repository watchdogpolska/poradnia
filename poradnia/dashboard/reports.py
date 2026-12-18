from collections import defaultdict

from django.db.models import Count, Q
from django.db.models.functions import ExtractYear, TruncMonth
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from poradnia.advicer.models import (
    Advice,
    Area,
    InstitutionKind,
    Issue,
    PersonKind,
    Scope,
)
from poradnia.cases.models import Case
from poradnia.events.models import Event
from poradnia.judgements.models import CourtCase, CourtSession
from poradnia.letters.models import Attachment, Letter
from poradnia.users.models import User

MIN_YEAR = 2018

TOTAL_LABEL = _("TOTAL")
ANY_TOTAL_LABEL = _("ANY / TOTAL")
NONE_LABEL = _("None")

NEW_CASES_LABEL = _("New cases")
NEW_USERS_WITH_CASES_LABEL = _("New users with cases")
STAFF_LETTERS_LABEL = _("Letters created by staff")
STAFF_ATTACHMENTS_LABEL = _("Attachments created by staff")
COURT_CASES_LABEL = _("Court cases")
COURT_SESSIONS_LABEL = _("Court sessions")
EVENTS_LABEL = _("Events")

AI_FALLBACK_NOTE = (
    " Jeśli porada nie ma tego tagu, liczona jest sugestia asystenta AI "
    "oczekująca na przegląd (kolumna „w tym sugestie AI”); sugestie "
    "zaakceptowane lub odrzucone nie są brane pod uwagę."
)

CASE_LETTER_BUCKETS = (
    ("cases_le_5", _("cases <= 5"), 0, 5),
    ("cases_6_10", _("cases 6-10"), 6, 10),
    ("cases_11_20", _("cases 11-20"), 11, 20),
    ("cases_21_50", _("cases 21-50"), 21, 50),
    ("cases_50_plus", _("cases > 50"), 51, None),
)

CASE_LETTER_COUNT_BUCKETS = (
    ("b_le5", _("case letters count <=5"), 0, 5),
    ("b_6_10", _("case letters count 6-10"), 6, 10),
    ("b_11_20", _("case letters count 11-20"), 11, 20),
    ("b_21_50", _("case letters count 21-50"), 21, 50),
    ("b_51_100", _("case letters count 51-100"), 51, 100),
    ("b_100p", _("case letters count 100+"), 101, None),
)


def _bucket_filter(field, low, high):
    lookup = {f"{field}__gte": low}
    if high is not None:
        lookup[f"{field}__lte"] = high
    return Q(**lookup)


def _in_bucket(value, low, high):
    return value >= low and (high is None or value <= high)


def _month_columns():
    return [{"key": "month", "label": _("Month")}]


def users_report(year):
    """Monthly count of clients who opened new cases, bucketed by how many
    cases each client opened that month, plus a TOTAL row over all
    (client, month) groups (matches the source SQL's WITH ROLLUP semantics,
    i.e. it is not a distinct-client-per-year count).
    """
    columns = (
        _month_columns()
        + [
            {"key": "users_with_new_case", "label": _("users with new case")},
        ]
        + [{"key": key, "label": label} for key, label, _lo, _hi in CASE_LETTER_BUCKETS]
    )

    grouped = (
        Case.objects.filter(created_on__year=year, client_id__isnull=False)
        .annotate(month=TruncMonth("created_on"))
        .values("client_id", "month")
        .annotate(cnt=Count("id"))
    )

    by_month = defaultdict(list)
    for entry in grouped:
        by_month[entry["month"].strftime("%Y-%m")].append(entry["cnt"])

    def build_row(month_label, counts):
        row = {"month": month_label, "users_with_new_case": len(counts)}
        for key, _label, low, high in CASE_LETTER_BUCKETS:
            row[key] = sum(1 for cnt in counts if _in_bucket(cnt, low, high))
        return row

    rows = [
        build_row(month_label, counts)
        for month_label, counts in sorted(by_month.items())
    ]
    all_counts = [cnt for counts in by_month.values() for cnt in counts]
    total_row = build_row(str(TOTAL_LABEL), all_counts)
    total_row["pinned"] = True
    rows.append(total_row)

    return {
        "title": _("Users report"),
        "description": (
            "Liczba klientów, którzy założyli nową sprawę w danym miesiącu, "
            "pogrupowana według tego, ile spraw założył każdy z nich w tym "
            "samym miesiącu."
        ),
        "columns": columns,
        "rows": rows,
    }


def cases_report(year):
    """Monthly count of cases created, bucketed by each case's (denormalized)
    letter_count, plus a TOTAL row.
    """
    columns = (
        _month_columns()
        + [{"key": "cases_created", "label": _("cases created")}]
        + [
            {"key": key, "label": label}
            for key, label, _lo, _hi in CASE_LETTER_COUNT_BUCKETS
        ]
    )

    annotations = {"cases_created": Count("id")}
    for key, _label, low, high in CASE_LETTER_COUNT_BUCKETS:
        annotations[key] = Count("id", filter=_bucket_filter("letter_count", low, high))

    grouped = (
        Case.objects.filter(created_on__year=year)
        .annotate(month=TruncMonth("created_on"))
        .values("month")
        .annotate(**annotations)
        .order_by("month")
    )

    rows = []
    totals = defaultdict(int)
    for entry in grouped:
        row = {"month": entry["month"].strftime("%Y-%m")}
        for key in annotations:
            row[key] = entry[key]
            totals[key] += entry[key]
        rows.append(row)

    total_row = {"month": str(TOTAL_LABEL), **totals, "pinned": True}
    rows.append(total_row)

    return {
        "title": _("Cases report"),
        "description": (
            "Liczba spraw założonych w danym miesiącu, pogrupowana według "
            "liczby listów zgromadzonych w każdej z tych spraw."
        ),
        "columns": columns,
        "rows": rows,
    }


def staff_letters_report(year):
    """Monthly count of staff-authored letters and their attachments."""
    columns = _month_columns() + [
        {"key": "letters_by_staff", "label": _("letters by staff")},
        {"key": "attachments_by_staff", "label": _("attachments by staff")},
    ]

    grouped = (
        Letter.objects.filter(created_by_is_staff=True, created_on__year=year)
        .annotate(month=TruncMonth("created_on"))
        .values("month")
        .annotate(
            letters_by_staff=Count("id", distinct=True),
            attachments_by_staff=Count("attachment"),
        )
        .order_by("month")
    )

    rows = []
    total_letters = 0
    total_attachments = 0
    for entry in grouped:
        rows.append(
            {
                "month": entry["month"].strftime("%Y-%m"),
                "letters_by_staff": entry["letters_by_staff"],
                "attachments_by_staff": entry["attachments_by_staff"],
            }
        )
        total_letters += entry["letters_by_staff"]
        total_attachments += entry["attachments_by_staff"]

    rows.append(
        {
            "month": str(TOTAL_LABEL),
            "letters_by_staff": total_letters,
            "attachments_by_staff": total_attachments,
            "pinned": True,
        }
    )

    return {
        "title": _("Staff letters report"),
        "description": (
            "Liczba listów wysłanych przez zespół oraz liczba załączników "
            "dodanych do tych listów w poszczególnych miesiącach."
        ),
        "columns": columns,
        "rows": rows,
    }


def _ai_tag_ids(tags, field, many):
    """Integer ids stored under ``field``: a list for M2M fields, a single
    value for FKs. Anything else (bools, strings, wrong shape) is dropped."""
    if not isinstance(tags, dict):
        return set()
    value = tags.get(field)
    if many:
        values = value if isinstance(value, list) else []
    else:
        values = [value]
    return {v for v in values if isinstance(v, int) and not isinstance(v, bool)}


def _effective_case_tags(year, field):
    """Map case_id -> (set of related ids, from_ai) for the year's cases.

    The Advice's own value wins; only when it is empty is the pending AI
    suggestion used instead (the whole value, never merged item by item).
    AI ids aren't FK-checked, so callers must drop ids that no longer exist.
    """
    many = Advice._meta.get_field(field).many_to_many
    advices = Advice.objects.filter(case__created_on__year=year, case__isnull=False)

    result = {}
    staff_pairs = advices.filter(**{f"{field}__isnull": False}).values_list(
        "case_id", f"{field}__id" if many else f"{field}_id"
    )
    for case_id, related_id in staff_pairs:
        result.setdefault(case_id, (set(), False))[0].add(related_id)

    # Only suggestions still awaiting review: an accepted one was already
    # copied onto the Advice (so an empty field now was cleared on purpose),
    # and rejecting keeps ai_assistant_tags but marks the suggestion wrong.
    ai_rows = advices.filter(
        ai_assistant_tags__isnull=False,
        ai_tags_request__accepted_at__isnull=True,
        ai_tags_request__rejected_at__isnull=True,
    ).values_list("case_id", "ai_assistant_tags")
    for case_id, tags in ai_rows:
        if case_id in result:
            continue
        ids = _ai_tag_ids(tags, field, many)
        if ids:
            result[case_id] = (ids, True)
    return result


def _case_breakdown(
    year, field, related_model, id_column, name_column, title, description
):
    total_cases = Case.objects.filter(created_on__year=year).count()
    case_tags = _effective_case_tags(year, field)

    all_ids = set().union(*(ids for ids, _from_ai in case_tags.values()))
    names = dict(related_model.objects.filter(id__in=all_ids).values_list("id", "name"))

    cases_by_related = defaultdict(set)
    ai_cases_by_related = defaultdict(set)
    any_cases = set()
    any_ai_cases = set()
    for case_id, (ids, from_ai) in case_tags.items():
        for related_id in ids:
            if related_id not in names:  # AI id of a since-deleted row
                continue
            cases_by_related[related_id].add(case_id)
            any_cases.add(case_id)
            if from_ai:
                ai_cases_by_related[related_id].add(case_id)
                any_ai_cases.add(case_id)

    columns = [
        {"key": id_column, "label": _("id")},
        {"key": name_column, "label": _("name")},
        {"key": "cases_assigned", "label": _("cases assigned")},
        {"key": "cases_assigned_ai", "label": _("of which AI suggestions")},
        {"key": "cases_missing", "label": _("cases missing")},
    ]

    rows = []
    for related_id in sorted(cases_by_related):
        cases_assigned = len(cases_by_related[related_id])
        rows.append(
            {
                id_column: related_id,
                name_column: names[related_id],
                "cases_assigned": cases_assigned,
                "cases_assigned_ai": len(ai_cases_by_related[related_id]),
                "cases_missing": total_cases - cases_assigned,
            }
        )

    rows.append(
        {
            id_column: "",
            name_column: str(ANY_TOTAL_LABEL),
            "cases_assigned": len(any_cases),
            "cases_assigned_ai": len(any_ai_cases),
            "cases_missing": total_cases - len(any_cases),
            "pinned": True,
        }
    )

    return {
        "title": title,
        "description": description + AI_FALLBACK_NOTE,
        "columns": columns,
        "rows": rows,
    }


def scopes_report(year):
    return _case_breakdown(
        year,
        "scope",
        Scope,
        "scope_id",
        "scope_name",
        _("Scopes report"),
        (
            "Liczba spraw przypisanych do poszczególnych zakresów "
            "poradnictwa oraz liczba spraw bez przypisanego zakresu."
        ),
    )


def issues_report(year):
    return _case_breakdown(
        year,
        "issues",
        Issue,
        "issue_id",
        "issue_name",
        _("Issues report"),
        (
            "Liczba spraw przypisanych do poszczególnych zagadnień oraz "
            "liczba spraw, do których nie przypisano żadnego zagadnienia."
        ),
    )


def areas_report(year):
    return _case_breakdown(
        year,
        "area",
        Area,
        "area_id",
        "area_name",
        _("Areas report"),
        (
            "Liczba spraw przypisanych do poszczególnych obszarów "
            "tematycznych oraz liczba spraw bez przypisanego obszaru."
        ),
    )


def institution_kind_report(year):
    return _case_breakdown(
        year,
        "institution_kind",
        InstitutionKind,
        "kind_id",
        "kind_name",
        _("Institution kind report"),
        (
            "Liczba spraw przypisanych do poszczególnych rodzajów podmiotów "
            "zobowiązanych oraz liczba spraw bez takiego przypisania."
        ),
    )


def person_kind_report(year):
    return _case_breakdown(
        year,
        "person_kind",
        PersonKind,
        "kind_id",
        "kind_name",
        _("Person kind report"),
        (
            "Liczba spraw przypisanych do poszczególnych rodzajów osób, "
            "których dotyczyła porada, oraz liczba spraw bez takiego "
            "przypisania."
        ),
    )


def courtsessions_report():
    """Pivots court session counts into one column per distinct year found
    in the data, replicating the source SQL's dynamic prepared-statement
    pivot.
    """
    years = sorted(
        CourtSession.objects.exclude(created__isnull=True)
        .annotate(y=ExtractYear("created"))
        .values_list("y", flat=True)
        .distinct()
    )

    year_keys = [f"y_{year}" for year in years]
    annotations = {
        f"y_{year}": Count("id", filter=Q(created__year=year)) for year in years
    }

    grouped = (
        CourtSession.objects.values("parser_key")
        .annotate(**annotations, total=Count("id"))
        .order_by("parser_key")
    )

    columns = (
        [{"key": "parser_key", "label": _("parser key")}]
        + [{"key": f"y_{year}", "label": str(year)} for year in years]
        + [{"key": "total", "label": _("total")}]
    )

    rows = []
    totals = defaultdict(int)
    for entry in grouped:
        row = {"parser_key": entry["parser_key"] or str(NONE_LABEL)}
        for key in year_keys + ["total"]:
            row[key] = entry[key]
            totals[key] += entry[key]
        rows.append(row)

    rows.append({"parser_key": str(TOTAL_LABEL), **totals, "pinned": True})

    return {
        "title": _("Court sessions report"),
        "description": (
            "Liczba rozpraw sądowych zarejestrowanych dla poszczególnych "
            "sądów, w podziale na lata."
        ),
        "columns": columns,
        "rows": rows,
    }


def _per_year_counts(queryset, date_field, years, id_field="id", distinct=False):
    annotations = {
        f"y_{year}": Count(
            id_field, filter=Q(**{f"{date_field}__year": year}), distinct=distinct
        )
        for year in years
    }
    return queryset.aggregate(**annotations)


def summary_report():
    """One row per headline metric, one column per year (MIN_YEAR..current),
    giving management a single at-a-glance overview table."""
    current_year = timezone.now().year
    years = list(range(MIN_YEAR, current_year + 1))

    metrics = (
        (
            NEW_CASES_LABEL,
            _per_year_counts(Case.objects.all(), "created_on", years),
        ),
        (
            # Users whose account was created that year and who have a case
            # (in any year, not necessarily the same one).
            NEW_USERS_WITH_CASES_LABEL,
            _per_year_counts(
                User.objects.filter(case_client__isnull=False),
                "date_joined",
                years,
                distinct=True,
            ),
        ),
        (
            STAFF_LETTERS_LABEL,
            _per_year_counts(
                Letter.objects.filter(created_by_is_staff=True), "created_on", years
            ),
        ),
        (
            STAFF_ATTACHMENTS_LABEL,
            _per_year_counts(
                Attachment.objects.filter(letter__created_by_is_staff=True),
                "letter__created_on",
                years,
            ),
        ),
        (
            COURT_CASES_LABEL,
            _per_year_counts(
                CourtCase.objects.all(), "record_general__created_on", years
            ),
        ),
        (
            COURT_SESSIONS_LABEL,
            _per_year_counts(CourtSession.objects.all(), "created", years),
        ),
        (
            EVENTS_LABEL,
            _per_year_counts(Event.objects.all(), "created_on", years),
        ),
    )

    columns = (
        [{"key": "metric", "label": _("Metric")}]
        + [{"key": f"y_{year}", "label": str(year)} for year in years]
        + [{"key": "total", "label": _("total")}]
    )
    rows = [
        {"metric": str(label), **counts, "total": sum(counts.values())}
        for label, counts in metrics
    ]

    return {
        "title": _("Summary report"),
        "description": (
            "Zestawienie najważniejszych liczb poradni w rozbiciu na "
            "kolejne lata – nowe sprawy, nowi użytkownicy ze sprawami, "
            "listy i załączniki zespołu, sprawy i rozprawy sądowe oraz "
            "wydarzenia."
        ),
        "columns": columns,
        "rows": rows,
    }


def courtcase_report():
    grouped = CourtCase.objects.values("court_id", "court__name").annotate(
        count=Count("id")
    )

    named_rows = []
    none_count = 0
    for entry in grouped:
        if entry["court_id"] is None:
            none_count += entry["count"]
        else:
            named_rows.append((entry["court__name"], entry["count"]))
    named_rows.sort(key=lambda item: item[0] or "")

    columns = [
        {"key": "court_name", "label": _("court")},
        {"key": "count", "label": _("count")},
    ]

    rows = [{"court_name": name, "count": count} for name, count in named_rows]
    if none_count:
        rows.append({"court_name": str(NONE_LABEL), "count": none_count})

    total = sum(count for _name, count in named_rows) + none_count
    rows.append({"court_name": str(TOTAL_LABEL), "count": total, "pinned": True})

    return {
        "title": _("Court cases report"),
        "description": "Liczba spraw sądowych prowadzonych w poszczególnych sądach.",
        "columns": columns,
        "rows": rows,
    }
