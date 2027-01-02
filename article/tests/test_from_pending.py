"""
Testes de ``ArticleIteratorBuilder.from_pending``: etapas, parada e retomada.
"""

from unittest.mock import MagicMock

from django.test import TestCase

from article.controller import ArticleIteratorBuilder
from article.models import Article, ArticleSource
from pid_provider import choices as pid_provider_choices
from pid_provider.models import PidProviderXML


def ids(items):
    return [next(iter(item.items())) for item in items]


class FromPendingTest(TestCase):
    def setUp(self):
        self.sources = [
            ArticleSource.objects.create(url=f"https://example.org/{i}")
            for i in range(3)
        ]
        self.pp_xmls = [
            PidProviderXML.objects.create(
                v3=f"v3-{i}", proc_status=pid_provider_choices.PPXML_STATUS_TODO
            )
            for i in range(2)
        ]
        self.article = Article.objects.create(pp_xml=self.pp_xmls[0], valid=False)
        self.expected = [
            *(("article_source_id", s.id) for s in reversed(self.sources)),
            *(("pp_xml_id", x.id) for x in reversed(self.pp_xmls)),
            ("pp_xml_id", self.pp_xmls[0].id),
        ]

    def build(self, **kwargs):
        return ArticleIteratorBuilder(user=None, **kwargs)

    def test_goes_through_the_three_stages(self):
        self.assertEqual(ids(self.build().from_pending()), self.expected)

    def test_resumes_at_any_point_without_repeating_or_skipping(self):
        # nada foi processado: todos continuam pendentes
        for stop_after in range(1, len(self.expected)):
            with self.subTest(stop_after=stop_after):
                first = self.build(
                    should_stop=MagicMock(
                        side_effect=[False] * (stop_after - 1) + [True]
                    )
                )
                done = ids(first.from_pending())
                self.assertTrue(first.stopped)
                self.assertEqual(len(done), stop_after)
                resumed = self.build(checkpoint=first.checkpoint)
                self.assertEqual(done + ids(resumed.from_pending()), self.expected)

    def test_items_completed_meanwhile_are_not_selected(self):
        PidProviderXML.objects.filter(pk=self.pp_xmls[0].pk).update(
            proc_status=pid_provider_choices.PPXML_STATUS_DONE
        )
        resumed = self.build(
            checkpoint={"stage": "pid_provider", "before_id": self.pp_xmls[1].pk}
        )
        self.assertEqual(ids(resumed.from_pending()), self.expected[-1:])

    def test_item_being_sent_is_sent_again_if_interrupted(self):
        builder = self.build()
        items = builder.from_pending()
        next(items)
        next(items)
        # o segundo não terminou de ser enviado
        self.assertEqual(
            builder.checkpoint,
            {"stage": "article_source", "before_id": self.sources[2].pk},
        )
