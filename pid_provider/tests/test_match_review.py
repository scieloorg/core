"""
Mesmo artigo em coleções diferentes, com dados diferentes em cada XML

Ex.: Psicologia USP
- v19n1-a06: a página de rosto está no corpo em scl, mas não em psi
- v18n2-a01: com título e sem autor em scl; sem título e com autor em psi
"""

from unittest.mock import patch

from django.test import SimpleTestCase

from pid_provider.match_review import is_same_position_in_issue, review_match
from pid_provider.models import PidProviderXML
from pid_provider.query_params import compare
from pid_provider.tests.test_register_multi_collection import (
    PSI_V2,
    SCL_V2,
    TITLE,
    XML_TEMPLATE,
    RegisterSameArticleInDifferentCollectionsTestBase,
    make_xml_with_pre,
)

AUTHORS_START = "<contrib-group>"
AUTHORS_END = "</contrib-group>"
SECTION = "<p>Editorial</p>"
FRONT_PAGE = (
    f"<p>{TITLE}</p><p>Maria Silva; João Souza</p>"
    "<p>Universidade de São Paulo, Instituto de Psicologia, São Paulo, Brasil</p>"
    "<p>RESUMO</p><p>O trabalho examina de que modo o vínculo com o semelhante "
    "participa da formação psíquica, com base na leitura de textos clássicos e "
    "na análise de casos atendidos em uma clínica escola ao longo de dez "
    "anos.</p><p>Palavras-chave: sujeito; laço social; psicanálise</p>"
)
OTHER_BODY = (
    "<body><p>Este número reúne trabalhos sobre a clínica em hospitais gerais e "
    "o papel da equipe multiprofissional no cuidado com os pacientes, além de "
    "duas resenhas e de uma entrevista com a primeira diretora do serviço, que "
    "relata a história da instituição.</p></body>"
)
DOI = '<article-id pub-id-type="doi">10.1590/S0103-65642009000300003</article-id>'
SHORT_BODY = "<body><p>Texto disponível somente em PDF.</p></body>"
TEXT = "os temas dos artigos que se seguem constituem exemplos da área " * 4


def do_not_review(response, *args):
    return response


def add_doi(content):
    return content.replace("<article-categories>", f"{DOI}<article-categories>", 1)


def replace_body(content, body):
    start = content.index("<body>")
    end = content.index("</body>") + len("</body>")
    return content[:start] + body + content[end:]


def remove_authors(content):
    start = content.index(AUTHORS_START)
    end = content.index(AUTHORS_END) + len(AUTHORS_END)
    return content[:start] + content[end:]


def get_scl_content():
    return XML_TEMPLATE.format(pid_v2=SCL_V2, journal_acron="pusp")


def get_psi_content(pid_v2=PSI_V2):
    return XML_TEMPLATE.format(pid_v2=pid_v2, journal_acron="psicousp")


def scl_xml(content):
    return make_xml_with_pre(SCL_V2, "pusp", "scl", content)


def psi_xml(content, pid_v2=PSI_V2):
    return make_xml_with_pre(pid_v2, "psicousp", "psi", content)


def scl_article():
    return scl_xml(get_scl_content().replace("<body>", f"<body>{FRONT_PAGE}"))


def scl_editorial(body=None):
    """Com título e sem autores; o corpo começa com o nome da seção"""
    content = remove_authors(get_scl_content())
    content = content.replace("<body>", f"<body>{SECTION}")
    return scl_xml(replace_body(content, body) if body else content)


def psi_editorial(body=None):
    """Sem título e com autores"""
    content = get_psi_content().replace(TITLE, "", 1)
    return psi_xml(replace_body(content, body) if body else content)


class RegisterReviewedMatchTest(RegisterSameArticleInDifferentCollectionsTestBase):
    def assert_same_article(self, first_xml, second_xml):
        first = self.register(first_xml, "first")
        second = self.register(second_xml, "second")
        self.assertEqual(second["event_status"], "updated")
        self.assert_same_article_registered_once(first, second)

    def assert_different_articles(self, first_xml, second_xml):
        first = self.register(first_xml, "first")
        second = self.register(second_xml, "second")
        self.assertEqual(second["event_status"], "created")
        self.assertNotEqual(first["v3"], second["v3"])

    def test_registered_xml_has_the_front_page_in_the_body(self):
        self.assert_same_article(scl_article(), psi_xml(get_psi_content()))

    def test_input_xml_has_the_front_page_in_the_body(self):
        self.assert_same_article(psi_xml(get_psi_content()), scl_article())

    def test_article_already_registered_twice_with_the_same_doi(self):
        # duplicado antes da revisão: os dois registros são candidatos, e vale
        # o que é aprovado por todos os dados, sem empate
        scl_content = get_scl_content().replace("<body>", f"<body>{FRONT_PAGE}")
        psi_content = add_doi(get_psi_content())
        with patch("pid_provider.match_review.review_match", do_not_review):
            first = self.register(scl_xml(add_doi(scl_content)), "first")
            second = self.register(psi_xml(psi_content), "second")
        self.assertNotEqual(first["v3"], second["v3"])

        again = self.register(psi_xml(psi_content), "second")
        self.assertEqual(again["v3"], second["v3"])
        self.assertEqual(PidProviderXML.objects.count(), 2)

    def test_other_article_of_the_same_authors_in_the_same_page(self):
        content = get_psi_content().replace(TITLE, "Errata", 1)
        self.assert_different_articles(
            scl_article(), psi_xml(replace_body(content, OTHER_BODY))
        )

    def test_same_title_and_authors_in_another_issue(self):
        # ex.: seção fixa, dos mesmos autores, na mesma página de cada número
        pid_v2 = "S1678-51772009000400003"
        content = get_psi_content(pid_v2).replace(
            "<issue>3</issue>", "<issue>4</issue>"
        )
        self.assert_different_articles(scl_article(), psi_xml(content, pid_v2))

    def test_registered_xml_has_title_and_input_xml_has_authors(self):
        self.assert_same_article(scl_editorial(), psi_editorial())

    def test_registered_xml_has_authors_and_input_xml_has_title(self):
        self.assert_same_article(psi_editorial(), scl_editorial())

    def test_missing_data_and_other_body(self):
        self.assert_different_articles(scl_editorial(), psi_editorial(OTHER_BODY))

    def test_missing_data_and_body_too_short_to_identify_the_article(self):
        self.assert_different_articles(
            scl_editorial(SHORT_BODY), psi_editorial(SHORT_BODY)
        )


def get_registered(**kwargs):
    data = {"v2": SCL_V2, "pub_year": "2009", "volume": "20", "number": "3"}
    return PidProviderXML(**{**data, "fpage": "333", **kwargs})


def get_input_data(pid_v2=PSI_V2, **kwargs):
    position = {
        "pub_year": "2009",
        "volume": "20",
        "number": "3",
        "suppl": None,
        "elocation_id": None,
        "fpage": "333",
    }
    return {"pid_v2": pid_v2, "position": {**position, **kwargs}}


class IsSamePositionInIssueTest(SimpleTestCase):
    def test_same_page(self):
        other_order = "S1678-51772009000300009"
        self.assertTrue(
            is_same_position_in_issue(get_registered(), get_input_data(other_order))
        )

    def test_same_elocation_id(self):
        registered = get_registered(fpage=None, elocation_id="e1")
        input_data = get_input_data(None, fpage=None, elocation_id="e1")
        self.assertTrue(is_same_position_in_issue(registered, input_data))

    def test_same_order(self):
        # ex.: v17n1-a06, com a página 75 em scl e 55 em psi
        self.assertTrue(
            is_same_position_in_issue(get_registered(), get_input_data(fpage="55"))
        )

    def test_other_page_and_other_order(self):
        input_data = get_input_data("S1678-51772009000300009", fpage="55")
        self.assertFalse(is_same_position_in_issue(get_registered(), input_data))

    def test_no_page_and_no_order(self):
        registered = get_registered(fpage=None)
        self.assertFalse(
            is_same_position_in_issue(registered, get_input_data(None, fpage=None))
        )

    def test_other_issue(self):
        for field, value in (
            ("pub_year", "2008"),
            ("volume", "19"),
            ("number", "2"),
            ("suppl", "1"),
        ):
            with self.subTest(field=field):
                input_data = get_input_data(**{field: value})
                self.assertFalse(
                    is_same_position_in_issue(get_registered(), input_data)
                )

    def test_article_without_issue(self):
        registered = get_registered(volume=None, number=None)
        input_data = get_input_data(volume=None, number=None)
        self.assertFalse(is_same_position_in_issue(registered, input_data))


class ReviewMatchTest(SimpleTestCase):
    def get_data(self, **kwargs):
        data = {
            "article_titles": ["Editorial"],
            "surnames": ["Silva"],
            "z_surnames": "hash-silva",
            "z_collab": None,
            "z_links": None,
            "body_fragment": TEXT,
            "body_fragment_fingerprint": "hash-1",
        }
        data.update(kwargs)
        return data

    def review(self, registered_data, input_data):
        input_data = {**input_data, **get_input_data()}
        response = compare(registered_data, input_data)
        return response, review_match(
            response, get_registered(), registered_data, input_data
        )

    def get_ignored(self, response):
        return {
            item["label"]
            for item in response["items"]
            if item.get("ignored") and item["label"] not in ("z_collab", "z_links")
        }

    def test_body_is_ignored_if_titles_and_authors_are_the_same(self):
        _, reviewed = self.review(
            self.get_data(),
            self.get_data(body_fragment="outro", body_fragment_fingerprint="hash-2"),
        )
        self.assertEqual(
            self.get_ignored(reviewed), {"body_fragment", "body_fragment_fingerprint"}
        )
        self.assertEqual(reviewed["percentual_score"], 1)

    def test_missing_title_is_ignored_if_the_body_is_the_same(self):
        # [""] é como packtools informa o título ausente
        for missing in ([], [""], None):
            with self.subTest(missing=missing):
                _, reviewed = self.review(
                    self.get_data(), self.get_data(article_titles=missing)
                )
                self.assertEqual(
                    self.get_ignored(reviewed),
                    {"article_titles", "body_fragment_fingerprint"},
                )

    def test_different_authors_are_not_ignored(self):
        _, reviewed = self.review(
            self.get_data(),
            self.get_data(
                article_titles=[""], surnames=["Souza"], z_surnames="hash-souza"
            ),
        )
        self.assertNotIn("z_surnames", self.get_ignored(reviewed))
        self.assertLess(reviewed["percentual_score"], 0.65)

    def test_title_and_authors_missing_in_both_are_not_the_same(self):
        data = {"article_titles": [""], "surnames": [], "z_surnames": None}
        response, reviewed = self.review(
            self.get_data(**data),
            self.get_data(
                **data, body_fragment="outro", body_fragment_fingerprint="hash-2"
            ),
        )
        self.assertIs(reviewed, response)
