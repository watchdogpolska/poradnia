import datetime
import email.utils
import hmac
import json
import logging
import mimetypes
import os

import django_filters
from ajax_datatable import AjaxDatatableView
from crispy_forms.layout import HTML
from django.conf import settings
from django.contrib import messages
from django.contrib.admin.models import ADDITION, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.core.files.base import File
from django.forms.models import model_to_dict
from django.http import (
    FileResponse,
    Http404,
    HttpResponseBadRequest,
    HttpResponseRedirect,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, render
from django.template.defaultfilters import linebreaksbr
from django.urls import reverse
from django.utils import timezone
from django.utils._os import safe_join
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import CreateView, TemplateView, UpdateView
from django_filters.views import FilterView

from poradnia.cases.models import Case
from poradnia.letters.settings import LETTER_RECEIVE_SECRET
from poradnia.letters.utils import get_html_from_eml_file, sanitize_html
from poradnia.template_mail.delivery import set_requester_email
from poradnia.template_mail.utils import TemplateKey, TemplateMailManager
from poradnia.users.utils import PermissionMixin
from poradnia.utils.constants import NAME_MAX_LENGTH
from poradnia.utils.crispy_forms_helpers import CrispyFilterMixin, FormSetMixin
from poradnia.utils.view_mixins import (
    PrefetchRelatedMixin,
    SelectRelatedMixin,
    SetHeadlineMixin,
    UserFormKwargsMixin,
)

from ..forms import (
    AddLetterForm,
    AttachmentForm,
    AttachmentsFieldForm,
    LetterForm,
    NewCaseForm,
    SendLetterForm,
)
from ..models import Attachment, Letter

NEW_CASE_ANONYMOUS_TEXT = _(
    "Thank you for submitting your case. Please check your e-mail for "
    "further instructions on how to proceed."
)

logger = logging.getLogger(__name__)


class NewCaseCreateView(SetHeadlineMixin, UserFormKwargsMixin, CreateView):
    model = Letter
    form_class = NewCaseForm
    headline = _("Create a new case")
    template_name = "letters/form_new.html"
    prefix = "newcase"
    mobile_ui = False

    def get_confirmation_url(self):
        return reverse("mobile:submitted" if self.mobile_ui else "home")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["mobile_activation"] = self.mobile_ui
        return kwargs

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if self.mobile_ui:
            form.fields["name"].label = gettext("Case subject")
            limit = form.fields["name"].max_length
            form.fields["name"].help_text = ngettext(
                "Maximum %(limit)d character. For example, no reply to a request "
                "sent to a public office.",
                "Maximum %(limit)d characters. For example, no reply to a request "
                "sent to a public office.",
                limit,
            ) % {"limit": limit}
            form.fields["text"].label = gettext("Describe your case")
            form.fields["text"].widget.attrs["rows"] = 6
            if "email_registration" in form.fields:
                form.fields["email_registration"].help_text = gettext(
                    "We will email you instructions for returning to your case."
                )
        return form

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("attachments_form", AttachmentsFieldForm())
        if self.mobile_ui:
            context["attachments_form"].fields["file_field"].label = gettext(
                "Add attachments (optional)"
            )
        # NewCaseForm's own crispy layout already embeds the dropzone
        # right after the "text" field - don't render it again at the
        # bottom of the form.
        context["attachments_form_embedded"] = True
        return context

    def form_valid(self, form):
        if self.request.user.is_anonymous:
            # Both branches below send mail to this address, so a notice that
            # it failed does not reveal whether the account exists.
            set_requester_email(form.cleaned_data["email_registration"])
        if getattr(form, "existing_account", False):
            # The submitted e-mail already belongs to a client account.
            # Don't create a case for it (that would attach anonymous,
            # unverified content to someone else's account) and don't
            # reveal that the account exists either: notify the account
            # holder by e-mail and show the anonymous submitter the exact
            # same generic response as a genuinely new submission.
            TemplateMailManager.send(
                TemplateKey.USER_EXISTING_CASE_ATTEMPT,
                recipient_list=[form.cleaned_data["email_registration"]],
            )
            if not self.mobile_ui:
                messages.success(self.request, NEW_CASE_ANONYMOUS_TEXT)
            return HttpResponseRedirect(self.get_confirmation_url())

        self.object = form.save()
        self.object.save_attachments(files=self.request.FILES.getlist("file_field"))
        # NewCaseForm always opens a new case, so run the same post-processing
        # (attachment text, AI tags, article search) as an inbound e-mail
        # that opens one.
        self.object.enqueue_new_case_pipeline()

        if self.object.client.password and self.object.client.has_usable_password():
            # An unverified/auto-created client (unusable password) already
            # got a neutral activation e-mail from register_by_email(); the
            # case-registered content itself is withheld until they confirm
            # ownership of the mailbox by activating. has_usable_password()
            # alone would wrongly pass a literal empty-string password (a
            # legacy data artifact - see the admin resend_activation_email
            # fix), so also require a non-empty password field.
            self.object.client.notify(
                actor=self.object.created_by,
                verb="registered",
                target=self.object.case,
                from_email=self.object.case.get_email(),
            )
        if self.request.user.is_anonymous:
            # Anonymous submitters never get to see the case (they have no
            # session for it), and the redirect target/message must be
            # identical regardless of whether the e-mail was new or already
            # registered - see the existing_account branch above.
            if not self.mobile_ui:
                messages.success(self.request, NEW_CASE_ANONYMOUS_TEXT)
            return HttpResponseRedirect(self.get_confirmation_url())
        messages.success(
            self.request,
            _("Case about {object} created!").format(object=self.object.name),
        )
        if self.mobile_ui:
            return HttpResponseRedirect(
                reverse("mobile:case", kwargs={"pk": self.object.case_id})
            )
        return HttpResponseRedirect(self.object.case.get_absolute_url())


class LetterCreateView(
    LoginRequiredMixin, SetHeadlineMixin, UserFormKwargsMixin, CreateView
):
    model = Letter
    form_class = AddLetterForm
    headline = _("Add letter")
    template_name = "letters/form_add.html"
    mobile_ui = False

    def get(self, request, *args, **kwargs):
        self.case = get_object_or_404(Case, pk=kwargs["case_pk"])
        self.case.perm_check(request.user, "can_add_record")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.case = get_object_or_404(Case, pk=kwargs["case_pk"])
        self.case.perm_check(request.user, "can_add_record")
        return super().post(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["case"] = self.case
        return kwargs

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if self.mobile_ui:
            form.fields["html"].label = gettext("Reply text")
            editor = {
                "menubar": False,
                "toolbar": "undo redo | bold italic | bullist numlist | link",
                "toolbar_mode": "wrap",
            }
            form.fields["html"].widget.mce_attrs.update(
                **editor, mobile=editor, plugins="lists link", height=260
            )
            if not self.request.user.is_staff:
                form.fields["html"].initial = ""
            form.helper.layout.append(HTML('{% include "mobile/attachments.html" %}'))
        return form

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["case"] = self.case
        context.setdefault("attachments_form", AttachmentsFieldForm())
        if self.mobile_ui:
            context["attachments_form_embedded"] = True
            context["attachments_form"].fields["file_field"].label = gettext(
                "Add attachments (optional)"
            )
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request, _("Letter %(object)s created!") % {"object": self.object}
        )
        logger.info(f"Letter {self.object.id} created by {self.request.user}")
        self.object.send_notification(actor=self.request.user, verb="created")
        return response

    def get_success_url(self):
        if self.mobile_ui:
            return reverse("mobile:case", kwargs={"pk": self.case.pk})
        return self.case.get_absolute_url()


class LetterSendView(
    LoginRequiredMixin, SetHeadlineMixin, UserFormKwargsMixin, UpdateView
):
    model = Letter
    form_class = SendLetterForm
    headline = _("Send to client")
    template_name = "letters/form_send.html"

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        obj.case.perm_check(self.request.user, "can_add_record")
        return obj

    def _redirect_if_already_sent(self, request):
        if self.object.status != Letter.STATUS.done:
            return None
        messages.warning(request, _("You can not send one letter twice."))
        return HttpResponseRedirect(self.object.case.get_absolute_url())

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        return self._redirect_if_already_sent(request) or super().get(
            request, *args, **kwargs
        )

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        return self._redirect_if_already_sent(request) or super().post(
            request, *args, **kwargs
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["case"] = self.object.case
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request, _("Letter %(object)s send!") % {"object": self.object}
        )
        return response

    def get_success_url(self):
        return self.object.case.get_absolute_url()


class LetterUpdateView(SetHeadlineMixin, FormSetMixin, UserFormKwargsMixin, UpdateView):
    model = Letter
    form_class = LetterForm
    headline = _("Edit")
    template_name = "letters/form_edit.html"
    inline_model = Attachment
    inline_form_cls = AttachmentForm

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["case"] = self.object.case
        return context

    def get_instance(self):
        return self.object

    def get_object(self):
        obj = super().get_object()
        if obj.created_by_id == self.request.user.pk:
            obj.case.perm_check(self.request.user, "can_change_own_record")
        else:
            obj.case.perm_check(self.request.user, "can_change_all_record")
        return obj

    def get_formset_valid_message(self):
        return ("Letter %(object)s updated!") % {"object": self.object}

    def get_success_url(self):
        return self.object.case.get_absolute_url()

    def formset_valid(self, form, formset):
        resp = super().formset_valid(form, formset)
        self.object.send_notification(actor=self.request.user, verb="updated")
        return resp


class StaffLetterFilter(CrispyFilterMixin, django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(
        label=_("Status"),
        # null_label=_("Any"),
        choices=[("", "---------")] + Case.STATUS,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    class Meta:
        model = Letter
        fields = ["status"]


class UserLetterFilter(CrispyFilterMixin, django_filters.FilterSet):
    class Meta:
        model = Letter
        fields = []


class LetterListView(
    PermissionMixin, SelectRelatedMixin, PrefetchRelatedMixin, FilterView
):
    @property
    def filterset_class(self):
        return StaffLetterFilter if self.request.user.is_staff else UserLetterFilter

    model = Letter
    paginate_by = 20
    select_related = ["created_by", "modified_by", "case"]
    prefetch_related = ["attachment_set"]


class LetterTableView(PermissionMixin, TemplateView):
    """
    View for displaying template with Letter table.
    """

    template_name = "letters/letter_table.html"

    def get_context_data(self, *args, **kwargs):
        context = super().get_context_data(**kwargs)
        context["header_label"] = mark_safe(_("Letter search table"))
        context["ajax_datatable_url"] = reverse("letters:letters_table_ajax_data")
        return context


class LetterAjaxDatatableView(PermissionMixin, AjaxDatatableView):
    """
    View to provide table list of all Letters with ajax data.
    """

    model = Letter
    title = _("Letters")
    initial_order = [
        ["id", "desc"],
    ]
    length_menu = [[20, 50, 100], [20, 50, 100]]
    search_values_separator = "|"

    column_defs = [
        AjaxDatatableView.render_row_tools_column_def(),
        {"name": "id", "visible": True, "title": "Id"},
        {
            "name": "created_on_str",
            "visible": True,
            "title": _("Created on"),
        },
        {
            "name": "created_by_pretty_name",
            "visible": True,
            "title": _("Created by"),
        },
        {
            "name": "name",
            "visible": True,
            "title": _("Letter Subject"),
        },
        {
            "name": "text",
            "visible": True,
            "max_length": 320,
            "width": 600,
            "title": _("Letter Content (first 300 chars when longer)"),
        },
        {
            "name": "case_name",
            "visible": True,
            "foreign_field": "case__name",
            "defaultContent": "",
            "title": _("Case Subject"),
        },
        {
            "name": "advice_subject",
            "visible": True,
            "foreign_field": "case__advice__subject",
            "defaultContent": "",
            "title": _("Advice Subject"),
        },
        {
            "name": "advice_comment",
            "visible": True,
            "foreign_field": "case__advice__comment",
            "width": 300,
            "defaultContent": "",
            "title": _("Advice Comment"),
        },
    ]

    def customize_row(self, row, obj):
        # row["text"] = mark_safe(linebreaksbr(obj.text[:300]))
        row["name"] = obj.render_letter_link()
        text = obj.text[:300] + "..." if len(obj.text) > 300 else obj.text
        # Letter text can come from any inbound e-mail; DataTables renders
        # cell values as HTML.
        row["text"] = escape(text)
        row["case_name"] = obj.case.render_case_link(self.request.user)
        row["advice_subject"] = obj.case.render_case_advice_link()
        return

    def get_initial_queryset(self, request=None):
        qs = super().get_initial_queryset(request).prefetch_related()
        return (
            qs.for_user(user=self.request.user)
            .with_formatted_datetime("created_on", timezone.get_default_timezone())
            .with_user_pretty_name_str("created_by")
        )

    def render_row_details(self, pk, request=None):
        # ajax_datatable dispatches action=details straight here, bypassing
        # get_initial_queryset(), so the per-user scoping must be repeated.
        obj = get_object_or_404(self.model.objects.for_user(self.request.user), pk=pk)
        fields_to_skip = ["case", "status_changed", "eml"]
        fields = [
            f.name
            for f in obj._meta.get_fields()
            if f.concrete and f.name not in fields_to_skip
        ]
        html = mark_safe(
            '<table class="table table-bordered compact" style="max-width: 70%;">'
        )
        for field in fields:
            try:
                value = getattr(obj, field) or ""
                if field == "text":
                    # linebreaksbr() escapes before adding <br>.
                    value = linebreaksbr(value.replace("\r", ""))
                elif field == "html":
                    # Stored rows may predate write-side sanitising.
                    value = mark_safe(sanitize_html(value))
                elif isinstance(value, datetime.datetime):
                    value = timezone.localtime(value).strftime("%Y-%m-%d %H:%M:%S")
                verbose_n = obj._meta.get_field(field).verbose_name
            except AttributeError:
                continue
            html += format_html(
                '<tr><td style="width: 20%;">{}</td><td>{}</td></tr>', verbose_n, value
            )
        html += mark_safe("</table>")
        return html


class ReceiveEmailView(View):
    required_content_type = "multipart/form-data"

    def is_allowed_recipient(self, manifest):
        domain = settings.PORADNIA_EMAIL_DOMAIN.lower()
        logger.info(f"domain: {domain}")
        logger.info(f"email to: {manifest['headers']['to']}")
        logger.info(f"whitelisted: {settings.LETTER_RECEIVE_WHITELISTED_ADDRESS}")
        cond = []
        for x in manifest["headers"]["to"]:
            _, x_addr = email.utils.parseaddr(x)
            x_addr = x_addr.lower()
            x_domain = x_addr.rsplit("@", 1)[-1] if "@" in x_addr else ""
            for addr in settings.LETTER_RECEIVE_WHITELISTED_ADDRESS:
                addr = addr.lower()
                cond.append(
                    (addr == x_addr or x_domain == domain)
                    and addr != ""
                    and domain != ""
                )
        logger.info(f"cond: {cond}")
        return any(cond)

    def is_autoreply(self, manifest):
        return manifest["headers"].get("auto_reply_type", False)

    def get_client_ip(self, request):
        return request.headers.get("x-real-ip") or request.META.get("REMOTE_ADDR")

    def check_access(self, request, client_ip):
        if settings.LETTER_RECEIVE_ALLOWED_IPS and (
            client_ip not in settings.LETTER_RECEIVE_ALLOWED_IPS
        ):
            logger.error(f"Rejected webhook request from disallowed IP {client_ip}.")
            raise PermissionDenied
        if not hmac.compare_digest(
            request.GET.get("secret", ""), LETTER_RECEIVE_SECRET
        ):
            raise PermissionDenied

    def create_user(self, manifest):
        from_emails = manifest["headers"].get("from", [])
        if not from_emails:
            raise ValueError("No sender email address found in the manifest headers")
        return get_user_model().objects.get_by_email_or_create(from_emails[0])

    def create_case(self, manifest, actor):
        """
        Returns a (case, created) tuple, mirroring get_or_create semantics.
        """
        return self.get_case(
            subject=manifest["headers"]["subject"],
            addresses=manifest["headers"]["to+"],
            actor=actor,
        )

    def enqueue_letter_processing(self, case, case_created, letter):
        if case_created:
            letter.enqueue_new_case_pipeline()
        elif letter.status == Letter.STATUS.done:
            letter.enqueue_attachments_text_content_update()

    def refuse_letter(self, manifest):
        context = {
            "to": manifest["headers"]["to"],
            "subject": manifest["headers"]["subject"],
        }
        from_emails = manifest["headers"].get("from", [])
        if from_emails:
            TemplateMailManager.send(
                TemplateKey.LETTER_REFUSED,
                recipient_list=from_emails,
                context=context,
            )

    def create_letter(self, request, actor, case, manifest):
        letter = Letter.objects.create(
            name=manifest["headers"]["subject"][:NAME_MAX_LENGTH],
            created_by=actor,
            created_by_is_staff=actor.is_staff,
            case=case,
            genre=Letter.GENRE.mail,
            status=self.get_letter_status(actor=actor, case=case),
            text=manifest["text"]["content"],
            signature=manifest["text"]["quote"],
            eml=File(self.request.FILES["eml"]),
        )
        eml_file = letter.eml.open("rb")
        htm_content = get_html_from_eml_file(eml_file=eml_file)
        eml_file.close()
        letter.html = sanitize_html(htm_content)
        letter.save()
        logger.info(
            f"Letter {letter.id} created by {actor.email}"
            f" for case {case.id} ({case.name})"
        )
        logger.info(
            f"Letter {letter.id} eml: {letter.eml.name} of {letter.eml.size} bytes"
        )
        logger.info(f"Letter {letter.id} html has {len(letter.html)} chars")
        l_content_type = ContentType.objects.get_for_model(Letter)
        change_dict = model_to_dict(letter)
        change_dict["source"] = "imap_to_webhook"
        LogEntry.objects.log_action(
            user_id=actor.id,
            content_type_id=l_content_type.id,
            object_id=letter.id,
            object_repr=str(letter),
            action_flag=ADDITION,
            change_message=f"{change_dict}",
        )
        att_content_type = ContentType.objects.get_for_model(Attachment)
        for attachment in request.FILES.getlist("attachment"):
            att_obj = Attachment.objects.create(
                letter=letter, attachment=File(attachment)
            )
            att_change_dict = model_to_dict(att_obj)
            att_change_dict["source"] = "imap_to_webhook"
            LogEntry.objects.log_action(
                user_id=actor.id,
                content_type_id=att_content_type.id,
                object_id=att_obj.id,
                object_repr=str(att_obj),
                action_flag=ADDITION,
                change_message=f"{att_change_dict}",
            )
        number_of_att = len(request.FILES.getlist("attachment"))
        logger.info(f"Letter {letter.id} has {number_of_att} attachments")
        return letter

    def _refusal_log_context(self, request, manifest: dict) -> dict:
        headers = manifest.get("headers", {}) or {}

        return {
            "reason": "not_allowed_recipient",
            "message_id": headers.get("message-id"),
            "in_reply_to": headers.get("in-reply-to"),
            "from": headers.get("from"),
            "to": headers.get("to"),
            "cc": headers.get("cc"),
            "autoreply": self.is_autoreply(manifest),
            "remote_ip": self.get_client_ip(request),
        }

    def post(self, request):
        client_ip = self.get_client_ip(request)
        logger.info(f"Received a new letter from {client_ip}.")
        logger.info(f"Request content type: {request.content_type}")
        logger.info(f"Request headers: {request.headers}")
        logger.info(f"Request files: {request.FILES}")
        self.check_access(request, client_ip)
        if request.content_type != self.required_content_type:
            logger.error(
                f"Request content type is {request.content_type}, "
                f"but {self.required_content_type} is required."
            )
            return HttpResponseBadRequest(
                "The request has an invalid format. "
                'The acceptable format is "{}"'.format(self.required_content_type)
            )
        if "manifest" not in request.FILES:
            logger.error("Request has no manifest file.")
            return HttpResponseBadRequest(
                "The request has an invalid format. Missing 'manifest' filed."
            )
        if "eml" not in request.FILES:
            logger.error("Request has no eml file.")
            return HttpResponseBadRequest(
                "The request has an invalid format. Missing 'eml' filed."
            )
        manifest = json.load(request.FILES["manifest"])

        REFUSE_MESSAGE = (
            "There is no e-mail address for the target system in the recipient field. "
        )
        ctx = self._refusal_log_context(request, manifest)

        if not self.is_allowed_recipient(manifest):
            if not self.is_autoreply(manifest):
                self.refuse_letter(manifest)
                logger.warning(
                    f"Letter refused: {REFUSE_MESSAGE}", extra={"email_refusal": ctx}
                )
                return JsonResponse(
                    {
                        "status": "REFUSED",
                        "reason": "not_allowed_recipient",
                        "message": REFUSE_MESSAGE,
                        "notified": True,
                    },
                    status=400,  # keep 400; daemon will handle it explicitly
                )
            else:
                logger.warning(
                    f"Letter refused (autoreply): {REFUSE_MESSAGE}",
                    extra={"email_refusal": ctx},
                )
                return JsonResponse(
                    {
                        "status": "REFUSED",
                        "reason": "autoreply",
                        "message": REFUSE_MESSAGE,
                        "notified": False,
                    },
                    status=400,  # keep 400; daemon will handle it explicitly
                )
        try:
            actor = self.create_user(manifest)
        except ValueError as e:
            logger.error(f"Failed to create user from manifest: {e}")
            return HttpResponseBadRequest(
                "Invalid email format: Missing sender email address in the manifest."
            )
        case, case_created = self.create_case(manifest, actor)
        letter = self.create_letter(request, actor, case, manifest)
        if case.status == Case.STATUS.closed and letter.status == Letter.STATUS.done:
            case.update_status(reopen=True, save=False)
        case.handled = actor.is_staff is True and letter.status == Letter.STATUS.done
        case.update_counters()
        case.save()
        letter.send_notification(actor=actor, verb="created")
        self.enqueue_letter_processing(case, case_created, letter)
        return JsonResponse({"status": "OK", "letter": letter.pk})

    # TODO: replace with get_or_create_case
    def get_case(self, subject, addresses, actor):
        created = False
        try:
            case = Case.objects.by_addresses(addresses).get()
        except Case.DoesNotExist:
            case = Case.objects.create(
                name=subject[:NAME_MAX_LENGTH], created_by=actor, client=actor
            )
            created = True
            if actor.password and actor.has_usable_password():
                # See NewCaseCreateView.formset_valid(): don't disclose case
                # content to a mailbox that hasn't proven ownership yet (the
                # From: header on inbound mail is trivially spoofable).
                # has_usable_password() alone would wrongly pass a literal
                # empty-string password (a legacy data artifact - see the
                # admin resend_activation_email fix), so also require a
                # non-empty password field.
                actor.notify(
                    actor=actor,
                    verb="registered",
                    target=case,
                    from_email=case.get_email(),
                )
        except Case.MultipleObjectsReturned:
            case = Case.objects.by_addresses(addresses).first()
            logger.warning(
                f"Multiple cases found for addresses {addresses}. "
                f"First case {case.id} ({case.name}) will be used."
            )
        return case, created

    def get_letter_status(self, actor, case):
        if actor.is_staff and not actor.has_perm("cases.can_send_to_client", case):
            return Letter.STATUS.staff
        else:
            return Letter.STATUS.done


class AttachmentTextContentModalView(PermissionMixin, View):
    def get(self, request, pk, *args, **kwargs):
        # .for_user() - same rule as ProtectedMediaView: only cases the user
        # can view, and no staff-only letters for clients.
        attachment = get_object_or_404(
            Attachment.objects.select_related("letter").for_user(request.user),
            pk=pk,
        )

        return render(
            request,
            "letters/attachment_text_content_modal.html",
            {"attachment": attachment},
        )


class MobileAttachmentPreviewView(PermissionMixin, View):
    inline = False
    preview_types = {
        ".pdf": ("application/pdf", (b"%PDF-",)),
        ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
        ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
        ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
        ".gif": ("image/gif", (b"GIF87a", b"GIF89a")),
        ".webp": ("image/webp", (b"RIFF",)),
        ".md": ("text/plain; charset=utf-8", ()),
        ".markdown": ("text/plain; charset=utf-8", ()),
    }

    def get(self, request, pk, *args, **kwargs):
        attachment = get_object_or_404(
            Attachment.objects.select_related("letter").for_user(request.user), pk=pk
        )
        extension = os.path.splitext(attachment.filename)[1].lower()
        content_type, signatures = self.preview_types.get(extension, ("", ()))
        if not self.inline:
            return render(
                request,
                "mobile/attachment_preview.html",
                {"attachment": attachment, "preview_type": content_type.split("/")[0]},
            )
        if not content_type:
            raise Http404("Unsupported preview format")

        try:
            stream = attachment.attachment.open("rb")
        except FileNotFoundError as exc:
            raise Http404("Attachment not found") from exc
        if signatures:
            header = stream.read(12)
            if not header.startswith(signatures) or (
                extension == ".webp" and header[8:12] != b"WEBP"
            ):
                stream.close()
                raise Http404("Invalid preview format")
            stream.seek(0)
        response = FileResponse(
            stream, content_type=content_type, filename=attachment.filename
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Cache-Control"] = "private, no-store"
        return response


class ProtectedMediaView(LoginRequiredMixin, View):
    def get(self, request, path, *args, **kwargs):
        name = self._resolve_name(request.user, path)

        try:
            full_path = safe_join(settings.MEDIA_ROOT, name)
        except ValueError:
            raise Http404("Invalid path")

        if not os.path.isfile(full_path):
            raise Http404("File not found")

        content_type, _ = mimetypes.guess_type(full_path)

        return FileResponse(
            open(full_path, "rb"),
            content_type=content_type or "application/octet-stream",
            as_attachment=True,
            filename=os.path.basename(name),
        )

    def _resolve_name(self, user, path):
        """
        Resolve path → name of the file
        and enforce permissions via .for_user()
        """

        # --- LETTER ATTACHMENTS ---
        if path.startswith("letters/"):
            try:
                obj = (
                    Attachment.objects.select_related("letter")
                    .for_user(user)
                    .get(attachment=path)
                )
                return obj.attachment.name
            except Attachment.DoesNotExist:
                raise Http404("Attachment not found")

        # --- RAW MESSAGE (.eml) ---
        if path.startswith("messages/"):
            try:
                obj = Letter.objects.for_user(user).get(eml=path)
                return obj.eml.name
            except Letter.DoesNotExist:
                raise Http404("Message file not found")

        # --- PROFILE PICTURES ---
        # Thumbnails are made only from profile pictures, which every logged-in
        # user sees next to letters. The originals are linked only in the admin.
        # "cache/../letters/..." would skip the checks above.
        if ".." not in path.split("/") and (
            path.startswith("cache/") or (path.startswith("avatars/") and user.is_staff)
        ):
            return path

        raise Http404("Unsupported media path")
