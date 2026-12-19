from django import template

register = template.Library()


@register.inclusion_tag("wcag/_form_error_summary.html", takes_context=True)
def form_error_summary(context, form):
    """
    Show linked field errors and non-field errors above a bound form.
    Forms can opt in outside WCAG mode through show_error_summary.

    Deliberately not a crispy template-pack override: crispy_bootstrap5's
    own templates hardcode "bootstrap5/..." paths in several places (e.g.
    uni_form.html's {% include "bootstrap5/errors.html" %}), so a sibling
    "bootstrap5_wcag" pack would have to fork that whole include chain to
    inject one extra block - fragile against any future crispy_bootstrap5
    upgrade. A plain inclusion tag, called once per form template, avoids
    that fork entirely. (aria-invalid/aria-describedby, the other two
    items this gap was originally scoped to fix, turned out to already be
    added automatically by Django 5.2's own BoundField - confirmed by
    rendering a bound field with an error and inspecting the HTML output -
    so there was nothing left to fix there.)
    """
    return {
        "form": form,
        "show_error_summary": (
            context.get("ui_mode") == "wcag" or context.get("show_error_summary")
        ),
    }
