import re

from django.template import Context, Template
from django.templatetags.static import static
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from poradnia import get_version


class MobileAssetTests(SimpleTestCase):
    def test_mobile_asset_uses_minified_files_unless_debug(self):
        template = Template("{% load poradnia_tags %}{% mobile_asset 'cases.css' %}")
        for context, filename in [
            ({}, "cases.min.css"),
            ({"debug": True}, "cases.css"),
        ]:
            with self.subTest(context=context):
                url = static(f"mobile/{filename}")
                self.assertEqual(
                    template.render(Context(context)), f"{url}?v={get_version()}"
                )


class AppModeTests(TestCase):
    def test_both_versions_mark_the_environment(self):
        for mode, style in (
            ("DEV", ' style="background-color: #d3e20040;"'),
            ("DEMO", ' style="background-color: #60e20040;"'),
            ("PROD", ""),
        ):
            with self.subTest(mode=mode), override_settings(APP_MODE=mode):
                self.assertContains(
                    self.client.get(reverse("mobile:home")),
                    f'<body class="mobile-landing"{style}>',
                )
                response = self.client.get(reverse("home"))
                self.assertContains(response, f'<div class="main"{style}>')
                self.assertNotContains(response, f'<div class="main"{style}>)')


class MobilePublicPagesTests(TestCase):
    def test_mobile_styles_and_scripts_are_versioned(self):
        response = self.client.get(reverse("mobile:new_case"))
        urls = re.findall(
            r"""(?:href|src)=["']([^"']*/mobile/[^"'?]+\.(?:css|js)(?:\?[^"']*)?)["']""",
            response.content.decode(),
        )
        self.assertTrue(any(".css" in url for url in urls))
        self.assertTrue(any(".js" in url for url in urls))
        for url in urls:
            self.assertEqual(url.partition("?")[2], f"v={get_version()}")

    def test_anonymous_pages_use_mobile_templates(self):
        pages = {
            "mobile:home": "mobile/home.html",
            "mobile:terms": "mobile/document_shell.html",
            "mobile:privacy": "mobile/document_shell.html",
            "mobile:accessibility_statement": "mobile/document_shell.html",
            "mobile:account_login": "mobile/account.html",
            "mobile:signup": "mobile/account.html",
            "mobile:account_reset_password": "mobile/account.html",
            "mobile:submitted": "mobile/notice.html",
            "mobile:new_case": "mobile/new_case.html",
        }
        for name, template in pages.items():
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, template)

    def test_home_offers_case_intake_and_donation(self):
        response = self.client.get(reverse("mobile:home"))
        self.assertTemplateUsed(response, "mobile/donation.html")
        self.assertContains(response, f'href="{reverse("mobile:new_case")}"')
        self.assertContains(response, f'href="{reverse("home")}"')

    def test_desktop_footer_links_to_mobile_counterpart(self):
        response = self.client.get(reverse("terms"))
        self.assertContains(response, f'href="{reverse("mobile:terms")}"')

    def test_private_pages_redirect_to_mobile_login(self):
        login = reverse("mobile:account_login")
        for url in (reverse("mobile:cases"), reverse("mobile:profile")):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertRedirects(
                    response, f"{login}?next={url}", fetch_redirect_response=False
                )

    def test_footer_and_donation_messages_are_shared_with_desktop(self):
        for name in ("home", "mobile:home", "mobile:account_login", "mobile:new_case"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertTemplateUsed(response, "_footer_content.html")
                used = {template.name for template in response.templates}
                self.assertTrue(
                    used & {"_donate_message.html", "_donate_alternative_message.html"}
                )

    def test_accessibility_mode_is_shared_with_desktop(self):
        mobile_home = reverse("mobile:home")
        response = self.client.get(mobile_home)
        self.assertContains(response, 'aria-pressed="false"')
        response = self.client.post(
            reverse("ui_mode_switch"), {"mode": "wcag", "next": mobile_home}
        )
        self.assertRedirects(response, mobile_home, fetch_redirect_response=False)
        self.assertEqual(response.cookies["ui_mode"].value, "wcag")
        self.assertContains(self.client.get(mobile_home), 'aria-pressed="true"')
        self.assertContains(self.client.get(reverse("home")), 'data-ui-mode="wcag"')

    def test_accessibility_statement_describes_the_right_switch(self):
        desktop = self.client.get(reverse("accessibility_statement"))
        self.assertContains(desktop, "w lewym górnym rogu każdej strony")
        mobile = self.client.get(reverse("mobile:accessibility_statement"))
        self.assertNotContains(mobile, "w lewym górnym rogu każdej strony")
        self.assertContains(mobile, "znajduje się w stopce każdej")

    def test_desktop_new_case_page_links_to_the_mobile_form(self):
        response = self.client.get("/listy/")
        self.assertContains(
            response, f'<a href="{reverse("mobile:new_case")}">Wersja mobilna</a>'
        )
