from html import escape
from textwrap import indent

import yaml
from django.db.models import Prefetch
from django.http import HttpResponse
from django.urls import reverse
from django.utils.timezone import localdate, localtime
from django.utils.translation import gettext as _

from poradnia.letters.models import Attachment

from .cases import MobileCaseDetailView


class MobileCaseExportView(MobileCaseDetailView):
    preview = False

    def get_court_signatures(self):
        return super().get_court_signatures().select_related("created_by")

    def get_prefetch_record_related(self):
        attachments = (
            Attachment.objects.for_user(self.request.user)
            .only("id", "letter_id", "attachment", "text_content")
            .distinct()
        )
        return [Prefetch("letter__attachment_set", queryset=attachments)]

    def render_to_response(self, context, **response_kwargs):
        mime_type = "text/plain" if self.preview else "text/markdown"
        disposition = "inline" if self.preview else "attachment"
        response = HttpResponse(
            self.render_markdown(context), content_type=f"{mime_type}; charset=utf-8"
        )
        filename = _("case-%(pk)s.md") % {"pk": self.object.pk}
        response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response

    def render_markdown(self, context):
        case = self.object
        title = escape(" ".join(case.name.split()))
        parts = ["# " + _("Case #%(pk)s") % {"pk": case.pk} + f" — {title}"]
        signatures = context["court_signatures"]
        if signatures:
            parts.append("## " + _("Court case numbers"))
            for entry in signatures:
                details = (
                    f"{entry.signature} · {entry.court}"
                    if entry.court
                    else entry.signature
                )
                parts.append(indent(details, "    "))
        for record in context["record_list"]:
            if record.letter_id:
                letter = record.letter
                author = escape(letter.created_by.get_nicename())
                parts.append(f"## {author} — {localdate(letter.created_on):%Y-%m-%d}")
                parts.append(indent(letter.text or "", "    "))
                if letter.attachment_set.all():
                    filenames = "\n".join(
                        attachment.filename
                        for attachment in letter.attachment_set.all()
                    )
                    parts.append(
                        _("Case attachments:") + "\n\n" + indent(filenames, "    ")
                    )
            elif record.event_id:
                event = record.event
                label = _("Case deadline") if event.deadline else _("Case event")
                parts.append(f"## {label} — {localdate(event.time):%Y-%m-%d}")
                parts.append(indent(event.text or "", "    "))
        frontmatter = yaml.safe_dump(
            self.get_frontmatter(context), allow_unicode=True, sort_keys=False
        )
        return f"---\n{frontmatter}---\n\n" + "\n\n".join(parts) + "\n"

    def get_frontmatter(self, context):
        case = self.object
        is_staff = self.request.user.is_staff
        deadline = case.deadline
        team = case.caseuserobjectpermission_set.filter(user__is_staff=True)
        team = team.select_related("user").order_by("user_id")
        people = {entry.user_id: entry.user.get_nicename() for entry in team}
        records = []
        for record in context["record_list"]:
            if record.letter_id:
                records.append(self.serialize_letter(record.letter))
            elif record.event_id:
                records.append(self.serialize_event(record.event))

        data = {
            "case_id": case.pk,
            "title": case.name,
            "url": self.request.build_absolute_uri(
                reverse("mobile:case", kwargs={"pk": case.pk})
            ),
            "status": case.status,
            "status_label": str(case.status_display()),
            "client": case.client.get_nicename(),
            "created_by": case.created_by.get_nicename(),
            "created_at": timestamp(case.created_on),
            "status_changed_at": timestamp(case.status_changed),
            "last_response_at": timestamp(case.last_send),
            "deadline": (
                self.serialize_event(deadline)
                if deadline and (is_staff or deadline.public)
                else None
            ),
            "team": list(people.values()),
            "court_signatures": [
                {
                    "id": entry.pk,
                    "signature": entry.signature,
                    "court": entry.court.name if entry.court else None,
                    "added_by": entry.created_by.get_nicename(),
                }
                for entry in context["court_signatures"]
            ],
            "records": records,
        }
        if is_staff:
            data.update(
                handled=case.handled,
                has_project=case.has_project,
                updated_at=timestamp(case.modified_on),
                last_activity_at=timestamp(case.last_action),
                last_message_received_at=timestamp(case.last_received),
            )
        return data

    def serialize_letter(self, letter):
        return {
            "type": "message",
            "id": letter.pk,
            "subject": letter.name,
            "author": letter.created_by.get_nicename(),
            "from_team": letter.created_by_is_staff,
            "kind": letter.genre,
            "status": letter.status,
            "created_at": timestamp(letter.created_on),
            "updated_at": timestamp(letter.modified_on),
            "text": letter.text,
            # PyYAML needs a plain str rather than Django's SafeString.
            "html": str.__str__(letter.sanitized_html()) if letter.html else None,
            "signature": letter.signature,
            "attachments": [
                {
                    "id": attachment.pk,
                    "name": attachment.filename,
                    "url": self.request.build_absolute_uri(
                        attachment.get_absolute_url()
                    ),
                    "extracted_text": attachment.text_content,
                }
                for attachment in letter.attachment_set.all()
            ],
        }

    def serialize_event(self, event):
        data = {
            "type": "event",
            "id": event.pk,
            "starts_at": timestamp(event.time),
            "created_at": timestamp(event.created_on),
            "author": event.created_by.get_nicename(),
            "is_deadline": event.deadline,
            "text": event.text,
        }
        if self.request.user.is_staff:
            data.update(public=event.public, completed=event.completed)
        return data


def timestamp(value):
    return localtime(value).isoformat() if value is not None else None
