"""
Operação do depósito, inspirada no doi_request: busca, detalhes do
depósito, seleção de depósitos para reprocessar e lista de PID v2 para
depositar pela primeira vez ou reprocessar
"""
from unittest import mock

from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from doi_manager import choices, deposit
from doi_manager.models import DOIDeposit, DOIDepositItem
from journal.models import OfficialJournal, SciELOJournal

from .test_deposit_pipeline import PipelineTestMixin


class OperationsTestMixin(PipelineTestMixin):
    def setUp(self):
        super().setUp()
        group = Group.objects.create(name="Other")
        group.permissions.add(
            Permission.objects.get(codename="access_admin"),
            *Permission.objects.filter(content_type__app_label="doi_manager"),
        )
        self.user.groups.add(group)
        self.account.users.add(self.user)
        self.client.force_login(self.user)

    def create_deposit(self, doi="10.4321/a", pid_v2="S0001-00012020000100001"):
        article = self.create_article(doi, pid_v2=pid_v2)
        with self.pipeline(doi):
            return deposit.create_article_deposit(article, user=self.user)


class SearchTest(OperationsTestMixin, TestCase):
    def test_results_by_journal_acronym_issn_and_pid(self):
        SciELOJournal.objects.create(
            journal=self.journal, journal_acron="abc", issn_scielo="0001-0001"
        )
        self.journal.official = OfficialJournal.objects.create(issn_electronic="1234-5678")
        self.journal.save()
        self.create_deposit()
        url = reverse("doi_manager_reports:results")

        for value in ("Journal A", "abc", "0001-0001", "1234-5678"):
            with self.subTest(value=value):
                response = self.client.get(url, {"journal": value})
                self.assertEqual(
                    ["10.4321/a"], [i.doi for i in response.context["object_list"]]
                )
        response = self.client.get(url, {"journal": "xyz"})
        self.assertEqual([], list(response.context["object_list"]))

        response = self.client.get(url, {"doi_or_pid": "S0001-00012020000100001"})
        self.assertEqual(1, len(response.context["object_list"]))

    def test_deposit_list_search_by_pid(self):
        created = self.create_deposit()

        response = self.client.get(
            reverse("wagtailsnippets_doi_manager_doideposit:list"),
            {"q": "S0001-00012020000100001"},
        )

        self.assertEqual([created], list(response.context["object_list"]))


class DepositDetailTest(OperationsTestMixin, TestCase):
    def test_detail(self):
        created = self.create_deposit()
        created.response = "<h2>SUCCESS</h2>"
        created.status = choices.DEPOSIT_STATUS_SUBMITTED
        created.save()

        response = self.client.get(
            reverse("wagtailsnippets_doi_manager_doideposit:inspect", args=[created.pk])
        )

        self.assertEqual(200, response.status_code)
        # XML enviado (escapado), linha do tempo, resposta e ações
        self.assertContains(response, "&lt;doi_batch_id&gt;batch1&lt;/doi_batch_id&gt;")
        self.assertContains(response, "Deposit XML generated")
        self.assertContains(response, "&lt;h2&gt;SUCCESS&lt;/h2&gt;")
        self.assertContains(
            response, reverse("doi_manager:deposit_action", args=[created.pk, "check_status"])
        )
        self.assertContains(response, "S0001-00012020000100001")

    def test_results_link_to_detail(self):
        created = self.create_deposit()

        response = self.client.get(reverse("doi_manager_reports:results"))

        self.assertContains(
            response, reverse("wagtailsnippets_doi_manager_doideposit:inspect", args=[created.pk])
        )


class BulkActionsTest(OperationsTestMixin, TestCase):
    def url(self, action, *deposits, extra=""):
        ids = "&".join(f"id={d.pk}" for d in deposits)
        return (
            reverse("wagtail_bulk_action", args=["doi_manager", "doideposit", action])
            + f"?{ids}{extra}&next=/admin/"
        )

    @mock.patch("doi_manager.tasks.task_deposit_article.apply_async")
    def test_deposit_again_selected(self, apply_async):
        first = self.create_deposit("10.4321/a", "S1")
        second = self.create_deposit("10.4321/b", "S2")
        # prefixo em que o usuário não pode depositar
        other = DOIDeposit.objects.create(crossref_configuration=self.prefix_old)
        url = self.url("doi_deposit_again", first, second, other)

        response = self.client.get(url)
        self.assertEqual(200, response.status_code)
        self.assertEqual(2, len(response.context["items"]))
        self.assertEqual([other], response.context["items_with_no_access"])

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url)

        self.assertEqual(302, response.status_code)
        self.assertEqual(
            {first.article_id, second.article_id},
            {c.kwargs["kwargs"]["article_id"] for c in apply_async.call_args_list},
        )
        self.assertFalse(
            any(c.kwargs["kwargs"]["skip_deposited"] for c in apply_async.call_args_list)
        )

    @mock.patch("doi_manager.tasks.task_check_deposit_status.apply_async")
    def test_check_status_only_submitted(self, apply_async):
        prepared = self.create_deposit("10.4321/a", "S1")
        submitted = self.create_deposit("10.4321/b", "S2")
        submitted.status = choices.DEPOSIT_STATUS_SUBMITTED
        submitted.save()

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url("doi_check_status", prepared, submitted))

        self.assertEqual(
            [submitted.pk], [c.kwargs["kwargs"]["deposit_id"] for c in apply_async.call_args_list]
        )

    @mock.patch("doi_manager.tasks.task_deposit_article.apply_async")
    def test_select_all_is_not_accepted(self, apply_async):
        self.create_deposit()

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("wagtail_bulk_action", args=["doi_manager", "doideposit", "doi_deposit_again"])
                + "?id=all&next=/admin/"
            )

        apply_async.assert_not_called()


class PidListTest(OperationsTestMixin, TestCase):
    url = reverse("doi_manager:deposit_request")

    @mock.patch("doi_manager.tasks.task_deposit_article.apply_async")
    def test_prefix_from_the_journal_history(self, apply_async):
        new = self.create_article("10.4321/a", pid_v2="S1")
        # DOI do prefixo antigo: o usuário não tem conta nesse prefixo
        old = self.create_article("10.1590/b", year="2010", pid_v2="S2")

        response = self.client.post(
            self.url, {"identifiers": "S1, S2 unknown", "mode": "reprocess"}
        )

        self.assertEqual(302, response.status_code)
        self.assertEqual(1, apply_async.call_count)
        kwargs = apply_async.call_args.kwargs["kwargs"]
        self.assertEqual(new.pk, kwargs["article_id"])
        self.assertIsNone(kwargs["crossref_configuration_id"])
        self.assertFalse(kwargs["skip_deposited"])
        messages = [str(m) for m in response.wsgi_request._messages]
        self.assertTrue(any("S2" in m for m in messages))
        self.assertTrue(any("unknown" in m for m in messages))
        self.assertNotEqual(old.pk, kwargs["article_id"])

    @mock.patch("doi_manager.tasks.task_submit_deposit.apply_async")
    def test_first_time_and_reprocess(self, submit):
        article = self.create_article("10.4321/a", pid_v2="S1")
        with self.pipeline("10.4321/a"):
            first = deposit.create_article_deposit(article)
        first.status = choices.DEPOSIT_STATUS_SUCCESS
        first.save()
        DOIDepositItem.objects.filter(deposit=first).update(status=choices.ITEM_STATUS_SUCCESS)

        # executa a tarefa de depósito no lugar da fila
        def run(kwargs):
            from doi_manager.tasks import task_deposit_article

            with self.pipeline("10.4321/a"):
                task_deposit_article.run(**kwargs)

        with mock.patch(
            "doi_manager.tasks.task_deposit_article.apply_async",
            side_effect=lambda kwargs: run(kwargs),
        ):
            self.client.post(self.url, {"identifiers": "S1", "mode": "pending"})
            self.assertEqual(1, DOIDeposit.objects.filter(article=article).count())

            self.client.post(self.url, {"identifiers": "S1", "mode": "reprocess"})
            self.assertEqual(2, DOIDeposit.objects.filter(article=article).count())
