from django.test import TestCase
from django.urls import reverse


class MobilePublicPagesTests(TestCase):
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
