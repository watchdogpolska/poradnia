"""
Local crispy forms helpers to replace the unmaintained atom library.
This provides compatible replacements for the atom.ext.crispy_forms functionality.
"""

from crispy_forms.helper import FormHelper
from crispy_forms.layout import Submit
from django.contrib import messages
from django.forms import BaseFormSet, BooleanField
from django.forms.models import BaseInlineFormSet, inlineformset_factory
from django.http import HttpResponseRedirect
from django.utils.safestring import mark_safe
from django.utils.text import slugify
from django.utils.translation import gettext as _
from tinycontent.models import TinyContent


class CrispyFilterMixin:
    """Adds a crispy-forms "Filter" submit button to a FilterSet's form."""

    form_class = "form-inline"

    @property
    def form(self):
        self._form = super().form
        self._form.helper = FormHelper(self._form)
        if self.form_class:
            self._form.helper.form_class = "form-inline"
        self._form.helper.form_method = "get"
        self._form.helper.layout.append(Submit("filter", _("Filter")))
        return self._form


class FormsetHelper(FormHelper):
    """Base formset helper with common settings."""

    form_tag = False
    form_method = "post"


class TableFormSetHelper(FormsetHelper):
    """
    Formset helper for table-based inline formsets.
    """

    template = "bootstrap5/table_inline_formset.html"


class TableFormSetMixin:
    """Mixin to add table formset helper to formsets."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = TableFormSetHelper()


class InlineTableFormSet(TableFormSetMixin, BaseInlineFormSet):
    """Inline formset with table helper."""

    pass


class TableFormSet(TableFormSetMixin, BaseFormSet):
    """Regular formset with table helper."""

    pass


class BaseTableFormSet(BaseInlineFormSet):
    """
    Base table formset compatible with the atom library version.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = TableFormSetHelper()


class HelperMixin:
    """Mixin to add form helper to forms."""

    form_helper_cls = FormHelper

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = getattr(self, "helper", self.form_helper_cls(self))


class SingleButtonMixin(HelperMixin):
    """
    Dynamically add crispy button to form layout.

    Example:
        class PersonModelForm(SingleButtonMixin, forms.ModelForm):
            class Meta:
                model = Person
    """

    @property
    def action_text(self):
        """Text for the action submit button."""
        return (
            _("Update") if hasattr(self, "instance") and self.instance.pk else _("Save")
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper.add_input(
            Submit(
                "action",
                self.action_text,
                css_class="btn-primary",
                # crispy-forms defaults to id="submit-id-{name}", so every
                # SingleButtonMixin form would share id="submit-id-action" -
                # harmless while only one such form is on the page, but
                # case_detail.html renders the event and court-case forms
                # together, duplicating the id (see also FeedbackForm in
                # poradnia/tasty_feedback/forms.py, audit/findings.csv F016,
                # for the same crispy default causing the same problem
                # elsewhere). Suffixing with the form class keeps the id
                # unique whenever two SingleButtonMixin forms share a page.
                css_id=f"submit-id-action-{slugify(type(self).__name__)}",
            )
        )


class FormHorizontalMixin(HelperMixin):
    """Mixin to make forms horizontal with Bootstrap classes."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper.form_class = "form-horizontal"
        self.helper.label_class = "col-lg-3"
        self.helper.field_class = "col-lg-9"


class GIODOMixin:
    giodo_fallback = "Lorem ipsum"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["giodo"] = BooleanField(required=True)
        try:
            self.fields["giodo"].label = mark_safe(
                TinyContent.get_content_by_name("giodo").content
            )
        except TinyContent.DoesNotExist:
            self.fields["giodo"].label = self.giodo_fallback


# View mixins
class FormSetMixin:
    inline_model = None
    inline_form_cls = None
    formset_cls = BaseTableFormSet
    formset = None  # precomputed by default

    def get_instance(self):
        return None

    def get_success_url(self):
        return self.object.get_absolute_url()

    def get_formset(self):
        return self.formset or inlineformset_factory(
            self.model,
            self.inline_model,
            form=self.inline_form_cls,
            formset=self.formset_cls,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({"formset": self.get_formset()(instance=self.get_instance())})
        return context

    def get_formset_valid_message(self):
        return _("{0} created!").format(self.object)

    def get_form(self, *args, **kwargs):
        form = super().get_form(*args, **kwargs)
        if hasattr(form, "helper"):
            form.helper.form_tag = False
        return form

    def formset_valid(self, form, formset):
        formset.save()
        messages.success(self.request, self.get_formset_valid_message())
        return HttpResponseRedirect(self.get_success_url())

    def formset_invalid(self, form, formset):
        return self.render_to_response(
            self.get_context_data(form=form, formset=formset)
        )

    def get_formset_kwargs(self):
        return {}

    def form_valid(self, form):
        self.object = form.save(commit=False)
        FormSet = self.get_formset()
        formset = FormSet(
            self.request.POST or None,
            self.request.FILES,
            instance=self.object,
            **self.get_formset_kwargs(),
        )

        if formset.is_valid():
            self.object.save()
            form.save_m2m()
            return self.formset_valid(form, formset)
        else:
            return self.formset_invalid(form, formset)
