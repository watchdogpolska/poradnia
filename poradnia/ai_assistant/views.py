import hmac
import json
import logging
import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.utils.html import escape
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from poradnia.letters.models import Letter

from .models import (
    N8nArticlesSearchRequest,
    N8nCaseTagsRequest,
    N8nSimilarCasesRequest,
)

logger = logging.getLogger(__name__)

AI_ASSISTANT_USERNAME = getattr(settings, "AI_ASSISTANT_USERNAME", "AIAssistant")
AI_ASSISTANT_EMAIL = getattr(settings, "AI_ASSISTANT_EMAIL", "aiassistant@ai.assistant")


def _json_error(code, message, status):
    return JsonResponse(
        {"status": "error", "error": {"code": code, "message": message}},
        status=status,
    )


def _check_bearer_token(request, setting_name, log_label):
    configured = getattr(settings, setting_name, "")
    if not configured:
        logger.error("%s is not configured", setting_name)
        return _json_error("webhook_not_configured", "Token not configured.", 503)

    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        logger.warning(
            "%s: missing bearer token from %s",
            log_label,
            request.META.get("REMOTE_ADDR"),
        )
        return _json_error("unauthorized", "Missing bearer token.", 401)

    token = auth.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(token, configured):
        logger.warning(
            "%s: invalid bearer token from %s",
            log_label,
            request.META.get("REMOTE_ADDR"),
        )
        return _json_error("unauthorized", "Invalid bearer token.", 401)

    return None


def _check_token(request):
    return _check_bearer_token(
        request, "N8N_ARTICLES_SEARCH_CALLBACK_TOKEN", "Articles search callback"
    )


def _parse_payload(request, log_label="Articles search callback"):
    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        logger.warning("%s: invalid JSON body", log_label)
        return None, _json_error("invalid_json", "Invalid JSON.", 400)

    if not isinstance(data, dict):
        logger.warning("%s: payload is not a JSON object", log_label)
        return None, _json_error("invalid_payload", "Must be JSON object.", 400)

    return data, None


# The label can only end at the first "](", so nothing has to be retried on a
# line that fails to match. The URL part may still contain parentheses.
_MD_LABEL = r"\[(?:[^\]]|\](?!\())+\]"
_MD_URL_LINE_RE = re.compile(rf"^-\s+{_MD_LABEL}\((.+)\)\s*$")


def _extract_url(line):
    m = _MD_URL_LINE_RE.match(line)
    if m:
        return m.group(1)
    m = re.match(r"^-\s+\[(https?://[^\]]+)\]\s*$", line)
    if m:
        return m.group(1)
    m = re.match(r"^-\s+(https?://\S+)\s*$", line)
    if m:
        return m.group(1)
    return None


def _parse_field_line(line):
    if not line.startswith("**"):
        return None
    label, separator, value = line[2:].partition(":**")
    if not label or not separator:
        return None
    return label.strip(), value.strip()


def _build_article(url, lines):
    fields = []
    for line in lines:
        field = _parse_field_line(line)
        if field and field[1]:
            fields.append(field)
    return {"url": url, "fields": fields}


def _parse_articles(lines):
    segments = []
    current_url = None
    current_lines = []
    for line in lines:
        url = _extract_url(line)
        if url is not None:
            if current_url is not None:
                segments.append((current_url, current_lines))
            current_url = url
            current_lines = []
        elif current_url is not None:
            current_lines.append(line)
    if current_url is not None:
        segments.append((current_url, current_lines))
    return [_build_article(url, seg_lines) for url, seg_lines in segments]


def _render_article_li(art):
    parts = [
        "  <li>",
        (
            f'    <a href="{escape(art["url"])}" target="_blank" '
            + f'rel="noopener noreferrer">{escape(art["url"])}</a>'
        ),
    ]
    for label, value in art["fields"]:
        parts.append(f"    <br><strong>{escape(label)}:</strong> {escape(value)}")
    parts.append("  </li>")
    return parts


_ARTICLE_URL_LINE_RE = re.compile(
    rf"^-\s+(?:{_MD_LABEL}\(.+\)|\[https?://[^\]]+\]|https?://\S+)\s*$"
)
_LINKIFY_RE = re.compile(r"(\[[^\[\]]*\]\(https?://[^)\s\[]+\)|https?://\S+)")
_MD_LINK_RE = re.compile(r"^\[([^\[\]]*)\]\((https?://[^)]+)\)$")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


def _has_articles_format(lines):
    return any(_ARTICLE_URL_LINE_RE.match(line) for line in lines)


def _linkify_text(text):
    parts = _LINKIFY_RE.split(text)
    result = []
    for i, part in enumerate(parts):
        if i % 2 == 0:
            result.append(_BOLD_RE.sub(r"<strong>\1</strong>", escape(part)))
        else:
            md = _MD_LINK_RE.match(part)
            if md:
                label, url = md.group(1), md.group(2)
                escaped_url = escape(url)
                display = escape(label) if label else escaped_url
                result.append(
                    f'<a href="{escaped_url}" target="_blank" '
                    f'rel="noopener noreferrer">{display}</a>'
                )
            else:
                url = part.rstrip(".,;:!?)]}")
                tail = part[len(url) :]
                escaped_url = escape(url)
                result.append(
                    f'<a href="{escaped_url}" target="_blank" '
                    f'rel="noopener noreferrer">{escaped_url}</a>'
                )
                result.append(escape(tail))
    return "".join(result)


def _format_articles_html(response_text):
    """Convert n8n articles-search response to simple HTML for Letter.html."""
    stripped = (response_text or "").strip().replace("\\n", "\n")
    if not stripped:
        return ""

    non_empty = [ln.strip() for ln in stripped.splitlines() if ln.strip()]

    if _has_articles_format(non_empty):
        title = non_empty[0]
        articles = _parse_articles(non_empty[1:])
        parts = [f"<p><strong>ASYSTENT AI - {escape(title)}</strong></p>"]
        if articles:
            parts.append("<ul>")
            for art in articles:
                parts.extend(_render_article_li(art))
            parts.append("</ul>")
        return "\n".join(parts)

    parts = ["<p><strong>ASYSTENT AI:</strong></p>"]
    for line in non_empty:
        parts.append(f"<p>{_linkify_text(line)}</p>")
    return "\n".join(parts)


def _validate_phrase_matches(payload):
    """Validate the optional ``phrase_matches`` field.

    n8n has sent two shapes over time: a flat list of match objects, and the
    current ``{phrase: [match, ...]}`` grouping. Reject anything else so a
    malformed payload fails loudly here instead of surfacing as a broken
    admin export later. Returns an error message, or ``None`` if valid.
    """
    phrase_matches = payload.get("phrase_matches")
    if phrase_matches is None:
        return None

    if isinstance(phrase_matches, dict):
        matches_lists = phrase_matches.values()
    elif isinstance(phrase_matches, list):
        matches_lists = [phrase_matches]
    else:
        return "phrase_matches must be an object keyed by phrase or a list."

    for matches in matches_lists:
        if not isinstance(matches, list) or not all(
            isinstance(m, dict) for m in matches
        ):
            return "phrase_matches entries must be lists of objects."
    return None


def _mark_search_request_failed(search_request, message):
    search_request.status = "failed"
    search_request.response = message
    search_request.save(update_fields=["response", "status", "updated_at"])


def _create_articles_search_letter(search_request, response_text, response_html):
    request_id = search_request.request_id

    if not search_request.case:
        logger.debug(
            "Articles search %s: no case attached, skipping letter creation",
            request_id,
        )
        return
    if not response_text:
        logger.debug(
            "Articles search %s: empty response, skipping letter creation",
            request_id,
        )
        return

    bot = _get_or_create_ai_assistant()
    question_preview = (search_request.question or "")[:100]
    letter_name = (
        f"ASYSTENT AI: {question_preview}"
        if question_preview
        else "ASYSTENT AI: odpowiedź asystenta"
    )
    letter = Letter.objects.create(
        case=search_request.case,
        genre=Letter.GENRE.ai_message_staff,
        status=Letter.STATUS.staff,
        name=letter_name[:200],
        text=response_text,
        html=response_html,
        created_by=bot,
        created_by_is_staff=True,
    )
    search_request.letter = letter
    search_request.save(update_fields=["letter", "updated_at"])
    logger.info(
        "Created ai_message_staff letter for case %s (request_id=%s)",
        search_request.case_id,
        request_id,
    )


def _get_or_create_ai_assistant():
    User = get_user_model()
    bot, _ = User.objects.get_or_create(
        username=AI_ASSISTANT_USERNAME,
        defaults={"email": AI_ASSISTANT_EMAIL},
    )
    return bot


@method_decorator(csrf_exempt, name="dispatch")
class N8nArticlesSearchCallbackView(View):
    """Receive article-search results posted back by n8n.

    Accepts POST requests from n8n containing the outcome of an AI-assisted
    article search initiated via ``N8nArticlesSearchRequest``.  The view:

    1. Authenticates the caller with a bearer token (``_check_token``).
    2. Looks up the pending ``N8nArticlesSearchRequest`` by ``request_id``.
    3. On error, or on a malformed ``phrase_matches``: marks the request as
       *failed* and stores the error message. n8n does not retry this
       callback, so this is the request's final state rather than being
       left *pending* forever.
    4. On success: marks the request as *completed*, stores the plain-text
       response and the ``is_foi`` flag, then creates an
       ``ai_message_staff`` ``Letter`` on the associated case so advisors
       can see the answer inline in the case timeline.

    Expected JSON payload::

        {
            "request_id":     "<uuid>",
            "response":       "<plain-text answer>",   # optional on error
            "is_foi":         "<value>",               # optional
            "phrase_matches": {"<phrase>": [<match>, ...], ...},  # optional;
                                                        # a flat [<match>, ...]
                                                        # list is also accepted
            "error":          "<message>"              # present only on failure
        }

    Returns ``{"ok": true, "result": "completed"|"failed"}`` on success,
    or a JSON error object with an appropriate HTTP status code.
    """

    def post(self, request, *args, **kwargs):
        err = _check_token(request)
        if err:
            return err

        payload, err = _parse_payload(request)
        if err:
            return err

        request_id = payload.get("request_id")
        if not request_id:
            logger.warning("Articles search callback: missing request_id in payload")
            return _json_error("missing_field", "request_id is required.", 400)

        logger.debug("Articles search callback received for request_id=%s", request_id)

        try:
            search_request = N8nArticlesSearchRequest.objects.select_related(
                "case"
            ).get(request_id=request_id)
        except N8nArticlesSearchRequest.DoesNotExist:
            logger.warning(
                "Articles search callback: unknown request_id=%r", request_id
            )
            return _json_error("not_found", f"No request with id {request_id!r}.", 404)

        error = payload.get("error")

        with transaction.atomic():
            if error:
                _mark_search_request_failed(search_request, error)
                logger.warning(
                    "Articles search request %s failed: %s", request_id, error
                )
                return JsonResponse({"ok": True, "result": "failed"})

            phrase_matches_error = _validate_phrase_matches(payload)
            if phrase_matches_error:
                _mark_search_request_failed(search_request, phrase_matches_error)
                logger.warning(
                    "Articles search request %s failed: %s",
                    request_id,
                    phrase_matches_error,
                )
                return _json_error("invalid_field", phrase_matches_error, 400)

            response_text = payload.get("response", "")
            response_html = (
                _format_articles_html(response_text) if response_text else ""
            )
            is_foi = payload.get("is_foi", "")
            search_request.response = response_text
            search_request.is_foi = is_foi
            search_request.status = "completed"
            search_request.phrase_matches = payload.get("phrase_matches", None)
            search_request.save(
                update_fields=[
                    "response",
                    "is_foi",
                    "status",
                    "phrase_matches",
                    "updated_at",
                ]
            )
            logger.info(
                "Articles search %s completed (case=%s, is_foi=%r, response_len=%d)",
                request_id,
                search_request.case_id,
                is_foi,
                len(response_text),
            )

            _create_articles_search_letter(search_request, response_text, response_html)

        return JsonResponse({"ok": True, "result": "completed"})


def _check_case_tags_token(request):
    return _check_bearer_token(
        request, "N8N_CASE_TAGS_CALLBACK_TOKEN", "Case tags callback"
    )


def _validate_nonempty_string(payload, name):
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip():
        return _json_error("missing_field", f"{name} must be a non-empty string.", 400)
    return None


def _validate_fk_int(payload, name, model):
    value = payload.get(name)
    if not isinstance(value, int):
        return _json_error("missing_field", f"{name} must be an integer.", 400)
    if not model.objects.filter(pk=value).exists():
        return _json_error(
            "invalid_field", f"{model.__name__} {value} does not exist.", 400
        )
    return None


def _validate_int_list(payload, name, model):
    ids = payload.get(name)
    if not isinstance(ids, list) or not ids:
        return _json_error("missing_field", f"{name} must be a non-empty list.", 400)
    if not all(isinstance(i, int) for i in ids):
        return _json_error("missing_field", f"{name} must contain only integers.", 400)
    existing = set(model.objects.filter(pk__in=ids).values_list("pk", flat=True))
    missing = set(ids) - existing
    if missing:
        label = model.__name__ + "s"
        return _json_error(
            "invalid_field", f"{label} do not exist: {sorted(missing)}.", 400
        )
    return None


def _validate_case_tags_payload(payload):
    from poradnia.advicer.models import Area, InstitutionKind, Issue, PersonKind, Scope

    err = _validate_nonempty_string(payload, "subject")
    if err:
        return err

    err = _validate_nonempty_string(payload, "summary")
    if err:
        return err

    err = _validate_fk_int(payload, "institution_kind_id", InstitutionKind)
    if err:
        return err

    err = _validate_fk_int(payload, "person_kind_id", PersonKind)
    if err:
        return err

    err = _validate_jst_id(payload)
    if err:
        return err

    err = _validate_fk_int(payload, "scope_id", Scope)
    if err:
        return err

    err = _validate_int_list(payload, "issue_ids", Issue)
    if err:
        return err

    err = _validate_int_list(payload, "area_ids", Area)
    if err:
        return err

    return _validate_scope_check(payload)


def _validate_jst_id(payload):
    from poradnia.teryt.models import JST

    jst_id = payload.get("jst_id")
    if jst_id is None:
        return None
    if not isinstance(jst_id, str) or not re.fullmatch(r"\d{2,7}", jst_id):
        return _json_error(
            "invalid_field", "jst_id must be a string of 2–7 digits.", 400
        )
    if not JST.objects.filter(pk=jst_id).exists():
        return _json_error("invalid_field", f"JST {jst_id!r} does not exist.", 400)
    return None


def _validate_scope_check(payload):
    scope_check = payload.get("scope_check")
    if scope_check is not None and not isinstance(scope_check, dict):
        return _json_error("invalid_field", "scope_check must be a JSON object.", 400)
    return None


def _build_case_tags_data(payload):
    """Build the (ai_tags, response_data) pair from a validated payload.

    ai_tags is copied onto Advice.ai_assistant_tags; response_data is what's
    stored verbatim on tags_request.response and additionally carries the
    n8n scope_check reasoning, which isn't a case tag itself.
    """
    ai_tags = {
        "subject": payload["subject"],
        "summary": payload["summary"],
        "institution_kind": payload["institution_kind_id"],
        "person_kind": payload["person_kind_id"],
        "scope": payload["scope_id"],
        "issues": payload["issue_ids"],
        "area": payload["area_ids"],
    }
    jst_id = payload.get("jst_id")
    if jst_id is not None:
        ai_tags["jst"] = jst_id

    response_data = dict(ai_tags)
    scope_check = payload.get("scope_check")
    if scope_check is not None:
        response_data["scope_check"] = scope_check

    return ai_tags, response_data


def _upsert_advice_ai_tags(tags_request, ai_tags, request_id):
    if not tags_request.case:
        logger.debug(
            "Case tags %s: no case attached, skipping advice update", request_id
        )
        return

    from poradnia.advicer.models import Advice

    bot = _get_or_create_ai_assistant()
    advice, created = Advice.objects.get_or_create(
        case=tags_request.case,
        defaults={"advicer": bot, "created_by": bot},
    )
    advice.ai_assistant_tags = ai_tags
    advice.ai_tags_request = tags_request
    advice.save(update_fields=["ai_assistant_tags", "ai_tags_request"])
    logger.info(
        "%s ai_assistant_tags for case %s (request_id=%s)",
        "Created advice with" if created else "Updated",
        tags_request.case_id,
        request_id,
    )


@method_decorator(csrf_exempt, name="dispatch")
class N8nCaseTagsCallbackView(View):
    """Receive the AI-tagging result posted back by n8n after
    N8nCaseTagsRequest.send_tags_request().

    Authentication
    --------------
    Bearer token in the Authorization header, validated against
    ``N8N_CASE_TAGS_CALLBACK_TOKEN``.

    Request body (JSON)
    -------------------
    ``request_id``          - str, matches an existing N8nCaseTagsRequest.
    ``error``               - str (optional).  If present the request is marked
                              failed and no further processing occurs.
    ``subject``             - non-empty str.
    ``summary``             - non-empty str.
    ``institution_kind_id`` - int, must reference an existing InstitutionKind.
    ``person_kind_id``      - int, must reference an existing PersonKind.
    ``jst_id``              - str of 2-7 digits (optional), must reference an existing
                              JST if provided.
    ``scope_id``            - int, must reference an existing Scope.
    ``issue_ids``           - non-empty list[int], all must reference existing Issues.
    ``area_ids``            - non-empty list[int], all must reference existing Areas.
    ``scope_check``         - dict (optional).  n8n's scope-exclusion reasoning; stored
                              verbatim in ``tags_request.response`` but not copied onto
                              ``Advice.ai_assistant_tags``.

    On success the view upserts ``Advice.ai_assistant_tags`` on the advice
    linked to the request's case and marks the request as completed.  If no
    ``Advice`` exists for the case yet, one is created with the AI Assistant
    bot as both ``advicer`` and ``created_by``.
    """

    def post(self, request, *args, **kwargs):
        err = _check_case_tags_token(request)
        if err:
            return err

        payload, err = _parse_payload(request)
        if err:
            return err

        request_id = payload.get("request_id")
        if not request_id:
            logger.warning("Case tags callback: missing request_id in payload")
            return _json_error("missing_field", "request_id is required.", 400)

        logger.debug("Case tags callback received for request_id=%s", request_id)

        try:
            tags_request = N8nCaseTagsRequest.objects.select_related("case").get(
                request_id=request_id
            )
        except N8nCaseTagsRequest.DoesNotExist:
            logger.warning("Case tags callback: unknown request_id=%r", request_id)
            return _json_error("not_found", f"No request with id {request_id!r}.", 404)

        error = payload.get("error")

        with transaction.atomic():
            if error:
                tags_request.status = "failed"
                tags_request.response = error
                tags_request.save(update_fields=["response", "status", "updated_at"])
                logger.warning("Case tags request %s failed: %s", request_id, error)
                return JsonResponse({"ok": True, "result": "failed"})

            err = _validate_case_tags_payload(payload)
            if err:
                return err

            ai_tags, response_data = _build_case_tags_data(payload)

            tags_request.response = json.dumps(
                response_data, ensure_ascii=False, indent=2
            )
            tags_request.status = "completed"
            tags_request.save(update_fields=["response", "status", "updated_at"])

            logger.info(
                "Case tags %s completed (case=%s)",
                request_id,
                tags_request.case_id,
            )

            _upsert_advice_ai_tags(tags_request, ai_tags, request_id)

        return JsonResponse({"ok": True, "result": "completed"})


SIMILAR_CASES_MAX_ENTRIES = 3
SIMILAR_CASES_LETTER_NAME = "ASYSTENT AI: podobne zamknięte sprawy"


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_similar_cases_payload(payload):
    """Return an error message for a malformed callback payload, or None."""
    entries = payload.get("similar_cases")
    if not isinstance(entries, list):
        return "similar_cases must be a list."
    if len(entries) > SIMILAR_CASES_MAX_ENTRIES:
        return f"similar_cases must have at most {SIMILAR_CASES_MAX_ENTRIES} entries."
    for entry in entries:
        if not isinstance(entry, dict):
            return "similar_cases entries must be objects."
        if not _is_int(entry.get("case_id")):
            return "similar_cases case_id must be an integer."
        score = entry.get("score")
        if not isinstance(score, int | float) or isinstance(score, bool):
            return "similar_cases score must be a number."
        if not isinstance(entry.get("reason"), str):
            return "similar_cases reason must be a string."
    for name in ("candidates", "problems"):
        value = payload.get(name)
        if value is not None and not isinstance(value, list):
            return f"{name} must be a list."
    return None


def _recheck_similar_cases(similar_request, entries):
    """Keep the entries that are still valid matches, in n8n's order.

    Drops cases that no longer exist, are no longer eligible (e.g. reopened
    since indexing), are the requesting case, or were re-tagged so that their
    institution kind or scope flag set no longer equals the request's.
    """
    from poradnia.cases.models import Case

    scope = similar_request.scope
    if not entries or scope is None or similar_request.institution_kind_id is None:
        return [], {}

    ids = [entry["case_id"] for entry in entries]
    cases = (
        Case.objects.eligible_for_similar_cases()
        .filter(
            pk__in=ids,
            advice__institution_kind_id=similar_request.institution_kind_id,
            advice__scope__is_dip=scope.is_dip,
            advice__scope__is_local_government=scope.is_local_government,
            advice__scope__is_slapp=scope.is_slapp,
        )
        .exclude(pk=similar_request.case_id)
        .select_related("advice__advicer", "advice__institution_kind")
    )
    cases_by_id = {case.pk: case for case in cases}
    requesting_client_id = (
        similar_request.case.client_id if similar_request.case_id else None
    )

    kept = []
    seen = set()
    for entry in entries:
        case = cases_by_id.get(entry["case_id"])
        if case is None or case.pk in seen:
            continue
        seen.add(case.pk)
        kept.append(
            {
                "case_id": case.pk,
                "score": entry["score"],
                "reason": entry["reason"],
                "same_client": case.client_id == requesting_client_id,
            }
        )
    return kept, cases_by_id


def _similar_case_advisor(case):
    advicer = case.advice.advicer
    if advicer and advicer.username != AI_ASSISTANT_USERNAME:
        return advicer
    permission = (
        case.caseuserobjectpermission_set.filter(user__is_staff=True)
        .select_related("user")
        .order_by("user__nicename", "user_id")
        .first()
    )
    return permission.user if permission else None


def _enrich_similar_cases(entries, cases_by_id):
    """Add the presentation fields, computed at render time."""
    enriched = []
    for entry in entries:
        case = cases_by_id[entry["case_id"]]
        advisor = _similar_case_advisor(case)
        enriched.append(
            {
                **entry,
                "name": case.name,
                "url": case.get_absolute_url(),
                "closed_at": (
                    case.status_changed.date().isoformat()
                    if case.status_changed
                    else ""
                ),
                "advisor": advisor.get_nicename() if advisor else "",
                "institution_kind": case.advice.institution_kind.name,
            }
        )
    return enriched


def _similar_cases_summary(similar_request):
    """Return the plain-text (header, nothing-found message) of the letter.

    Names the filters the search used; a filter that came from the AI
    tagging suggestion rather than the staff-set Advice says so.
    """

    def filter_label(nominative, genitive, obj, source):
        suffix = (
            " z sugestii AI" if source == N8nSimilarCasesRequest.SOURCE_AI_TAGS else ""
        )
        name = obj.name if obj is not None else "nieznany"
        return f"{nominative}{suffix}: {name}", f"{genitive}{suffix}: {name}"

    kind, kind_genitive = filter_label(
        "rodzaj instytucji",
        "rodzaju instytucji",
        similar_request.institution_kind,
        similar_request.institution_kind_source,
    )
    scope, scope_genitive = filter_label(
        "zakres", "zakresu", similar_request.scope, similar_request.scope_source
    )
    header = f"ASYSTENT AI - Podobne zamknięte sprawy ({kind}; {scope})"
    not_found = (
        "Nie znaleziono podobnych zamkniętych spraw dla"
        f" {kind_genitive} i {scope_genitive}."
    )
    return header, not_found


def _similar_case_lines(entry):
    lines = [
        f"Zamknięta: {entry['closed_at']} · Doradca: {entry['advisor']}",
        f"Dlaczego podobna: {entry['reason']}",
    ]
    if entry["same_client"]:
        lines.append("Uwaga: ten sam klient")
    return lines


SIMILARITY_CONDITIONS_TITLE = "Warunki podobieństwa"
SIMILARITY_CONDITION_FIELDS = (
    ("stage", "Etap"),
    ("problem", "Problem"),
    ("client_goal", "Cel klienta"),
)


def _similarity_conditions(problems):
    """Return the problems n8n extracted as ``[[(label, value), ...], ...]``.

    ``problems`` comes from n8n without validation of its items, so non-dict
    items and empty values are skipped.
    """
    conditions = []
    for problem in problems or []:
        if not isinstance(problem, dict):
            continue
        fields = [
            (label, str(problem[key]))
            for key, label in SIMILARITY_CONDITION_FIELDS
            if problem.get(key) not in (None, "")
        ]
        if fields:
            conditions.append(fields)
    return conditions


def _format_similar_cases_text(entries, similar_request, problems=None):
    header, not_found = _similar_cases_summary(similar_request)
    parts = [header]
    if not entries:
        parts.append(not_found)
    for entry in entries:
        lines = [f"- #{entry['case_id']} – {entry['name']} ({entry['url']})"]
        lines.extend(f"  {line}" for line in _similar_case_lines(entry))
        parts.append("\n".join(lines))
    conditions = _similarity_conditions(problems)
    if conditions:
        parts.append(SIMILARITY_CONDITIONS_TITLE)
        for number, fields in enumerate(conditions, start=1):
            lines = [f"Warunek {number}:"]
            lines.extend(f"- {label}: {value}" for label, value in fields)
            parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _format_similar_cases_html(entries, similar_request, problems=None):
    """Render the similar-cases letter HTML from data; every value escaped."""
    header, not_found = _similar_cases_summary(similar_request)
    parts = [f"<p><strong>{escape(header)}</strong></p>"]
    if not entries:
        parts.append(f"<p>{escape(not_found)}</p>")
    else:
        parts.extend(_similar_cases_list_html(entries))
    parts.extend(_similarity_conditions_html(problems))
    return "\n".join(parts)


def _similarity_conditions_html(problems):
    conditions = _similarity_conditions(problems)
    if not conditions:
        return []
    parts = [f"<p><strong>{escape(SIMILARITY_CONDITIONS_TITLE)}</strong></p>"]
    for number, fields in enumerate(conditions, start=1):
        parts.append(f"<p>Warunek {number}:</p>")
        parts.append("<ul>")
        parts.extend(
            f"  <li><strong>{escape(label)}:</strong> {escape(value)}</li>"
            for label, value in fields
        )
        parts.append("</ul>")
    return parts


def _similar_cases_list_html(entries):
    parts = ["<ul>"]
    for entry in entries:
        parts.append("  <li>")
        parts.append(
            f'    <a href="{escape(entry["url"])}">'
            f"#{escape(entry['case_id'])} – {escape(entry['name'])}</a>"
        )
        parts.append(
            f"    <br><strong>Zamknięta:</strong> {escape(entry['closed_at'])}"
            f" · <strong>Doradca:</strong> {escape(entry['advisor'])}"
        )
        parts.append(
            f"    <br><strong>Dlaczego podobna:</strong> {escape(entry['reason'])}"
        )
        if entry["same_client"]:
            parts.append("    <br><strong>Uwaga:</strong> ten sam klient")
        parts.append("  </li>")
    parts.append("</ul>")
    return parts


def _create_similar_cases_letter(similar_request, response_text, response_html):
    if not similar_request.case:
        logger.debug(
            "Similar cases %s: no case attached, skipping letter creation",
            similar_request.request_id,
        )
        return

    letter = Letter.objects.create(
        case=similar_request.case,
        genre=Letter.GENRE.ai_message_staff,
        status=Letter.STATUS.staff,
        name=SIMILAR_CASES_LETTER_NAME,
        text=response_text,
        html=response_html,
        created_by=_get_or_create_ai_assistant(),
        created_by_is_staff=True,
    )
    similar_request.letter = letter
    similar_request.save(update_fields=["letter", "updated_at"])
    logger.info(
        "Created similar cases ai_message_staff letter for case %s (request_id=%s)",
        similar_request.case_id,
        similar_request.request_id,
    )


@method_decorator(csrf_exempt, name="dispatch")
class N8nSimilarCasesCallbackView(View):
    """Receive the similar-closed-cases result posted back by n8n after
    N8nSimilarCasesRequest.send_request().

    Bearer token: ``N8N_SIMILAR_CASES_CALLBACK_TOKEN``.

    Expected JSON payload::

        {
            "request_id":     "<id>",
            "similar_cases":  [{"case_id": 1, "score": 0.7, "reason": "..."}],
                                               # 0-3 entries, already ranked
            "problems":       [...],           # optional
            "candidates":     [...],           # optional, stored as-is
            "judge_fallback": false,           # optional
            "error":          null             # a string on failure
        }

    The entries are re-checked against the current eligibility and the
    request's filters, keeping n8n's order, and a staff-only letter is always
    created on the requesting case, including when no entry is left.

    Returns ``{"ok": true, "result": "completed"|"failed"}`` on success,
    or a JSON error object with an appropriate HTTP status code.
    """

    log_label = "Similar cases callback"

    def post(self, request, *args, **kwargs):
        err = _check_bearer_token(
            request, "N8N_SIMILAR_CASES_CALLBACK_TOKEN", self.log_label
        )
        if err:
            return err

        payload, err = _parse_payload(request, self.log_label)
        if err:
            return err

        request_id = payload.get("request_id")
        if not request_id:
            logger.warning("%s: missing request_id in payload", self.log_label)
            return _json_error("missing_field", "request_id is required.", 400)

        try:
            similar_request = N8nSimilarCasesRequest.objects.select_related(
                "case", "institution_kind", "scope"
            ).get(request_id=request_id)
        except N8nSimilarCasesRequest.DoesNotExist:
            logger.warning("%s: unknown request_id=%r", self.log_label, request_id)
            return _json_error("not_found", f"No request with id {request_id!r}.", 404)

        error = payload.get("error")

        with transaction.atomic():
            if error:
                _mark_search_request_failed(similar_request, error)
                logger.warning("Similar cases request %s failed: %s", request_id, error)
                return JsonResponse({"ok": True, "result": "failed"})

            validation_error = _validate_similar_cases_payload(payload)
            if validation_error:
                _mark_search_request_failed(similar_request, validation_error)
                logger.warning(
                    "Similar cases request %s failed: %s",
                    request_id,
                    validation_error,
                )
                return _json_error("invalid_field", validation_error, 400)

            kept, cases_by_id = _recheck_similar_cases(
                similar_request, payload["similar_cases"]
            )
            entries = _enrich_similar_cases(kept, cases_by_id)
            problems = payload.get("problems")
            response_text = _format_similar_cases_text(
                entries, similar_request, problems
            )
            response_html = _format_similar_cases_html(
                entries, similar_request, problems
            )

            similar_request.similar_cases = kept
            similar_request.candidates = {
                "problems": payload.get("problems"),
                "candidates": payload.get("candidates"),
                "judge_fallback": payload.get("judge_fallback"),
            }
            similar_request.response = response_text
            similar_request.status = "completed"
            similar_request.save(
                update_fields=[
                    "similar_cases",
                    "candidates",
                    "response",
                    "status",
                    "updated_at",
                ]
            )
            logger.info(
                "Similar cases %s completed (case=%s, received=%d, kept=%d)",
                request_id,
                similar_request.case_id,
                len(payload["similar_cases"]),
                len(kept),
            )

            _create_similar_cases_letter(similar_request, response_text, response_html)

        return JsonResponse({"ok": True, "result": "completed"})
