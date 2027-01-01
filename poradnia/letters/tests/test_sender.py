import base64
import gzip

import dkim
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import SimpleTestCase

from poradnia.letters.utils import is_sender_verified

SENDER = "jan@example.com"
MESSAGE = (
    b"From: Jan <jan@example.com>\r\nTo: sprawa-1@example.org\r\n"
    b"Subject: Test\r\n\r\nHello\r\n"
)


class SenderVerificationTestCase(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_key = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
        public_key = key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        cls.dns_record = b"v=DKIM1; k=rsa; p=" + base64.b64encode(public_key)

    def sign(self, message=MESSAGE, domain=b"example.com", **kwargs):
        return dkim.sign(message, b"s1", domain, self.private_key, **kwargs) + message

    def verify(self, eml, sender=SENDER):
        return is_sender_verified(
            eml, sender, dnsfunc=lambda name, timeout=5: self.dns_record
        )

    def test_signed_by_the_domain_of_the_sender(self):
        self.assertTrue(self.verify(self.sign()))
        self.assertTrue(self.verify(gzip.compress(self.sign())))
        self.assertTrue(self.verify(self.sign(), "Jan@Example.com"))

    def test_second_signature_can_be_the_right_one(self):
        other = dkim.sign(MESSAGE, b"s1", b"other.example", self.private_key)
        self.assertTrue(self.verify(other + self.sign()))

    def test_signed_by_the_parent_domain(self):
        message = MESSAGE.replace(b"jan@example.com", b"jan@mail.example.com")
        self.assertTrue(self.verify(self.sign(message), "jan@mail.example.com"))

    def test_not_signed(self):
        self.assertFalse(self.verify(MESSAGE))
        forged = b"Authentication-Results: mx.example.org; dkim=pass\r\n" + MESSAGE
        self.assertFalse(self.verify(forged))

    def test_signed_by_another_domain(self):
        for domain in (b"other.example", b"ample.com", b"sub.example.com"):
            with self.subTest(domain=domain):
                self.assertFalse(self.verify(self.sign(domain=domain)))

    def test_changed_after_signing(self):
        self.assertFalse(self.verify(self.sign().replace(b"Hello", b"Changed")))

    def test_second_from_header(self):
        self.assertFalse(self.verify(b"From: jan@example.com\r\n" + self.sign()))

    def test_other_sender_than_in_the_request(self):
        self.assertFalse(self.verify(self.sign(), "anna@example.com"))

    def test_signature_of_a_part_of_the_body(self):
        self.assertFalse(self.verify(self.sign(length=True)))

    def test_no_key_in_dns(self):
        self.assertFalse(
            is_sender_verified(
                self.sign(), SENDER, dnsfunc=lambda name, timeout=5: None
            )
        )

    def test_broken_message(self):
        for eml in (b"", b"\x1f\x8bbroken", b"DKIM-Signature: x\r\n" + MESSAGE):
            with self.subTest(eml=eml):
                self.assertFalse(self.verify(eml))
