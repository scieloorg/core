"""Testes da eliminação de registros de PID a pedido do Upload."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from article.models import (
    AMArticle,
    Article,
    ArticleAvailability,
    ArticleFormat,
    ArticleSource,
    DocumentAbstract,
)
from collection.models import Collection
from pid_provider.models import (
    CollectionPidV2,
    FixPidV2,
    OtherPid,
    PidProviderXML,
    PidV3Elimination,
    XMLVersion,
)

User = get_user_model()
RIGHT_V3 = "rightAAAAAAAAAAAAAAAAAA"
WRONG_V3 = "wrongAAAAAAAAAAAAAAAAAA"
RIGHT_V2 = "S0103-65642009000300003"
WRONG_V2 = "S1678-51772009000300003"

# modelos com vínculo para PidProviderXML ou Article que não são apagados pelo
# banco (on_delete=SET_NULL); um vínculo novo deve ser incluído aqui e em
# pid_provider.record_elimination
ELIMINATED = {
    PidProviderXML: {"XMLVersion", "OtherPid", "FixPidV2", "Article", "ArticleSource"},
    Article: {"DocumentAbstract", "ArticleFormat", "ArticleAvailability"},
}
KEPT_WITHOUT_LINK = {
    PidProviderXML: {"PidProviderXMLRegistration"},
    Article: {"AMArticle", "RelatedArticle"},
}


class EliminatePidV3Test(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="upload", password="x")
        self.user.user_permissions.add(
            Permission.objects.get(codename="delete_pidproviderxml")
        )
        self.scl = Collection.objects.create(acron3="scl", creator=self.user)
        self.psi = Collection.objects.create(acron3="psi", creator=self.user)
        self.right = self.create_record(RIGHT_V3, RIGHT_V2, self.scl)
        self.wrong = self.create_record(WRONG_V3, WRONG_V2, self.psi)
        self.url = reverse("pid_provider:eliminate_pid_v3-list")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def create_record(self, v3, v2, collection):
        record = PidProviderXML.objects.create(
            v3=v3, v2=v2, pkg_name=f"pkg-{v3}", creator=self.user
        )
        version = XMLVersion.objects.create(pid_provider_xml=record, creator=self.user)
        self.add_collection(record, v2, collection)
        OtherPid.objects.create(
            pid_provider_xml=record, version=version, creator=self.user
        )
        FixPidV2.objects.create(pid_provider_xml=record, creator=self.user)
        ArticleSource.objects.create(
            pid_provider_xml=record, url=f"https://example/{v3}", creator=self.user
        )
        article = Article.objects.create(
            pp_xml=record, pid_v3=v3, pid_v2=v2, creator=self.user
        )
        DocumentAbstract.objects.create(article=article, creator=self.user)
        ArticleFormat.objects.create(article=article, creator=self.user)
        ArticleAvailability.objects.create(
            article=article, url=f"https://site/{v3}", creator=self.user
        )
        AMArticle.objects.create(new_record=article, pid=v2, creator=self.user)
        return record

    def add_collection(self, record, v2, collection):
        CollectionPidV2.objects.create(
            pid_provider_xml=record,
            collection=collection,
            pid_v2=v2,
            creator=self.user,
        )

    def post(self, pid_v3=WRONG_V3):
        return self.client.post(self.url, {"pid_v3": pid_v3})

    def assert_nothing_was_eliminated(self):
        self.assertEqual(PidProviderXML.objects.count(), 2)
        self.assertEqual(Article.objects.count(), 2)
        self.assertFalse(PidV3Elimination.objects.exists())

    def test_eliminates_the_record_and_its_items_only(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "pid_v3": WRONG_V3,
                "record_status": "eliminated",
                "total_records": 1,
                "total_articles": 1,
            },
        )
        self.assertEqual(list(PidProviderXML.objects.all()), [self.right])
        self.assertEqual(Article.objects.get().pid_v3, RIGHT_V3)
        for model in (
            XMLVersion,
            OtherPid,
            CollectionPidV2,
            FixPidV2,
            ArticleSource,
        ):
            with self.subTest(model=model.__name__):
                self.assertEqual(model.objects.get().pid_provider_xml, self.right)
        for model in (DocumentAbstract, ArticleFormat, ArticleAvailability):
            with self.subTest(model=model.__name__):
                self.assertEqual(model.objects.get().article.pid_v3, RIGHT_V3)
        self.assertEqual(AMArticle.objects.count(), 2)

    def test_elimination_is_audited(self):
        self.post()
        audit = PidV3Elimination.objects.get()
        self.assertEqual(audit.creator, self.user)
        self.assertEqual(audit.pid_v3, WRONG_V3)
        self.assertEqual((audit.total_records, audit.total_articles), (1, 1))
        self.assertEqual(audit.detail["records"][0]["pkg_name"], f"pkg-{WRONG_V3}")
        self.assertEqual(
            audit.detail["records"][0]["collection_pids_v2"], [["psi", WRONG_V2]]
        )
        self.assertEqual(audit.detail["articles"][0]["pid_v2"], WRONG_V2)

    def test_request_can_be_repeated(self):
        self.post()
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["record_status"], "not_found")
        self.assertEqual(PidProviderXML.objects.count(), 1)
        self.assertEqual(PidV3Elimination.objects.count(), 1)

    def test_record_of_many_collections_is_eliminated_without_question(self):
        self.add_collection(self.wrong, RIGHT_V2, self.scl)
        self.assertEqual(self.post().json()["record_status"], "eliminated")
        self.assertEqual(PidProviderXML.objects.get(), self.right)
        self.assertEqual(CollectionPidV2.objects.count(), 1)

    def test_article_without_record_is_eliminated(self):
        PidProviderXML.delete_queryset(PidProviderXML.objects.filter(v3=WRONG_V3))
        self.assertEqual(Article.objects.count(), 2)
        self.assertEqual(self.post().json()["total_articles"], 1)
        self.assertEqual(Article.objects.get().pid_v3, RIGHT_V3)

    def test_alternative_pid_does_not_eliminate_the_record(self):
        pid = "alternativeAAAAAAAAAAAA"
        OtherPid.objects.create(
            pid_provider_xml=self.right,
            pid_type="pid_v3",
            pid_in_xml=pid,
            creator=self.user,
        )
        response = self.post(pid_v3=pid)
        self.assertEqual(response.json()["record_status"], "not_found")
        self.assert_nothing_was_eliminated()

    def test_error_does_not_eliminate_partially(self):
        with patch.object(PidProviderXML, "delete_queryset", side_effect=ValueError):
            with self.assertRaises(ValueError):
                self.post()
        self.assert_nothing_was_eliminated()
        self.assertEqual(DocumentAbstract.objects.count(), 2)

    def test_invalid_pid_v3(self):
        for pid_v3 in ("", "x" * 24):
            with self.subTest(pid_v3=pid_v3):
                self.assertEqual(self.post(pid_v3=pid_v3).status_code, 400)

    def test_user_without_permission(self):
        self.client.force_authenticate(User.objects.create_user(username="other"))
        self.assertEqual(self.post().status_code, 403)
        self.client.force_authenticate(None)
        self.assertEqual(self.post().status_code, 401)
        self.assert_nothing_was_eliminated()

    def test_all_the_links_are_known(self):
        for model, eliminated in ELIMINATED.items():
            with self.subTest(model=model.__name__):
                links = {
                    relation.related_model.__name__
                    for relation in model._meta.related_objects
                    if relation.on_delete and relation.on_delete.__name__ == "SET_NULL"
                }
                self.assertEqual(links, eliminated | KEPT_WITHOUT_LINK[model])


class PidV3EliminationAdminTest(TestCase):
    """A auditoria pode ser consultada, mas não alterada, nem por superusuário."""

    URL = "wagtailsnippets_pid_provider_pidv3elimination"

    def setUp(self):
        user = User.objects.create_superuser(username="admin", password="x")
        self.audit = PidV3Elimination.objects.create(
            pid_v3=WRONG_V3, detail={"records": []}, creator=user
        )
        self.client.force_login(user)

    def test_can_be_consulted(self):
        for name, args in (("list", []), ("inspect", [self.audit.pk])):
            with self.subTest(view=name):
                response = self.client.get(reverse(f"{self.URL}:{name}", args=args))
                self.assertContains(response, WRONG_V3)

    def test_cannot_be_changed(self):
        pk = self.audit.pk
        urls = [
            reverse(f"{self.URL}:add"),
            reverse(f"{self.URL}:edit", args=[pk]),
            reverse(f"{self.URL}:delete", args=[pk]),
            reverse(
                "wagtail_bulk_action",
                args=["pid_provider", "pidv3elimination", "delete"],
            )
            + f"?id={pk}",
        ]
        for url in urls:
            with self.subTest(url=url):
                self.client.post(url)
                self.assertEqual(PidV3Elimination.objects.get().pid_v3, WRONG_V3)
