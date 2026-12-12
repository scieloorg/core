from django.contrib.auth import get_user_model
from django.test import TestCase
from lxml import etree
from rest_framework.test import APIClient

from article.models import ContribPerson, Credit
from article.sources.xmlsps import create_or_update_contrib_persons, credit_role
from article.tests.test_mixins import ArticleTestMixin

User = get_user_model()

CONCEPTUALIZATION = "https://credit.niso.org/contributor-roles/conceptualization/"

CONTRIB_XML = """
<article article-type="research-article" xml:lang="en">
  <front>
    <article-meta>
      <contrib-group>
        <contrib contrib-type="author">
          <name>
            <surname>Silva</surname>
            <given-names>Maria</given-names>
          </name>
          <role content-type="https://credit.niso.org/contributor-roles/conceptualization/">Conceptualization</role>
          <role specific-use="reviewer">Reviewer</role>
        </contrib>
      </contrib-group>
    </article-meta>
  </front>
</article>
"""


class CreditRoleTest(TestCase):
    def test_known_content_type_returns_url(self):
        role = {"content-type": CONCEPTUALIZATION, "text": "Conceptualization"}
        self.assertEqual(credit_role(role), CONCEPTUALIZATION)

    def test_content_type_without_trailing_slash_returns_url(self):
        role = {"content-type": CONCEPTUALIZATION.rstrip("/"), "text": "Conceptualization"}
        self.assertEqual(credit_role(role), CONCEPTUALIZATION)

    def test_http_content_type_returns_https_url(self):
        role = {
            "content-type": CONCEPTUALIZATION.replace("https://", "http://"),
            "text": "Conceptualization",
        }
        self.assertEqual(credit_role(role), CONCEPTUALIZATION)

    def test_missing_content_type_returns_none(self):
        self.assertIsNone(credit_role({"text": "Conceptualization"}))

    def test_reviewer_role_returns_none(self):
        self.assertIsNone(credit_role({"text": "Reviewer", "specific-use": "reviewer"}))


class CreditCreateTest(ArticleTestMixin, TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="credit-user", password="x")
        self.article = self.make_article(user=self.user)
        self.article.pid_v2 = "S0000-00002010000100001"
        self.article.save(update_fields=["pid_v2"])
        self.person = ContribPerson.create(
            user=self.user,
            article=self.article,
            given_names="Maria",
            last_name="Silva",
        )

    def test_get_or_create_persists_role_and_returns_existing_on_repeat(self):
        created, created_flag = Credit.objects.get_or_create(
            contrib_person=self.person,
            role=Credit.Role.CONCEPTUALIZATION,
        )
        again, again_flag = Credit.objects.get_or_create(
            contrib_person=self.person,
            role=Credit.Role.CONCEPTUALIZATION,
        )
        self.assertTrue(created_flag)
        self.assertFalse(again_flag)
        self.assertEqual(created.role, CONCEPTUALIZATION)
        self.assertEqual(created.get_role_display(), "Conceptualization")
        self.assertEqual(again.id, created.id)
        self.assertEqual(self.person.credits.count(), 1)


class CreditLoadTest(ArticleTestMixin, TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="credit-load-user", password="x")
        self.article = self.make_article(user=self.user)
        self.article.pid_v2 = "S0000-00002010000100001"
        self.article.save(update_fields=["pid_v2"])

    def test_load_creates_credit_from_packtools_role(self):
        xmltree = etree.fromstring(CONTRIB_XML.encode())
        errors = []
        persons = create_or_update_contrib_persons(
            xmltree=xmltree,
            article=self.article,
            user=self.user,
            item=self.article.pid_v2,
            errors=errors,
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(persons), 1)
        credits = list(persons[0].credits.all())
        self.assertEqual(len(credits), 1)
        self.assertEqual(credits[0].role, CONCEPTUALIZATION)
        self.assertEqual(credits[0].contrib_person, persons[0])


class CreditAPITest(ArticleTestMixin, TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="credit-api-user", password="x")
        self.article = self.make_article(user=self.user)
        self.article.pid_v2 = "S0000-00002010000100001"
        self.article.save(update_fields=["pid_v2"])
        self.other = self.make_article(user=self.user)
        self.other.pid_v2 = "S0000-00002010000100002"
        self.other.save(update_fields=["pid_v2"])
        person = ContribPerson.create(
            user=self.user,
            article=self.article,
            given_names="Maria",
            last_name="Silva",
            orcid="0000-0002-1825-0097",
        )
        other_person = ContribPerson.create(
            user=self.user,
            article=self.other,
            given_names="Ana",
            last_name="Lima",
        )
        Credit.objects.create(
            contrib_person=person,
            role=Credit.Role.CONCEPTUALIZATION,
        )
        Credit.objects.create(
            contrib_person=other_person,
            role=Credit.Role.SOFTWARE,
        )
        self.client = APIClient()

    def test_filter_by_pid_returns_article_credits(self):
        response = self.client.get("/api/v1/credit/", {"pid": self.article.pid_v2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        item = response.data["results"][0]
        self.assertEqual(item["role"], CONCEPTUALIZATION)
        self.assertEqual(item["role_label"], "Conceptualization")
        self.assertEqual(
            item["contrib_person"],
            {
                "declared_name": None,
                "given_names": "Maria",
                "last_name": "Silva",
                "suffix": None,
                "fullname": None,
                "orcid": "0000-0002-1825-0097",
                "email": None,
                "affiliation": None,
            },
        )
