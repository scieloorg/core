"""
Cliente da Crossref (CrossrefClient), leitura do resultado do depósito e
senha das contas Crossref (doi_manager.credentials)
"""
import os
import tempfile
from unittest import mock

import requests
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings

from doi_manager import choices, credentials
from doi_manager.crossref_client import (
    CrossrefClient,
    deposit_was_received,
    parse_submission_result,
)
from doi_manager.exceptions import CrossrefPasswordError, CrossrefRequestError
from doi_manager.models import CrossrefAccount, DOIDepositor

RESULT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<doi_batch_diagnostic status="completed" sp="cs-1">
  <submission_id>1234567</submission_id>
  <batch_id>abc123</batch_id>
  <record_diagnostic status="Success">
    <doi>10.1590/a</doi>
    <msg>Successfully added</msg>
    <citations_diagnostic>
      <citation key="ref1" status="resolved_reference">10.1000/r1</citation>
      <citation key="ref2" status="stored_query" />
      <citation key="ref12" status="resolved_reference">10.1000/r12</citation>
    </citations_diagnostic>
  </record_diagnostic>
  <record_diagnostic status="Success">
    <doi>10.1590/b</doi>
    <msg>Successfully updated</msg>
  </record_diagnostic>
  <record_diagnostic status="Failure">
    <doi>10.1590/c</doi>
    <msg>Record not processed because submitted version: 1 is less or equal to previously submitted version 2</msg>
  </record_diagnostic>
</doi_batch_diagnostic>
"""


def response(status_code=200, text=""):
    return mock.Mock(status_code=status_code, text=text)


class CrossrefClientTest(SimpleTestCase):
    def setUp(self):
        self.client = CrossrefClient("user", "secret", server=choices.CROSSREF_SERVER_TEST)

    @mock.patch("doi_manager.crossref_client.requests.post")
    def test_deposit_sends_credentials_in_post_body(self, post):
        post.return_value = response(text="<h2>SUCCESS</h2>")

        text = self.client.deposit("a.xml", "<doi_batch/>")

        self.assertTrue(deposit_was_received(text))
        url = post.call_args.args[0]
        self.assertEqual("https://test.crossref.org/servlet/deposit", url)
        self.assertNotIn("secret", url)
        self.assertEqual("secret", post.call_args.kwargs["data"]["login_passwd"])
        self.assertEqual(("a.xml", "<doi_batch/>"), post.call_args.kwargs["files"]["mdFile"])

    @mock.patch("doi_manager.crossref_client.requests.post")
    def test_get_submission_result(self, post):
        post.return_value = response(text=RESULT_XML)

        self.assertEqual(RESULT_XML, self.client.get_submission_result("abc123"))
        self.assertEqual(
            "https://test.crossref.org/servlet/submissionDownload", post.call_args.args[0]
        )
        self.assertEqual("abc123", post.call_args.kwargs["data"]["doi_batch_id"])

    @mock.patch("doi_manager.crossref_client.requests.post")
    def test_http_error(self, post):
        post.return_value = response(status_code=401, text="unauthorized")

        with self.assertRaises(CrossrefRequestError):
            self.client.deposit("a.xml", "<doi_batch/>")

    @mock.patch("doi_manager.crossref_client.requests.post")
    def test_connection_error(self, post):
        post.side_effect = requests.ConnectionError("timeout")

        with self.assertRaises(CrossrefRequestError):
            self.client.get_submission_result("abc123")

    def test_production_server_is_the_default(self):
        self.assertEqual("https://doi.crossref.org", CrossrefClient("u", "p").base_url)


class ParseSubmissionResultTest(SimpleTestCase):
    def test_parse(self):
        result = parse_submission_result(RESULT_XML)

        self.assertEqual("completed", result["status"])
        self.assertEqual("1234567", result["submission_id"])
        self.assertEqual("abc123", result["batch_id"])
        a, b, c = result["records"]
        self.assertEqual(
            ("10.1590/a", choices.ITEM_STATUS_SUCCESS, True),
            (a["doi"], a["status"], a["is_new_registration"]),
        )
        self.assertEqual([(1, "10.1000/r1"), (12, "10.1000/r12")], a["citations"])
        self.assertEqual(
            (choices.ITEM_STATUS_SUCCESS, False), (b["status"], b["is_new_registration"])
        )
        self.assertEqual(
            (choices.ITEM_STATUS_FAILURE, None), (c["status"], c["is_new_registration"])
        )
        self.assertIn("previously submitted", c["message"])

    def test_not_processed_yet(self):
        result = parse_submission_result(
            '<doi_batch_diagnostic status="queued"><batch_id>x</batch_id></doi_batch_diagnostic>'
        )
        self.assertEqual("queued", result["status"])
        self.assertEqual([], result["records"])

    def test_does_not_resolve_entities(self):
        xml = (
            '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
            '<doi_batch_diagnostic status="completed"><record_diagnostic status="Success">'
            "<doi>&e;</doi><msg>x</msg></record_diagnostic></doi_batch_diagnostic>"
        )
        record = parse_submission_result(xml)["records"][0]
        self.assertNotIn("root:", record["doi"] or "")


class CredentialsTest(SimpleTestCase):
    @mock.patch.dict(os.environ, {"CROSSREF_PASSWORD_SCL": "s3cret", "DATABASE_URL": "db"})
    def test_env_var(self):
        self.assertEqual(
            "s3cret",
            credentials.get_password(
                choices.PASSWORD_SOURCE_ENV_VAR, env_var="CROSSREF_PASSWORD_SCL"
            ),
        )
        # variáveis sem o prefixo não podem ser usadas
        with self.assertRaises(CrossrefPasswordError):
            credentials.get_password(choices.PASSWORD_SOURCE_ENV_VAR, env_var="DATABASE_URL")
        with self.assertRaises(CrossrefPasswordError):
            credentials.get_password(
                choices.PASSWORD_SOURCE_ENV_VAR, env_var="CROSSREF_NOT_SET"
            )

    def test_secret_file(self):
        with tempfile.TemporaryDirectory() as secrets_dir:
            with open(os.path.join(secrets_dir, "crossref_scl"), "w") as fp:
                fp.write("s3cret\n")
            with override_settings(DOI_MANAGER_SECRETS_DIR=secrets_dir):
                self.assertEqual(
                    "s3cret",
                    credentials.get_password(
                        choices.PASSWORD_SOURCE_SECRET_FILE, secret_file="crossref_scl"
                    ),
                )
                for name in ("../etc/passwd", "/etc/passwd", "", "missing"):
                    with self.subTest(name=name), self.assertRaises(CrossrefPasswordError):
                        credentials.get_password(
                            choices.PASSWORD_SOURCE_SECRET_FILE, secret_file=name
                        )


class CrossrefAccountPasswordTest(TestCase):
    def setUp(self):
        self.depositor = DOIDepositor.objects.create(name="Depositor")

    def test_clean_validates_password_reference(self):
        account = CrossrefAccount(
            depositor=self.depositor,
            login="user",
            password_source=choices.PASSWORD_SOURCE_ENV_VAR,
            password_env_var="SECRET_KEY",
        )
        with self.assertRaises(ValidationError) as ctx:
            account.clean()
        self.assertIn("password_env_var", ctx.exception.message_dict)

        account.password_env_var = "CROSSREF_PASSWORD_SCL"
        account.clean()

    def test_account_without_password_is_valid(self):
        CrossrefAccount(depositor=self.depositor, login="user").clean()

    @mock.patch.dict(os.environ, {"CROSSREF_PASSWORD_SCL": "s3cret"})
    def test_get_client(self):
        account = CrossrefAccount(
            depositor=self.depositor,
            login="user",
            password_env_var="CROSSREF_PASSWORD_SCL",
        )
        client = account.get_client(choices.CROSSREF_SERVER_TEST)

        self.assertEqual(("user", "s3cret"), (client.login, client.password))
        self.assertEqual("https://test.crossref.org", client.base_url)
