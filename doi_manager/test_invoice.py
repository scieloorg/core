"""
Taxas de registro de DOI (DOIRegistrationFee) e cálculo da fatura
(DOIInvoice.calculate): registros novos recentes e antigos são cobrados;
atualizações (DOI já registrado antes) não são cobradas
"""
import json
from datetime import date, datetime, timezone
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from core.users.models import User
from doi_manager import choices
from doi_manager.exceptions import DOIRegistrationFeeNotFoundError
from doi_manager.models import (
    CrossRefConfiguration,
    DOIDeposit,
    DOIDepositItem,
    DOIDepositor,
    DOIInvoice,
    DOIRegistrationFee,
)


def dt(year, month, day):
    return datetime(year, month, day, 12, tzinfo=timezone.utc)


class InvoiceTestMixin:
    def setUp(self):
        self.depositor = DOIDepositor.objects.create(name="Depositor A")
        self.prefix = CrossRefConfiguration.objects.create(
            prefix="10.1590", depositor=self.depositor
        )
        self.other_depositor = DOIDepositor.objects.create(name="Depositor B")
        self.other_prefix = CrossRefConfiguration.objects.create(
            prefix="10.4321", depositor=self.other_depositor
        )

    def add_fee(self, start_date, end_date=None, current="1.00", backfile="0.15", **kwargs):
        return DOIRegistrationFee.objects.create(
            start_date=start_date,
            end_date=end_date,
            current_fee=Decimal(current),
            backfile_fee=Decimal(backfile),
            **kwargs,
        )

    def deposit(self, deposit_date, items, prefix=None):
        deposit = DOIDeposit.objects.create(
            crossref_configuration=prefix or self.prefix, deposit_date=deposit_date
        )
        for doi, year, status in items:
            DOIDepositItem.objects.create(
                deposit=deposit, doi=doi, publication_year=year, status=status
            )
        return deposit

    def invoice(self, start_date=date(2024, 1, 1), end_date=date(2024, 3, 31)):
        return DOIInvoice.objects.create(
            depositor=self.depositor, start_date=start_date, end_date=end_date
        )

    def lines(self, invoice):
        return [
            (line.category, line.quantity, line.unit_fee, line.amount)
            for line in invoice.lines.order_by("category", "unit_fee")
        ]


SUCCESS = choices.ITEM_STATUS_SUCCESS
FAILURE = choices.ITEM_STATUS_FAILURE
WARNING = choices.ITEM_STATUS_WARNING


class DOIRegistrationFeeTest(InvoiceTestMixin, TestCase):
    def test_get_fee_valid_on_date(self):
        old = self.add_fee(date(2020, 1, 1), date(2023, 12, 31))
        new = self.add_fee(date(2024, 1, 1), current="2.00")

        self.assertEqual(old, DOIRegistrationFee.get(choices.RECORD_TYPE_JOURNAL_ARTICLE, date(2023, 6, 1)))
        self.assertEqual(new, DOIRegistrationFee.get(choices.RECORD_TYPE_JOURNAL_ARTICLE, date(2030, 1, 1)))
        with self.assertRaises(DOIRegistrationFee.DoesNotExist):
            DOIRegistrationFee.get(choices.RECORD_TYPE_JOURNAL_ARTICLE, date(2019, 1, 1))
        with self.assertRaises(DOIRegistrationFee.DoesNotExist):
            DOIRegistrationFee.get(choices.RECORD_TYPE_JOURNAL_ISSUE, date(2024, 1, 1))

    def test_clean_rejects_overlapping_fee(self):
        self.add_fee(date(2024, 1, 1))
        fee = DOIRegistrationFee(
            start_date=date(2025, 1, 1), current_fee=1, backfile_fee=1
        )
        with self.assertRaises(ValidationError):
            fee.clean()


class DOIInvoiceCalculateTest(InvoiceTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.add_fee(date(2020, 1, 1))
        # antes do período da fatura
        self.deposit(dt(2023, 12, 1), [("10.1590/e", 2023, SUCCESS)])
        # registrado primeiro por outro responsável
        self.deposit(
            dt(2023, 11, 1), [("10.1590/g", 2023, SUCCESS)], prefix=self.other_prefix
        )
        # no período
        self.deposit(
            dt(2024, 2, 10),
            [
                ("10.1590/a", 2024, SUCCESS),  # novo, recente
                ("10.1590/b", 2010, SUCCESS),  # novo, antigo
                ("10.1590/c", 2024, FAILURE),  # não registrado
                ("10.1590/d", 2024, WARNING),  # não registrado
                ("10.1590/A2", 2022, SUCCESS),  # novo, recente (ano do depósito - 2)
            ],
        )
        self.deposit(
            dt(2024, 3, 5),
            [
                ("10.1590/A", 2024, SUCCESS),  # atualização de a (DOI sem distinção de caixa)
                ("10.1590/e", 2023, SUCCESS),  # atualização (registrado em 2023)
                ("10.1590/g", 2023, SUCCESS),  # atualização (registrado por outro)
            ],
        )
        # outro responsável no período: não entra na fatura
        self.deposit(
            dt(2024, 2, 1), [("10.4321/f", 2024, SUCCESS)], prefix=self.other_prefix
        )
        # depois do período
        self.deposit(dt(2024, 4, 1), [("10.1590/h", 2024, SUCCESS)])

    def test_calculate(self):
        invoice = self.invoice()

        total = invoice.calculate()

        self.assertEqual(Decimal("2.15"), total)
        self.assertEqual("USD", invoice.currency)
        self.assertIsNotNone(invoice.calculated_at)
        self.assertEqual(
            [
                (choices.CONTENT_BACKFILE, 1, Decimal("0.15"), Decimal("0.15")),
                (choices.CONTENT_CURRENT, 2, Decimal("1.00"), Decimal("2.00")),
                (choices.INVOICE_LINE_UPDATE, 3, Decimal("0.00"), Decimal("0.00")),
            ],
            self.lines(invoice),
        )

    def test_calculate_again_replaces_lines(self):
        invoice = self.invoice()
        invoice.calculate()
        invoice.calculate()

        self.assertEqual(3, invoice.lines.count())

    def test_same_deposit_with_doi_twice_charges_once(self):
        self.deposit(
            dt(2024, 3, 20),
            [("10.1590/x", 2024, SUCCESS), ("10.1590/x", 2024, SUCCESS)],
        )
        invoice = self.invoice()
        invoice.calculate()

        self.assertIn(
            (choices.CONTENT_CURRENT, 3, Decimal("1.00"), Decimal("3.00")),
            self.lines(invoice),
        )
        self.assertIn(
            (choices.INVOICE_LINE_UPDATE, 4, Decimal("0.00"), Decimal("0.00")),
            self.lines(invoice),
        )


class DOIInvoiceFeeChangeTest(InvoiceTestMixin, TestCase):
    def test_uses_fee_valid_on_deposit_date(self):
        self.add_fee(date(2024, 1, 1), date(2024, 2, 29), current="1.00")
        self.add_fee(date(2024, 3, 1), current="2.00", current_years=0)
        self.deposit(dt(2024, 2, 10), [("10.1590/a", 2023, SUCCESS)])
        self.deposit(dt(2024, 3, 10), [("10.1590/b", 2023, SUCCESS)])

        invoice = self.invoice()
        invoice.calculate()

        # a: recente pela taxa de fevereiro (2 anos); b: antigo pela taxa de
        # março (0 anos anteriores)
        self.assertEqual(
            [
                (choices.CONTENT_BACKFILE, 1, Decimal("0.15"), Decimal("0.15")),
                (choices.CONTENT_CURRENT, 1, Decimal("1.00"), Decimal("1.00")),
            ],
            self.lines(invoice),
        )
        self.assertEqual(Decimal("1.15"), invoice.total)

    def test_missing_fee(self):
        self.add_fee(date(2024, 3, 1))
        self.deposit(dt(2024, 2, 10), [("10.1590/a", 2023, SUCCESS)])
        invoice = self.invoice()

        self.assertEqual(
            [(choices.RECORD_TYPE_JOURNAL_ARTICLE, date(2024, 2, 10))],
            invoice.get_missing_fees(),
        )
        with self.assertRaises(DOIRegistrationFeeNotFoundError):
            invoice.calculate()


class DOIInvoiceAdminTest(InvoiceTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser(
            username="admin", email="admin@example.org", password="admin"
        )
        self.client.force_login(self.admin)
        self.deposit(dt(2024, 2, 10), [("10.1590/a", 2024, SUCCESS)])

    def post_data(self, **extra):
        data = {
            "depositor": json.dumps({"pk": self.depositor.pk}),
            "start_date": "2024-01-01",
            "end_date": "2024-03-31",
            "status": choices.INVOICE_STATUS_DRAFT,
        }
        data.update(extra)
        return data

    def test_create_draft_calculates(self):
        self.add_fee(date(2024, 1, 1))

        response = self.client.post(
            reverse("wagtailsnippets_doi_manager_doiinvoice:add"), self.post_data()
        )

        self.assertEqual(302, response.status_code)
        invoice = DOIInvoice.objects.get()
        self.assertEqual(Decimal("1.00"), invoice.total)
        self.assertEqual(self.admin, invoice.creator)

        response = self.client.get(
            reverse("wagtailsnippets_doi_manager_doiinvoice:edit", args=[invoice.pk])
        )
        self.assertContains(response, "Current content")

    def test_issued_invoice_is_not_recalculated(self):
        self.add_fee(date(2024, 1, 1))
        invoice = self.invoice()
        invoice.calculate()
        self.deposit(dt(2024, 3, 1), [("10.1590/b", 2024, SUCCESS)])

        response = self.client.post(
            reverse("wagtailsnippets_doi_manager_doiinvoice:edit", args=[invoice.pk]),
            self.post_data(status=choices.INVOICE_STATUS_ISSUED),
        )

        self.assertEqual(302, response.status_code)
        invoice.refresh_from_db()
        self.assertEqual(choices.INVOICE_STATUS_ISSUED, invoice.status)
        self.assertEqual(Decimal("1.00"), invoice.total)

    def test_missing_fee_is_a_form_error(self):
        response = self.client.post(
            reverse("wagtailsnippets_doi_manager_doiinvoice:add"), self.post_data()
        )

        self.assertEqual(200, response.status_code)
        self.assertTrue(response.context["form"].non_field_errors())
        self.assertFalse(DOIInvoice.objects.exists())


class DOIInvoiceCrossrefResultTest(InvoiceTestMixin, TestCase):
    """
    O resultado da Crossref (added / updated) prevalece sobre o histórico
    de depósitos, que pode não ter os registros anteriores ao sistema
    """

    def test_crossref_result_prevails(self):
        self.add_fee(date(2020, 1, 1))
        # registrado antes do sistema: sem histórico, mas a Crossref
        # responde "updated"
        updated = self.deposit(dt(2024, 2, 10), [("10.1590/old", 2024, SUCCESS)])
        updated.items.update(is_new_registration=False)
        # com histórico, mas a Crossref responde "added"
        self.deposit(dt(2023, 1, 10), [("10.1590/x", 2023, SUCCESS)])
        added = self.deposit(dt(2024, 2, 11), [("10.1590/x", 2023, SUCCESS)])
        added.items.update(is_new_registration=True)

        invoice = self.invoice()
        invoice.calculate()

        self.assertEqual(
            [
                (choices.CONTENT_CURRENT, 1, Decimal("1.00"), Decimal("1.00")),
                (choices.INVOICE_LINE_UPDATE, 1, Decimal("0.00"), Decimal("0.00")),
            ],
            self.lines(invoice),
        )
