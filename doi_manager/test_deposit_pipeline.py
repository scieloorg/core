"""
Depósito automático e manual (doi_manager.deposit, doi_manager.tasks e
views de disparo manual), levando em conta o histórico de prefixos do
periódico
"""
import json
import os
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from article.models import Article
from core.users.models import User
from doi.models import DOI
from doi_manager import choices, deposit, tasks
from doi_manager.exceptions import CrossrefRequestError
from doi_manager.models import (
    CrossrefAccount,
    CrossRefConfiguration,
    DOIDeposit,
    DOIDepositItem,
    DOIDepositor,
    JournalDOIPrefix,
)
from journal.models import Journal

from .test_crossref_client import RESULT_XML


def crossref_xml(*dois, batch_id="batch1"):
    articles = "".join(
        f'<journal_article language="l{i}"><doi_data><doi>{doi}</doi></doi_data>'
        '<citation_list><citation key="ref1"/></citation_list></journal_article>'
        for i, doi in enumerate(dois)
    )
    return (
        '<doi_batch xmlns="http://www.crossref.org/schema/4.4.0" version="4.4.0">'
        f"<head><doi_batch_id>{batch_id}</doi_batch_id></head>"
        f"<body><journal>{articles}</journal></body></doi_batch>"
    )


class FakeClient:
    def __init__(self, deposit_response="<h2>SUCCESS</h2>", result=RESULT_XML, error=None):
        self.deposit_response = deposit_response
        self.result = result
        self.error = error
        self.deposited = []

    def deposit(self, filename, content):
        if self.error:
            raise self.error
        self.deposited.append((filename, content))
        return self.deposit_response

    def get_submission_result(self, batch_id):
        if self.error:
            raise self.error
        return self.result


class PipelineTestMixin:
    """
    Periódico com o prefixo 10.1590 até 2015 e 10.4321 a partir de 2016
    """

    def setUp(self):
        self.user = User.objects.create_user(username="depositor", password="x")
        self.journal = Journal.objects.create(title="Journal A")
        self.depositor_old = DOIDepositor.objects.create(name="Old depositor")
        self.prefix_old = CrossRefConfiguration.objects.create(
            prefix="10.1590", depositor=self.depositor_old
        )
        self.depositor_new = DOIDepositor.objects.create(name="New depositor")
        self.prefix_new = CrossRefConfiguration.objects.create(
            prefix="10.4321", depositor=self.depositor_new
        )
        JournalDOIPrefix.objects.create(
            journal=self.journal,
            crossref_configuration=self.prefix_old,
            end_date=date(2015, 12, 31),
        )
        JournalDOIPrefix.objects.create(
            journal=self.journal,
            crossref_configuration=self.prefix_new,
            start_date=date(2016, 1, 1),
        )
        self.account = CrossrefAccount.objects.create(
            depositor=self.depositor_new,
            login="new@example.org",
            password_env_var="CROSSREF_PASSWORD_NEW",
        )
        self.account.prefixes.add(self.prefix_new)
        self.prefix_new.deposit_account = self.account
        self.prefix_new.save()

        patcher = mock.patch.object(
            Article, "xmltree", new_callable=mock.PropertyMock, return_value=None
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        # nenhum teste acessa a Crossref
        network = mock.patch(
            "doi_manager.crossref_client.requests.post",
            side_effect=AssertionError("network access in test"),
        )
        network.start()
        self.addCleanup(network.stop)

    def create_article(self, doi=None, year="2020", pid_v2="S0001-00012020000100001"):
        article = Article.objects.create(
            journal=self.journal, pub_date_year=year, pid_v2=pid_v2
        )
        if doi:
            article.doi.add(DOI.objects.create(value=doi))
        return article

    def pipeline(self, *dois):
        return mock.patch(
            "doi_manager.deposit.crossref.pipeline_crossref",
            return_value=crossref_xml(*dois),
        )


class ResolveCrossrefConfigurationTest(PipelineTestMixin, TestCase):
    def test_prefix_of_the_period_of_the_publication_date(self):
        article = self.create_article("10.1590/old", year="2010")

        found, warning = deposit.resolve_crossref_configuration(article, "10.1590/old")

        self.assertEqual(self.prefix_old, found)
        self.assertIsNone(warning)

    def test_doi_of_old_prefix_published_after_the_change(self):
        article = self.create_article("10.1590/late", year="2020")

        found, warning = deposit.resolve_crossref_configuration(article, "10.1590/late")

        # o DOI continua do prefixo antigo; a divergência fica registrada
        self.assertEqual(self.prefix_old, found)
        self.assertIn("10.1590", warning)

    def test_prefix_not_in_journal_history(self):
        article = self.create_article("10.9999/x")

        with self.assertRaises(deposit.DepositNotApplicable):
            deposit.resolve_crossref_configuration(article, "10.9999/x")

    def test_prefix_does_not_match_the_requested_prefix(self):
        article = self.create_article("10.1590/old", year="2010")

        with self.assertRaises(deposit.DepositNotApplicable):
            deposit.resolve_crossref_configuration(
                article, "10.1590/old", crossref_configuration=self.prefix_new
            )

    def test_suggested_doi_uses_the_current_prefix(self):
        article = self.create_article(year="2010")
        self.assertIsNone(deposit.get_suggested_doi(article))

        self.prefix_new.suggest_doi = True
        self.prefix_new.save()

        self.assertEqual(
            "10.4321/S0001-00012020000100001", deposit.get_suggested_doi(article)
        )
        # no período antigo, o prefixo antigo não cria DOI
        self.assertIsNone(deposit.get_suggested_doi(article, date(2010, 1, 1)))


class CreateArticleDepositTest(PipelineTestMixin, TestCase):
    def test_prepared_deposit(self):
        article = self.create_article("10.4321/a")

        with self.pipeline("10.4321/a", "10.4321/a-en"):
            result = deposit.create_article_deposit(article, user=self.user)

        self.assertEqual(choices.DEPOSIT_STATUS_PREPARED, result.status)
        self.assertEqual(self.prefix_new, result.crossref_configuration)
        self.assertEqual(self.depositor_new, result.depositor)
        self.assertEqual("batch1", result.batch_id)
        self.assertEqual(
            ["10.4321/a", "10.4321/a-en"], sorted(result.items.values_list("doi", flat=True))
        )
        self.assertEqual({2020}, set(result.items.values_list("publication_year", flat=True)))
        self.assertTrue(result.deposit_file.name.endswith(".xml"))
        self.assertTrue(result.events.filter(stage=choices.EVENT_STAGE_TRIAGE).exists())

    def test_not_applicable(self):
        article = self.create_article("10.9999/x")

        result = deposit.create_article_deposit(article)

        self.assertEqual(choices.DEPOSIT_STATUS_NOT_APPLICABLE, result.status)
        self.assertFalse(result.items.exists())

    def test_skip_deposited_and_in_progress(self):
        article = self.create_article("10.4321/a")
        with self.pipeline("10.4321/a"):
            first = deposit.create_article_deposit(article)
            # em depósito
            self.assertIsNone(deposit.create_article_deposit(article))

            first.status = choices.DEPOSIT_STATUS_SUCCESS
            first.save()
            first.items.update(status=choices.ITEM_STATUS_SUCCESS)
            self.assertIsNone(deposit.create_article_deposit(article, skip_deposited=True))
            self.assertIsNotNone(deposit.create_article_deposit(article))

    def test_suggested_doi_is_set_in_the_xml(self):
        self.prefix_new.suggest_doi = True
        self.prefix_new.save()
        article = self.create_article()

        with self.pipeline(""):
            result = deposit.create_article_deposit(article)

        self.assertEqual(
            ["10.4321/S0001-00012020000100001"], list(result.items.values_list("doi", flat=True))
        )
        result.deposit_file.open("rb")
        self.assertIn(b"10.4321/S0001-00012020000100001", result.deposit_file.read())
        result.deposit_file.close()

    def test_invalid_xml_is_sent_without_references(self):
        article = self.create_article("10.4321/a")

        class Schema:
            error_log = ["citation is invalid"]

            def validate(self, root):
                return not root.xpath("//*[local-name()='citation_list']")

        with self.pipeline("10.4321/a"), mock.patch(
            "doi_manager.deposit.get_xml_schema", return_value=Schema()
        ):
            result = deposit.create_article_deposit(article)

        self.assertEqual(choices.DEPOSIT_STATUS_PREPARED, result.status)
        result.deposit_file.open("rb")
        self.assertNotIn(b"citation_list", result.deposit_file.read())
        result.deposit_file.close()
        self.assertTrue(result.events.filter(status=choices.EVENT_STATUS_WARNING).exists())

    def test_xml_error(self):
        article = self.create_article("10.4321/a")
        with mock.patch(
            "doi_manager.deposit.crossref.pipeline_crossref", side_effect=ValueError("bad")
        ):
            result = deposit.create_article_deposit(article)

        self.assertEqual(choices.DEPOSIT_STATUS_FAILURE, result.status)


class SubmitAndCheckTest(PipelineTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        article = self.create_article("10.4321/a")
        with self.pipeline("10.1590/a", "10.1590/b"):
            # os DOIs do XML de RESULT_XML são do prefixo 10.1590
            self.deposit = deposit.create_article_deposit(article)
        env = mock.patch.dict(os.environ, {"CROSSREF_PASSWORD_NEW": "s3cret"})
        env.start()
        self.addCleanup(env.stop)

    def submit(self, client):
        with mock.patch.object(CrossrefAccount, "get_client", return_value=client):
            return deposit.submit_deposit(self.deposit, self.user)

    def check(self, client):
        with mock.patch.object(CrossrefAccount, "get_client", return_value=client):
            return deposit.check_deposit_status(self.deposit, self.user)

    def test_submit_and_check(self):
        client = FakeClient()

        self.assertTrue(self.submit(client))
        self.assertEqual(choices.DEPOSIT_STATUS_SUBMITTED, self.deposit.status)
        self.assertEqual(self.account, self.deposit.crossref_account)
        self.assertIsNotNone(self.deposit.deposit_date)
        self.assertEqual("batch1.xml", client.deposited[0][0])

        self.assertTrue(self.check(client))
        self.deposit.refresh_from_db()
        # 10.1590/c falhou
        self.assertEqual(choices.DEPOSIT_STATUS_PARTIAL, self.deposit.status)
        self.assertEqual("1234567", self.deposit.submission_id)
        self.assertEqual(RESULT_XML, self.deposit.feedback)
        a = self.deposit.items.get(doi="10.1590/a")
        self.assertTrue(a.is_new_registration)
        self.assertEqual([[1, "10.1000/r1"], [12, "10.1000/r12"]], a.resolved_citations)
        self.assertFalse(self.deposit.items.get(doi="10.1590/b").is_new_registration)
        # 10.1590/c não estava no XML: é registrado com o resultado
        self.assertEqual(
            choices.ITEM_STATUS_FAILURE, self.deposit.items.get(doi="10.1590/c").status
        )

    def test_not_processed_yet(self):
        self.submit(FakeClient())

        completed = self.check(
            FakeClient(result='<doi_batch_diagnostic status="queued"/>')
        )

        self.assertFalse(completed)
        self.assertEqual(choices.DEPOSIT_STATUS_SUBMITTED, self.deposit.status)
        self.assertEqual(1, self.deposit.n_checks)

    def test_refused(self):
        self.assertFalse(self.submit(FakeClient(deposit_response="FAILURE")))
        self.assertEqual(choices.DEPOSIT_STATUS_FAILURE, self.deposit.status)

    def test_connection_error_keeps_the_deposit_to_try_again(self):
        with self.assertRaises(CrossrefRequestError):
            self.submit(FakeClient(error=CrossrefRequestError("timeout")))
        self.deposit.refresh_from_db()
        self.assertEqual(choices.DEPOSIT_STATUS_PREPARED, self.deposit.status)

    def test_without_account(self):
        self.prefix_new.deposit_account = None
        self.prefix_new.save()
        self.deposit = DOIDeposit.objects.get(pk=self.deposit.pk)

        self.assertFalse(deposit.submit_deposit(self.deposit, self.user))
        self.assertEqual(choices.DEPOSIT_STATUS_FAILURE, self.deposit.status)


class CrossRefConfigurationDepositSettingsTest(PipelineTestMixin, TestCase):
    def test_clean(self):
        self.prefix_old.auto_deposit = True
        with self.assertRaises(ValidationError):
            self.prefix_old.clean()

        # conta não autorizada no prefixo
        self.prefix_old.deposit_account = self.account
        with self.assertRaises(ValidationError):
            self.prefix_old.clean()

        self.account.prefixes.add(self.prefix_old)
        self.prefix_old.clean()

    def test_get_deposit_account_prefers_the_user_account(self):
        self.assertEqual(self.account, self.prefix_new.get_deposit_account(self.user))

        own = CrossrefAccount.objects.create(
            depositor=self.depositor_new, login="own", password_env_var="CROSSREF_OWN"
        )
        own.prefixes.add(self.prefix_new)
        own.users.add(self.user)
        self.assertEqual(own, self.prefix_new.get_deposit_account(self.user))

        # conta sem senha só autoriza o usuário
        own.password_env_var = None
        own.save()
        self.assertEqual(self.account, self.prefix_new.get_deposit_account(self.user))


class TasksTest(PipelineTestMixin, TestCase):
    @mock.patch("doi_manager.tasks.task_deposit_article.apply_async")
    def test_auto_deposit_only_prefixes_with_auto_deposit(self, apply_async):
        new = self.create_article("10.4321/a", pid_v2="S1")
        old = self.create_article("10.1590/a", year="2010", pid_v2="S2")
        other_journal = Article.objects.create(journal=Journal.objects.create(title="B"))
        other_journal.doi.add(DOI.objects.create(value="10.4321/z"))

        self.assertEqual(0, tasks.task_auto_deposit.run())

        self.prefix_new.auto_deposit = True
        self.prefix_new.save()
        self.assertEqual(1, tasks.task_auto_deposit.run())
        kwargs = apply_async.call_args.kwargs["kwargs"]
        self.assertEqual(new.pk, kwargs["article_id"])
        self.assertEqual(choices.DEPOSIT_TRIGGER_AUTOMATIC, kwargs["trigger"])
        self.assertTrue(kwargs["skip_deposited"])
        self.prefix_new.refresh_from_db()
        self.assertIsNotNone(self.prefix_new.last_auto_deposit_at)

        # disparo manual de um prefixo sem depósito automático, pelo
        # histórico do periódico
        apply_async.reset_mock()
        self.assertEqual(
            1, tasks.task_auto_deposit.run(crossref_configuration_ids=[self.prefix_old.pk])
        )
        self.assertEqual(old.pk, apply_async.call_args.kwargs["kwargs"]["article_id"])

    @mock.patch("doi_manager.tasks.task_deposit_article.apply_async")
    def test_auto_deposit_selects_articles_updated_since_last_run(self, apply_async):
        self.create_article("10.4321/a")
        self.prefix_new.auto_deposit = True
        self.prefix_new.last_auto_deposit_at = timezone.now() + timedelta(minutes=1)
        self.prefix_new.save()

        self.assertEqual(0, tasks.task_auto_deposit.run())

    @mock.patch("doi_manager.tasks.task_submit_deposit.apply_async")
    def test_deposit_article_dispatches_submission(self, apply_async):
        article = self.create_article("10.4321/a")

        with self.pipeline("10.4321/a"):
            deposit_id = tasks.task_deposit_article.run(article_id=article.pk, user_id=self.user.pk)

        self.assertEqual(deposit_id, apply_async.call_args.kwargs["kwargs"]["deposit_id"])
        self.assertEqual(self.user, DOIDeposit.objects.get(pk=deposit_id).deposited_by)

    @mock.patch("doi_manager.tasks.task_check_deposit_status.apply_async")
    def test_check_pending_deposits(self, apply_async):
        DOIDeposit.objects.create(
            crossref_configuration=self.prefix_new, status=choices.DEPOSIT_STATUS_SUBMITTED
        )
        DOIDeposit.objects.create(
            crossref_configuration=self.prefix_new, status=choices.DEPOSIT_STATUS_SUCCESS
        )

        self.assertEqual(1, tasks.task_check_pending_deposits.run())


class ManualTriggerViewTest(PipelineTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        group = Group.objects.create(name="Other")
        group.permissions.add(
            Permission.objects.get(codename="access_admin"),
            *Permission.objects.filter(content_type__app_label="doi_manager"),
        )
        self.user.groups.add(group)
        self.client.force_login(self.user)
        self.url = reverse("doi_manager:deposit_request")

    def test_user_without_crossref_account_is_denied(self):
        response = self.client.get(self.url)
        self.assertNotEqual(200, response.status_code)

    @mock.patch("doi_manager.tasks.task_deposit_article.apply_async")
    def test_request_deposit(self, apply_async):
        self.account.users.add(self.user)
        article = self.create_article("10.4321/a")

        response = self.client.get(self.url)
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            [self.prefix_new], list(response.context["form"].fields["crossref_configuration"].queryset)
        )

        response = self.client.post(
            self.url,
            {
                "crossref_configuration": self.prefix_new.pk,
                "identifiers": "S0001-00012020000100001\nunknown\n",
                "mode": "pending",
            },
        )

        self.assertEqual(302, response.status_code)
        kwargs = apply_async.call_args.kwargs["kwargs"]
        self.assertEqual(article.pk, kwargs["article_id"])
        self.assertEqual(self.user.pk, kwargs["user_id"])
        self.assertEqual(choices.DEPOSIT_TRIGGER_MANUAL, kwargs["trigger"])
        self.assertTrue(kwargs["skip_deposited"])

    @mock.patch("doi_manager.tasks.task_deposit_article.apply_async")
    def test_prefix_not_allowed(self, apply_async):
        self.account.users.add(self.user)

        response = self.client.post(
            self.url,
            {"crossref_configuration": self.prefix_old.pk, "identifiers": "x", "mode": "pending"},
        )

        self.assertEqual(200, response.status_code)
        self.assertIn("crossref_configuration", response.context["form"].errors)
        apply_async.assert_not_called()

    @mock.patch("doi_manager.tasks.task_check_deposit_status.apply_async")
    def test_check_status_action(self, apply_async):
        submitted = DOIDeposit.objects.create(
            crossref_configuration=self.prefix_new, status=choices.DEPOSIT_STATUS_SUBMITTED
        )
        url = reverse("doi_manager:deposit_action", args=[submitted.pk, "check_status"])

        # sem conta Crossref (e fora do escopo): negado
        self.assertNotEqual(200, self.client.get(url).status_code)

        self.account.users.add(self.user)
        self.assertEqual(200, self.client.get(url).status_code)
        response = self.client.post(url)

        self.assertEqual(302, response.status_code)
        self.assertEqual(submitted.pk, apply_async.call_args.kwargs["kwargs"]["deposit_id"])

    @mock.patch("doi_manager.tasks.task_auto_deposit.apply_async")
    def test_run_deposit_now(self, apply_async):
        self.account.users.add(self.user)
        url = reverse("doi_manager:run_deposit", args=[self.prefix_new.pk])

        response = self.client.post(url)

        self.assertEqual(302, response.status_code)
        self.assertEqual(
            [self.prefix_new.pk],
            apply_async.call_args.kwargs["kwargs"]["crossref_configuration_ids"],
        )
        # prefixo em que o usuário não pode depositar: negado
        self.client.post(reverse("doi_manager:run_deposit", args=[self.prefix_old.pk]))
        self.assertEqual(1, apply_async.call_count)

    def test_deposit_list_has_the_request_button(self):
        self.account.users.add(self.user)
        DOIDeposit.objects.create(
            crossref_configuration=self.prefix_new, status=choices.DEPOSIT_STATUS_SUBMITTED
        )

        response = self.client.get(reverse("wagtailsnippets_doi_manager_doideposit:list"))

        self.assertContains(response, self.url)

    def test_deposit_edit_page_shows_events(self):
        self.account.users.add(self.user)
        article = self.create_article("10.4321/a")
        with self.pipeline("10.4321/a"):
            created = deposit.create_article_deposit(article, user=self.user)

        response = self.client.get(
            reverse("wagtailsnippets_doi_manager_doideposit:edit", args=[created.pk])
        )

        self.assertEqual(200, response.status_code)
        self.assertContains(response, "Deposit XML generated")
