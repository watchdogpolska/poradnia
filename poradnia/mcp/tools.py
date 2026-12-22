"""
What a client can do with their own cases on the website, as MCP tools.

Every tool goes through the querysets, permission checks and forms of the
website. A tool must not show or allow more than the matching page does.
"""

import re
from dataclasses import dataclass
from datetime import timedelta

import html2text
import mistune
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Prefetch
from django.db.models.functions import Length
from django.utils import timezone, translation
from django.utils.datastructures import MultiValueDict

from poradnia.cases.models import Case
from poradnia.judgements.models import Court, CourtCase
from poradnia.judgements.views import CourtCaseForm
from poradnia.letters.forms import AddLetterForm, NewCaseForm
from poradnia.letters.models import Attachment, Letter
from poradnia.letters.utils import sanitize_html
from poradnia.mcp import files, scopes
from poradnia.mcp.models import PendingUpload
from poradnia.records.models import Record
from poradnia.utils.constants import NAME_MAX_LENGTH

PREVIEW_LENGTH = 3000
CHUNK_LENGTH = 20000
MAX_LETTER_LENGTH = 100000
# A client that lost the response repeats the call. The team should not get the
# same letter twice.
DUPLICATE_WINDOW = timedelta(minutes=10)

TOOLS = {}


class ToolError(Exception):
    """A problem the assistant can explain to the user or correct."""

    outcome = "refused"


class AccessError(ToolError):
    outcome = "denied"


class LimitError(ToolError):
    outcome = "limited"


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    scope: str
    schema: dict
    handler: callable
    rate: str | None

    @property
    def is_write(self):
        return self.scope == scopes.WRITE

    def as_dict(self):
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": not self.is_write,
                "destructiveHint": False,
                "idempotentHint": not self.is_write,
                "openWorldHint": False,
            },
        }


def tool(title, scope, properties, required=(), rate=None):
    def decorator(func):
        schema = {
            "type": "object",
            "properties": properties,
            "additionalProperties": False,
        }
        if required:
            schema["required"] = list(required)
        TOOLS[func.__name__] = Tool(
            name=func.__name__,
            title=title,
            description=" ".join(func.__doc__.split()),
            scope=scope,
            schema=schema,
            handler=func,
            rate=rate or ("mcp_write" if scope == scopes.WRITE else None),
        )
        return func

    return decorator


def _id(description):
    return {"type": "integer", "minimum": 1, "description": description}


def _limit(default, maximum):
    return {
        "type": "integer",
        "minimum": 1,
        "maximum": maximum,
        "default": default,
        "description": "Maximum number of items to return.",
    }


OFFSET = {
    "type": "integer",
    "minimum": 0,
    "default": 0,
    "description": "Number of items to skip.",
}
TEXT_OFFSET = {
    "type": "integer",
    "minimum": 0,
    "default": 0,
    "description": "Character to start from; use next_offset of the previous part.",
}
CASE_ID = _id("Case number.")
BLOCK_END_RE = re.compile(r"(</(?:p|h[1-6]|ul|ol|blockquote|table)>)\n")
# The database keeps digits. The names are the ones used in the code.
CASE_STATUSES = {
    getattr(Case.STATUS, name): name
    for name in ("free", "moderated", "assigned", "closed")
}
MARKDOWN_HINT = (
    "Headings, bold, italics, lists, quotes and links are shown formatted. "
    "Leave an empty line between paragraphs."
)
FILES = {
    "attachments": {
        "type": "array",
        "maxItems": files.MAX_FILES,
        "default": [],
        "description": (
            "Files inside the call, of any type, 10 MB in total. Only for "
            "programs that can encode a file themselves. Otherwise use "
            "create_upload_link. Can be combined with upload_ids; each of the "
            f"two lists may have {files.MAX_FILES} files."
        ),
        "items": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "minLength": 1, "maxLength": 255},
                "content_base64": {"type": "string", "minLength": 1},
            },
            "required": ["filename", "content_base64"],
            "additionalProperties": False,
        },
    },
    "upload_ids": {
        "type": "array",
        "maxItems": files.MAX_FILES,
        "default": [],
        "description": "Files sent before with create_upload_link.",
        "items": _id("Upload id."),
    },
}


def _date(value):
    return timezone.localtime(value).isoformat(timespec="seconds") if value else None


def _get_case(user, case_id):
    case = Case.objects.for_user(user).filter(pk=case_id).first()
    if case is None:
        raise AccessError("There is no such case, or the user has no access to it.")
    return case


def _get_case_to_write(user, case_id):
    case = _get_case(user, case_id)
    try:
        case.perm_check(user, "can_add_record")
    except PermissionDenied:
        raise AccessError("The user can read this case but may not add to it.")
    return case


def _case_dict(request, case):
    return {
        "id": case.pk,
        "subject": case.name,
        "status": CASE_STATUSES[case.status],
        "created_on": _date(case.created_on),
        "last_letter_from_team_on": _date(case.last_send),
        "last_letter_from_client_on": _date(case.last_received),
        "url": request.build_absolute_uri(case.get_absolute_url()),
    }


def _letter_text(letter):
    """The text of what the website displays for this letter."""
    if letter.is_html():
        converter = html2text.HTML2Text(bodywidth=0)
        converter.ignore_images = True
        return converter.handle(sanitize_html(letter.html)).strip()
    return "\n\n".join(part for part in (letter.text, letter.signature) if part)


def _file_size(attachment):
    try:
        return attachment.attachment.size
    except OSError:  # the file is missing on the disk
        return None


def _attachment_dict(request, attachment):
    return {
        "id": attachment.pk,
        "filename": attachment.filename,
        "size": _file_size(attachment),
        "has_text": bool(attachment.text_length),
        "download_url": request.build_absolute_uri(attachment.get_absolute_url()),
    }


def _letter_dict(request, letter):
    return {
        "type": "letter",
        "id": letter.pk,
        "created_on": _date(letter.created_on),
        "author": letter.created_by.get_nicename(),
        "from_team": letter.created_by_is_staff,
        "subject": letter.name,
        "attachments": [
            _attachment_dict(request, attachment)
            for attachment in letter.attachment_set.all()
        ],
    }


def _event_dict(event):
    return {
        "type": "event",
        "id": event.pk,
        "case_id": event.case_id,
        "time": _date(event.time),
        "text": event.text,
        "deadline": event.deadline,
        "completed": event.completed,
    }


def _chunk(text, offset):
    end = offset + CHUNK_LENGTH
    return {
        "text": text[offset:end],
        "total_length": len(text),
        "next_offset": end if end < len(text) else None,
    }


def _attachments():
    # The extracted text can be long and is not needed to list the files.
    return Prefetch(
        "attachment_set",
        queryset=Attachment.objects.defer(
            "text_content", "text_content_update_result"
        ).annotate(text_length=Length("text_content")),
    )


# Form fields that have another name in the arguments of the tools.
ARGUMENT_NAMES = {"court": "court_id", "html": "text", "name": "subject"}


def _form_error(form):
    # The forms speak the user's language, the other errors here are in English.
    with translation.override("en"):
        return ToolError(
            " ".join(
                (
                    " ".join(errors)
                    if field == "__all__"
                    else f"'{ARGUMENT_NAMES.get(field, field)}': {' '.join(errors)}"
                )
                for field, errors in form.errors.items()
            )
        )


def _markdown_to_html(text):
    """
    The website has an editor for letters that saves HTML. HTML in the text is
    escaped here, and a single line break is kept as in the editor.
    """
    html = mistune.create_markdown(hard_wrap=True, plugins=["table"])(text)
    # The letter also keeps a plain text copy made by dropping the tags, so the
    # empty lines between blocks have to be in the source.
    return BLOCK_END_RE.sub(r"\1\n\n", html).strip()


def _find_duplicate(user, inline, uploads, **lookup):
    """The letter that an earlier, identical call has already sent."""
    used = [upload for upload in uploads if upload.letter_id]
    if used:
        # The same files with another text are a mistake, not a repeated call.
        letters = {upload.letter_id for upload in uploads}
        letter = Letter.objects.filter(
            created_by=user, pk__in=letters - {None}, **lookup
        ).first()
        if len(letters) == 1 and letter:
            return letter
        numbers = ", ".join(str(upload.pk) for upload in used)
        raise ToolError(
            f"Nothing was sent: files {numbers} were already sent in another "
            "letter. Use create_upload_link to upload them again."
        )
    if uploads:
        return None
    letters = Letter.objects.filter(
        created_by=user, created_on__gte=timezone.now() - DUPLICATE_WINDOW, **lookup
    ).prefetch_related("attachment_set")
    sizes = sorted(file.size for file in inline)
    for letter in letters:
        if sorted(a.attachment.size for a in letter.attachment_set.all()) == sizes:
            return letter
    return None


def _send_once(request, attachments, upload_ids, lookup, save):
    """
    Save a letter with its files unless the same call has already done it.
    Return the letter and whether it is a repeated one.
    """
    try:
        inline = files.decode_inline(attachments)
        with transaction.atomic():
            uploads = files.get_uploads(request.user, upload_ids)
            duplicate = _find_duplicate(request.user, inline, uploads, **lookup)
            if duplicate:
                return duplicate, True
            letter = save([*inline, *files.open_uploads(uploads)])
            files.finish_uploads(uploads, letter)
    except files.FileError as error:
        raise ToolError(str(error))
    return letter, False


@tool(
    "List cases",
    scopes.READ,
    {
        "query": {
            "type": "string",
            "maxLength": NAME_MAX_LENGTH,
            "description": "Part of the case subject.",
        },
        "status": {
            "type": "string",
            "enum": ["all", "open", *CASE_STATUSES.values()],
            "default": "all",
            "description": (
                "free: nobody from the team has it yet. moderated: the team is "
                "looking at it, but no adviser is assigned. assigned: an adviser "
                "is assigned. open: any of these three."
            ),
        },
        "limit": _limit(25, 100),
        "offset": OFFSET,
    },
)
def list_cases(request, query, status, limit, offset):
    """List the user's cases, the most recently created first."""
    cases = Case.objects.for_user(request.user).order_by("-created_on", "-pk")
    if query:
        cases = cases.filter(name__icontains=query)
    if status == "open":
        cases = cases.exclude(status=Case.STATUS.closed)
    elif status != "all":
        cases = cases.filter(status=getattr(Case.STATUS, status))
    return {
        "total": cases.count(),
        "cases": [_case_dict(request, case) for case in cases[offset : offset + limit]],
    }


@tool(
    "Read a case",
    scopes.READ,
    {"case_id": CASE_ID, "limit": _limit(20, 50), "offset": OFFSET},
    required=["case_id"],
)
def get_case(request, case_id, limit, offset):
    """
    Read one case: its letters and events, the most recently added first. An
    event is placed by when it was added, not by its date. Long letters are cut
    and marked as truncated; read the rest with get_letter. Read an attachment
    with get_attachment_text if has_text is true, else use get_attachment_link: the
    text is extracted some time after sending and not from every file.
    court_cases has only the numbers given by the user, not by the team.
    """
    case = _get_case(request.user, case_id)
    records = (
        Record.objects.filter(case=case)
        .for_user(request.user)
        .select_related("event")
        .prefetch_related(
            Prefetch(
                "letter",
                queryset=Letter.objects.select_related("created_by").prefetch_related(
                    _attachments()
                ),
            )
        )
        .order_by("-created_on", "-id")
    )
    items = []
    for record in records[offset : offset + limit]:
        if record.event_id:
            items.append(_event_dict(record.event))
            continue
        text = _letter_text(record.letter)
        items.append(
            {
                **_letter_dict(request, record.letter),
                "text": text[:PREVIEW_LENGTH],
                "truncated": len(text) > PREVIEW_LENGTH,
            }
        )
    return {
        **_case_dict(request, case),
        "can_add_letters": request.user.has_perm("cases.can_add_record", case),
        # The website shows court cases only to the team, so leave out theirs.
        "court_cases": [
            {
                "id": court_case.pk,
                "signature": court_case.signature,
                "court": court_case.court and court_case.court.name,
            }
            for court_case in CourtCase.objects.filter(
                case=case, created_by=request.user
            )
            .select_related("court")
            .order_by("pk")
        ],
        "total_records": records.count(),
        "records": items,
    }


@tool(
    "Read a letter",
    scopes.READ,
    {"letter_id": _id("Letter id from get_case."), "offset": TEXT_OFFSET},
    required=["letter_id"],
)
def get_letter(request, letter_id, offset):
    """Read the full text of one letter, in parts if it is long."""
    letter = (
        Letter.objects.for_user(request.user)
        .select_related("created_by")
        .prefetch_related(_attachments())
        .filter(pk=letter_id)
        .first()
    )
    if letter is None:
        raise AccessError("There is no such letter, or the user has no access to it.")
    return {
        **_letter_dict(request, letter),
        "case_id": letter.case_id,
        **_chunk(_letter_text(letter), offset),
    }


@tool(
    "Read the text of an attachment",
    scopes.READ,
    {"attachment_id": _id("Attachment id from get_case."), "offset": TEXT_OFFSET},
    required=["attachment_id"],
)
def get_attachment_text(request, attachment_id, offset):
    """
    Read the text extracted from an attachment, in parts if it is long. The text
    was read by a machine and may contain mistakes.
    """
    attachment = (
        Attachment.objects.for_user(request.user).filter(pk=attachment_id).first()
    )
    if attachment is None:
        raise AccessError(
            "There is no such attachment, or the user has no access to it."
        )
    if not attachment.text_content:
        raise ToolError(
            "No text was extracted from this file. Get the original with "
            "get_attachment_link."
        )
    return {
        "id": attachment.pk,
        "filename": attachment.filename,
        **_chunk(attachment.text_content, offset),
    }


@tool(
    "Get a link to an attachment",
    scopes.READ,
    {"attachment_id": _id("Attachment id from get_case.")},
    required=["attachment_id"],
)
def get_attachment_link(request, attachment_id):
    """
    Get a link to download the original file, for example a scan without text. It
    works for 15 minutes without signing in, so do not show it to anyone else.
    """
    attachment = (
        Attachment.objects.for_user(request.user).filter(pk=attachment_id).first()
    )
    if attachment is None:
        raise AccessError(
            "There is no such attachment, or the user has no access to it."
        )
    return {
        "id": attachment.pk,
        "filename": attachment.filename,
        "url": files.create_download_url(request, attachment),
        "expires_in": files.LINK_MAX_AGE,
    }


@tool(
    "List dates and deadlines",
    scopes.READ,
    {
        "case_id": CASE_ID,
        "include_past": {
            "type": "boolean",
            "default": False,
            "description": "Also return events that have already taken place.",
        },
        "limit": _limit(50, 100),
        "offset": OFFSET,
    },
)
def list_events(request, case_id, include_past, limit, offset):
    """
    List events, such as deadlines and court sessions, that the team shared with
    the user, in one case or in all of them. The earliest date comes first, so
    with include_past the oldest events come before the nearest deadlines. Without
    it missed deadlines are left out too, even if they are not completed.
    """
    records = Record.objects.for_user(request.user).filter(event__isnull=False)
    if case_id is not None:
        records = records.filter(case=_get_case(request.user, case_id))
    if not include_past:
        records = records.filter(event__time__gte=timezone.now())
    records = records.select_related("event").order_by("event__time", "id")
    return {
        "total": records.count(),
        "events": [
            _event_dict(record.event) for record in records[offset : offset + limit]
        ],
    }


@tool(
    "Find a court",
    scopes.READ,
    {
        "query": {
            "type": "string",
            "maxLength": 250,
            "description": "Part of the court name, for example the city.",
        },
        "limit": _limit(50, 100),
        "offset": OFFSET,
    },
)
def list_courts(request, query, limit, offset):
    """List the courts that can be used with add_court_case."""
    courts = Court.objects.filter(active=True).order_by("name", "pk")
    if query:
        courts = courts.filter(name__icontains=query)
    return {
        "total": courts.count(),
        "courts": list(courts.values("id", "name")[offset : offset + limit]),
    }


@tool(
    "Prepare a file upload",
    scopes.WRITE,
    {
        "filename": {
            "type": "string",
            "minLength": 1,
            "maxLength": 255,
            "description": (
                "File name, with the extension if it has one. A path is cut to "
                "the name."
            ),
        }
    },
    required=["filename"],
    rate="mcp_upload",
)
def create_upload_link(request, filename):
    """
    Get a one-time link to upload a file of up to 50 MB from the user's disk, then
    pass its upload_id to create_case or add_letter within 2 hours. Nothing is
    sent to the team before that. The link works for 15 minutes. Send the raw file
    with PUT and any Content-Type, for example: curl -T file URL
    """
    try:
        name = files.clean_filename(filename)
    except files.FileError as error:
        raise ToolError(str(error))
    upload = PendingUpload.objects.create(user=request.user, filename=name)
    return {
        "upload_id": upload.pk,
        "filename": upload.filename,
        "url": files.create_upload_url(request, upload),
        "method": "PUT",
        "max_size": files.MAX_UPLOAD_SIZE,
        "expires_in": files.LINK_MAX_AGE,
    }


@tool(
    "Report a new case",
    scopes.WRITE,
    {
        "subject": {
            "type": "string",
            "minLength": 1,
            "maxLength": NAME_MAX_LENGTH,
            "description": (
                "Title of the case, shown in the case list and in e-mails. Name "
                "of the institution and two or three words, no formatting."
            ),
        },
        "text": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_LETTER_LENGTH,
            "description": "Description of the case, in Markdown. " + MARKDOWN_HINT,
        },
        **FILES,
    },
    required=["subject", "text"],
)
def create_case(request, subject, text, attachments, upload_ids):
    """
    Report a new case to the legal team. This sends the text to real people, so
    show the exact subject, text and file names to the user and call this only
    after they agree.
    """
    user = request.user
    form = NewCaseForm({"name": subject, "text": text}, user=user)
    # The captcha keeps out anonymous robots. This user has signed in.
    form.fields.pop("turnstile", None)
    if not form.is_valid():
        raise _form_error(form)
    data = form.cleaned_data

    def save(uploaded):
        letter = form.save()
        letter.save_attachments(files=uploaded)
        letter.enqueue_new_case_pipeline()
        return letter

    lookup = {"name": data["name"], "text": data["text"], "case__created_by": user}
    letter, repeated = _send_once(request, attachments, upload_ids, lookup, save)
    case = letter.case
    if repeated:
        return {**_case_dict(request, case), "already_reported": True}
    letter.client.notify(
        actor=user, verb="registered", target=case, from_email=case.get_email()
    )
    return {**_case_dict(request, case), "already_reported": False}


@tool(
    "Send a letter in a case",
    scopes.WRITE,
    {
        "case_id": CASE_ID,
        "text": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_LETTER_LENGTH,
            "description": "The letter, in Markdown. " + MARKDOWN_HINT,
        },
        "subject": {
            "type": "string",
            "maxLength": NAME_MAX_LENGTH,
            "description": "Subject. By default a reply to the case subject.",
        },
        **FILES,
    },
    required=["case_id", "text"],
)
def add_letter(request, case_id, text, subject, attachments, upload_ids):
    """
    Send a letter to the legal team in an existing case. This sends the text to
    real people and cannot be undone, so show the exact text and file names to
    the user and call this only after they agree. A closed case is opened again.
    If can_add_letters in get_case is false, the user may only read the case.
    """
    user = request.user
    case = _get_case_to_write(user, case_id)
    html = _markdown_to_html(text)
    form_files = MultiValueDict()
    form = AddLetterForm(
        {"name": subject or f"Odp: {case}", "html": html},
        form_files,
        user=user,
        case=case,
    )
    if not form.is_valid():
        raise _form_error(form)

    def save(uploaded):
        form_files.setlist("file_field", uploaded)
        return form.save()

    lookup = {"case": case, "html": form.cleaned_data["html"]}
    letter, repeated = _send_once(request, attachments, upload_ids, lookup, save)
    if not repeated:
        letter.send_notification(actor=user, verb="created")
    return {
        "letter_id": letter.pk,
        "case_id": case.pk,
        "url": request.build_absolute_uri(letter.get_absolute_url()),
        "already_sent": repeated,
    }


@tool(
    "Add a court case number",
    scopes.WRITE,
    {
        "case_id": CASE_ID,
        "signature": {
            "type": "string",
            "minLength": 1,
            "maxLength": 50,
            "description": "Court case number, for example II SAB/Wa 12/26.",
        },
        "court_id": _id(
            "Court id from list_courts. Optional: leave it out if the court is "
            "not on the list."
        ),
    },
    required=["case_id", "signature"],
)
def add_court_case(request, case_id, signature, court_id):
    """
    Give the legal team the number of a court case connected with the user's
    case. Call this only after the user confirms the number. The numbers the user
    has already given are in court_cases of get_case.
    """
    case = _get_case_to_write(request.user, case_id)
    if CourtCase.objects.filter(
        case=case, created_by=request.user, signature=signature, court=court_id
    ).exists():
        return {"case_id": case.pk, "signature": signature, "already_added": True}
    form = CourtCaseForm(
        {"signature": signature, "court": court_id}, user=request.user, case=case
    )
    if not form.is_valid():
        raise _form_error(form)
    with transaction.atomic():
        form.save()
    return {
        "case_id": case.pk,
        "signature": form.instance.signature,
        "already_added": False,
    }
