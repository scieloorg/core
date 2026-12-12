from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from article.models import ArticleSource
from article.report.source_dates import monthly_source_date_range

User = get_user_model()


class ArticleSourceDatesTest(TestCase):
    def setUp(self):
        for source_date in (
            "2026-10-28T02:42:17",
            "2026-10-01",
            "2026-10-15",
            "2026-11-03",
        ):
            ArticleSource.objects.create(
                url=f"https://example.org/{source_date}", source_date=source_date
            )

    def test_monthly_source_date_range(self):
        rows = list(monthly_source_date_range())
        self.assertEqual(
            rows,
            [
                {
                    "ano_mes": "2026-10",
                    "menos_recente": "2026-10-01",
                    "mais_recente": "2026-10-28T02:42:17",
                    "total": 3,
                },
                {
                    "ano_mes": "2026-11",
                    "menos_recente": "2026-11-03",
                    "mais_recente": "2026-11-03",
                    "total": 1,
                },
            ],
        )

    def test_view_lists_months(self):
        admin = User.objects.create_superuser(
            username="source-dates-admin", password="x"
        )
        self.client.force_login(admin)
        response = self.client.get(reverse("article_source_dates"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2026-10")
        self.assertContains(response, "2026-11-03")
