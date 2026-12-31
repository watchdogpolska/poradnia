import datetime
import json

from django import forms
from django.core.validators import MaxValueValidator, MinValueValidator
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, pgettext

# The same limits apply in the calendar and on the server.
FIRST_YEAR = 2000
LAST_YEAR = 2040


class DateTimePickerInput(forms.DateTimeInput):
    """Text field with a calendar that writes the date in the same format.

    The server reads the text, so the form also works without JavaScript.
    """

    class Media:
        css = {"all": ["css/datetime_picker.css"]}
        js = ["js/datetime_picker.js"]

    def __init__(self, attrs=None):
        super().__init__(
            attrs={"autocomplete": "off"} | (attrs or {}), format="%d.%m.%Y %H:%M"
        )

    def build_attrs(self, *args, **kwargs):
        options = {
            "min": f"{FIRST_YEAR}-01-01",
            "max": f"{LAST_YEAR}-12-31",
            "open": _("Open the calendar"),
            "labels": {
                "application": pgettext("calendar", "Calendar"),
                "navigation": _("Calendar navigation"),
                "arrowNext": {
                    "month": pgettext("calendar", "Next month"),
                    "year": _("Later years"),
                },
                "arrowPrev": {
                    "month": pgettext("calendar", "Previous month"),
                    "year": _("Earlier years"),
                },
                "month": _("Change the month, now:"),
                "months": _("List of months"),
                "year": _("Change the year, now:"),
                "years": _("List of years"),
                "week": _("Days of the week"),
                "dates": _("Days of the month"),
                "selectingTime": _("Time of day"),
                "inputHour": pgettext("calendar", "Hour"),
                "inputMinute": pgettext("calendar", "Minutes"),
                "rangeHour": _("Hour slider"),
                "rangeMinute": _("Minute slider"),
            },
        }
        return super().build_attrs(*args, **kwargs) | {
            "data-datetime-picker": json.dumps(options, ensure_ascii=False)
        }


class DateTimePickerField(forms.DateTimeField):
    widget = DateTimePickerInput
    # Written here, because the default ones depend on the active language.
    input_formats = ["%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S"]

    def __init__(self, **kwargs):
        kwargs["help_text"] = kwargs.get("help_text") or gettext_lazy(
            "Format: DD.MM.YYYY HH:MM, for example 31.12.2026 14:30."
        )
        super().__init__(**kwargs)
        message = gettext_lazy("Enter a year from %(first)s to %(last)s.") % {
            "first": FIRST_YEAR,
            "last": LAST_YEAR,
        }
        first = timezone.make_aware(datetime.datetime(FIRST_YEAR, 1, 1))
        last = timezone.make_aware(datetime.datetime(LAST_YEAR, 12, 31, 23, 59, 59))
        self.validators += [
            MinValueValidator(first, message),
            MaxValueValidator(last, message),
        ]
