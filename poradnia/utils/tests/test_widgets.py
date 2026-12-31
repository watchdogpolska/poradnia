import datetime
import json

from django import forms
from django.test import SimpleTestCase
from django.utils import timezone, translation

from poradnia.utils.widgets import DateTimePickerField


class ExampleForm(forms.Form):
    time = DateTimePickerField()


class DateTimePickerFieldTestCase(SimpleTestCase):
    def test_day_comes_before_month(self):
        form = ExampleForm({"time": "03.04.2026 14:05"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data["time"],
            timezone.make_aware(datetime.datetime(2026, 4, 3, 14, 5)),
        )

    def test_format_does_not_depend_on_language(self):
        for language in ("pl", "en"):
            for value in ("13.04.2026 14:05", "13.04.2026 14:05:00"):
                with (
                    self.subTest(language=language, value=value),
                    translation.override(language),
                ):
                    form = ExampleForm({"time": value})
                    self.assertTrue(form.is_valid(), form.errors)
                    self.assertEqual(
                        form.cleaned_data["time"],
                        timezone.make_aware(datetime.datetime(2026, 4, 13, 14, 5)),
                    )
                    self.assertIn('value="13.04.2026 14:05', str(form["time"]))

    def test_invalid_text(self):
        for value in ("31.02.2026 10:00", "04/13/2026 10:00", "01.01.2026 25:00", "x"):
            with self.subTest(value=value):
                form = ExampleForm({"time": value})
                self.assertFalse(form.is_valid())
                # What was typed stays in the field to be corrected.
                self.assertIn(f'value="{value}"', str(form["time"]))

    def test_limits(self):
        for value, valid in (
            ("31.12.1999 23:59", False),
            ("01.01.2000 00:00", True),
            ("31.12.2040 23:59", True),
            ("01.01.2041 00:00", False),
        ):
            with self.subTest(value=value):
                self.assertEqual(ExampleForm({"time": value}).is_valid(), valid)

    def test_calendar_has_polish_names_and_the_same_limits(self):
        with translation.override("pl"):
            attrs = ExampleForm()["time"].field.widget.build_attrs({})
        options = json.loads(attrs["data-datetime-picker"])
        self.assertEqual(options["min"], "2000-01-01")
        self.assertEqual(options["max"], "2040-12-31")
        self.assertEqual(options["labels"]["arrowNext"]["month"], "Następny miesiąc")
