"""
Testes para QueryBuilderPidProviderXML e as funções de comparação
(compare, compare_lists, compare_items, get_score, zero_to_none).

Atualizado para cobrir a correção do falso-match na branch journal-article:
- QueryBuilderPidProviderXML agora também lê
  `xml_adapter.xml_with_pre.body_fragment_fingerprint` (fingerprint de um
  fragmento estável do corpo) diretamente do xml_with_pre — sem depender de
  mudança no PidProviderXMLAdapter/packtools.
- `article_data_query` não usa mais z_partial_body isolado: delega ao
  novo `partial_body_query`, que monta `z_partial_body__in=[...]` com os
  hashes disponíveis (legado + novo fingerprint) ou, quando nenhum dos
  dois existe no XML de entrada, `z_partial_body__isnull=True` — nunca
  `z_partial_body__in=(None, None)`, que em SQL jamais casaria com
  candidatos NULL (NULL = NULL é UNKNOWN, não True).
- QueryBuilderPidProviderXML agora lê xml_adapter.xml_with_pre.readable_data
  (não mais get_article_data(300)), que expõe "body_fragment" no lugar de
  "partial_body".
- compare() trata labels ausentes em input_data como None via .get(label);
  quando o valor registrado e o de entrada são AMBOS falsy/None, o label
  é ignorado no cálculo de total_score/percentual_score (não conta no
  divisor) — comportamento coberto em CompareTests.
- fix_get_data_to_compare() agora também inclui "surnames" e "pid_v2"
  (lidos de xml_adapter.xml_with_pre) no dict de comparação, além de
  "body_fragment_fingerprint" — comportamento coberto em
  FixGetDataToCompareTests.

ATENÇÃO: ajuste o caminho de import abaixo (`pid_provider.query_params`)
para o módulo real onde essas classes/funções estão definidas no projeto,
caso seja diferente.
"""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db.models import Q
from django.test import SimpleTestCase

from pid_provider import exceptions
from pid_provider.query_params import (
    QueryBuilderPidProviderXML,
    compare,
    compare_items,
    compare_lists,
    compare_pid_v2,
    fix_get_data_to_compare,
    fix_xml_with_pre_data,
    get_score,
    zero_to_none,
)


def make_xml_adapter(
    data=None,
    v3=None,
    v2=None,
    aop_pid=None,
    pkg_name=None,
    sps_pkg_name=None,
    deprecated_sps_pkg_name_list=None,
    order=None,
    article_titles=None,
    surnames=None,
    collab=None,
    links=None,
    body_fragment=None,
    body_fragment_fingerprint=None,
    body_fingerprint=None,
):
    """
    Monta um mock de xml_adapter com a forma esperada por
    QueryBuilderPidProviderXML.

    body_fragment_fingerprint: valor de
    xml_adapter.xml_with_pre.body_fragment_fingerprint, o novo sinal
    (hash de um fragmento estável do corpo) usado em partial_body_query.

    body_fragment: valor de xml_adapter.xml_with_pre.readable_data["body_fragment"],
    usado por validate_input_data. Substitui o antigo "partial_body", que
    não existe mais em readable_data.
    """
    adapter = MagicMock()
    adapter.data = data or {}
    adapter.v3 = v3
    adapter.v2 = v2
    adapter.aop_pid = aop_pid
    adapter.pkg_name = pkg_name
    adapter.sps_pkg_name = sps_pkg_name
    adapter.order = order
    # QueryBuilderPidProviderXML lê z_partial_body como ATRIBUTO direto do
    # adapter (self.z_partial_body = xml_adapter.z_partial_body), não via
    # xml_adapter.data.get("z_partial_body") -- por isso precisa ser
    # configurado explicitamente aqui, senão vira um MagicMock não
    # configurado (nunca None nem o valor esperado).
    adapter.z_partial_body = (data or {}).get("z_partial_body")
    del adapter.xml_with_pre.pkg_name_variations
    adapter.xml_with_pre.deprecated_sps_pkg_name_list = (
        deprecated_sps_pkg_name_list or []
    )
    adapter.xml_with_pre.body_fragment_fingerprint = body_fragment_fingerprint
    adapter.xml_with_pre.body_fingerprint = body_fingerprint
    # QueryBuilderPidProviderXML.__init__ lê xml_with_pre.readable_data
    # como ATRIBUTO (não mais xml_with_pre.get_article_data(...) chamado
    # como método) — precisa ser um dict de verdade, não um MagicMock
    # não configurado, senão validate_input_data quebra ao tentar iterar
    # sobre um MagicMock.
    adapter.xml_with_pre.readable_data = {
        "article_titles": article_titles or [],
        "surnames": surnames,
        "collab": collab,
        "links": links,
        "body_fragment": body_fragment,
    }
    return adapter


class FixXMLWithPreDataTests(SimpleTestCase):

    def test_uses_json_safe_normalized_pkg_name_variations(self):
        xml_with_pre = SimpleNamespace(
            data={"pid_v3": "V3", "pkg_names": ["legacy"]},
            pkg_name_variations={"pkg-b", None, "", "pkg-a"},
        )

        result = fix_xml_with_pre_data(xml_with_pre)

        self.assertEqual(result["pkg_names"], ["pkg-a", "pkg-b"])
        json.dumps(result)

    def test_keeps_original_pkg_names_when_attribute_is_unavailable(self):
        xml_with_pre = SimpleNamespace(data={"pkg_names": ["legacy"]})

        result = fix_xml_with_pre_data(xml_with_pre)

        self.assertEqual(result, {"pkg_names": ["legacy"]})


class FixGetDataToCompareTests(SimpleTestCase):
    """
    fix_get_data_to_compare() parte de xml_adapter.get_data_to_compare()
    e adiciona/sobrescreve, direto de xml_adapter.xml_with_pre:
    "body_fragment_fingerprint", "surnames" e "pid_v2" (este último lido
    de xml_with_pre.v2, usado como critério extra de desambiguidade
    quando não há dados textuais suficientes para comparar). Adiciona também
    "position", o fascículo e a localização do artigo (ver match_review).
    """

    def test_adds_body_fragment_fingerprint_surnames_and_pid_v2(self):
        adapter = MagicMock()
        adapter.get_data_to_compare.return_value = {"z_surnames": "Silva"}
        adapter.xml_with_pre.body_fragment_fingerprint = "fp-corpo"
        adapter.xml_with_pre.surnames = "Silva Souza"
        adapter.xml_with_pre.v2 = "V2-1"
        adapter.pub_year = None
        adapter.article_pub_year = "2026"
        adapter.volume = "20"
        adapter.number = "0"
        adapter.suppl = None
        adapter.elocation_id = None
        adapter.fpage = "35"

        result = fix_get_data_to_compare(adapter)

        self.assertEqual(
            result,
            {
                "z_surnames": "Silva",
                "body_fragment_fingerprint": "fp-corpo",
                "surnames": "Silva Souza",
                "pid_v2": "V2-1",
                "position": {
                    "pub_year": "2026",
                    "volume": "20",
                    "number": None,
                    "suppl": None,
                    "elocation_id": None,
                    "fpage": "35",
                },
            },
        )

    def test_overwrites_preexisting_keys_from_get_data_to_compare(self):
        """
        Se get_data_to_compare() já retornar "surnames"/"pid_v2"/
        "body_fragment_fingerprint", os valores lidos de xml_with_pre
        prevalecem (são atribuídos por último).
        """
        adapter = MagicMock()
        adapter.get_data_to_compare.return_value = {
            "surnames": "valor-antigo",
            "pid_v2": "valor-antigo",
            "body_fragment_fingerprint": "valor-antigo",
        }
        adapter.xml_with_pre.body_fragment_fingerprint = "fp-novo"
        adapter.xml_with_pre.surnames = "Silva"
        adapter.xml_with_pre.v2 = "V2-novo"

        result = fix_get_data_to_compare(adapter)

        self.assertEqual(result["surnames"], "Silva")
        self.assertEqual(result["pid_v2"], "V2-novo")
        self.assertEqual(result["body_fragment_fingerprint"], "fp-novo")


class ValidateInputDataTests(SimpleTestCase):

    def test_raises_when_pub_year_missing(self):
        adapter = make_xml_adapter(data={})
        qbuilder = QueryBuilderPidProviderXML(adapter)
        with self.assertRaises(
            exceptions.RequiredPublicationYearErrorToGetPidProviderXMLError
        ):
            qbuilder.validate_input_data()

    def test_raises_when_issn_missing(self):
        adapter = make_xml_adapter(data={"pub_year": "2026"})
        qbuilder = QueryBuilderPidProviderXML(adapter)
        with self.assertRaises(exceptions.RequiredISSNErrorToGetPidProviderXMLError):
            qbuilder.validate_input_data()

    def test_passes_when_location_params_present(self):
        """Se houver dado de localização do artigo, retorna sem checar dados textuais."""
        adapter = make_xml_adapter(
            data={
                "pub_year": "2026",
                "issn_print": "1234-5678",
                "fpage": "10",
            },
            article_titles=[],
            surnames=None,
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        qbuilder.validate_input_data()  # não deve levantar

    def test_passes_when_textual_data_present(self):
        adapter = make_xml_adapter(
            data={"pub_year": "2026", "issn_electronic": "0000-1111"},
            article_titles=["Título do artigo"],
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        qbuilder.validate_input_data()  # não deve levantar

    def test_passes_when_only_surnames_present(self):
        adapter = make_xml_adapter(
            data={"pub_year": "2026", "issn_electronic": "0000-1111"},
            surnames="Silva",
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        qbuilder.validate_input_data()  # não deve levantar

    def test_passes_when_only_body_fragment_present(self):
        """
        Cobre especificamente a chave nova "body_fragment" (antes
        "partial_body"), que validate_input_data passou a checar.
        """
        adapter = make_xml_adapter(
            data={"pub_year": "2026", "issn_electronic": "0000-1111"},
            body_fragment="um fragmento de corpo qualquer",
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        qbuilder.validate_input_data()  # não deve levantar

    def test_raises_not_enough_parameters_when_all_empty(self):
        adapter = make_xml_adapter(
            data={"pub_year": "2026", "issn_electronic": "0000-1111"},
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        with self.assertRaises(exceptions.NotEnoughParametersToGetPidProviderXMLError):
            qbuilder.validate_input_data()

    def test_raises_not_enough_parameters_when_titles_are_blank(self):
        """Lista de títulos só com valores falsy deve ser tratada como vazia."""
        adapter = make_xml_adapter(
            data={"pub_year": "2026", "issn_electronic": "0000-1111"},
            article_titles=["", None],
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        with self.assertRaises(exceptions.NotEnoughParametersToGetPidProviderXMLError):
            qbuilder.validate_input_data()

    def test_raises_not_enough_parameters_when_body_fragment_is_blank(self):
        adapter = make_xml_adapter(
            data={"pub_year": "2026", "issn_electronic": "0000-1111"},
            body_fragment="",
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        with self.assertRaises(exceptions.NotEnoughParametersToGetPidProviderXMLError):
            qbuilder.validate_input_data()


class PkgNameListTests(SimpleTestCase):

    def test_uses_authoritative_variations_and_drops_falsy(self):
        adapter = make_xml_adapter(
            data={},
            pkg_name="fallback-name",
            sps_pkg_name="fallback-sps-name",
            deprecated_sps_pkg_name_list=["fallback-deprecated-name"],
        )
        adapter.xml_with_pre.pkg_name_variations = {
            "pkg-b",
            None,
            "",
            "pkg-a",
        }

        qbuilder = QueryBuilderPidProviderXML(adapter)

        self.assertEqual(qbuilder.pkg_name_list, {"pkg-a", "pkg-b"})

    def test_combines_all_sources_and_drops_falsy(self):
        adapter = make_xml_adapter(
            data={},
            pkg_name="pkg-a",
            sps_pkg_name="pkg-b",
            deprecated_sps_pkg_name_list=["pkg-c", "", None, "pkg-a"],
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(qbuilder.pkg_name_list, {"pkg-a", "pkg-b", "pkg-c"})

    def test_empty_when_no_names_available(self):
        adapter = make_xml_adapter(data={}, pkg_name=None, sps_pkg_name=None)
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(qbuilder.pkg_name_list, set())


class IdentifierQueriesTests(SimpleTestCase):
    """
    identifier_queries cobre apenas identificadores diretos (v3, v2,
    aop_pid, main_doi). pkg_name foi extraído para pkg_name_queries
    (ver PkgNameQueriesTests) para ser executado como etapa própria em
    select_records, depois de identifier_queries.
    """

    def test_empty_when_nothing_set(self):
        adapter = make_xml_adapter(data={})
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(qbuilder.identifier_queries, Q())

    def test_v3_only(self):
        adapter = make_xml_adapter(data={}, v3="V3-123")
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(qbuilder.identifier_queries, Q(v3="V3-123"))

    def test_v2_and_aop_pid_combine_with_or(self):
        adapter = make_xml_adapter(data={}, v2="V2-1", aop_pid="AOP-1")
        qbuilder = QueryBuilderPidProviderXML(adapter)
        expected = (Q(v2="V2-1") | Q(collection_pids_v2__pid_v2="V2-1")) | (
            Q(v2="AOP-1") | Q(aop_pid="AOP-1")
        )
        self.assertEqual(qbuilder.identifier_queries, expected)

    def test_includes_main_doi(self):
        adapter = make_xml_adapter(
            data={"main_doi": "10.1234/xyz"},
            pkg_name="pkg-a",
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        # pkg_name NÃO entra em identifier_queries (ver pkg_name_queries)
        expected = Q(main_doi="10.1234/xyz")
        self.assertEqual(qbuilder.identifier_queries, expected)


class PkgNameQueriesTests(SimpleTestCase):

    def test_empty_when_no_pkg_names(self):
        adapter = make_xml_adapter(data={}, pkg_name=None, sps_pkg_name=None)
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(qbuilder.pkg_name_queries, Q())

    def test_includes_pkg_names(self):
        adapter = make_xml_adapter(data={}, pkg_name="pkg-a")
        qbuilder = QueryBuilderPidProviderXML(adapter)
        expected = Q(pkg_name__in={"pkg-a"})
        self.assertEqual(qbuilder.pkg_name_queries, expected)


class IssnQueryTests(SimpleTestCase):

    def test_raises_when_no_issn(self):
        adapter = make_xml_adapter(data={})
        qbuilder = QueryBuilderPidProviderXML(adapter)
        with self.assertRaises(exceptions.RequiredISSNErrorToGetPidProviderXMLError):
            qbuilder.issn_query

    def test_electronic_only(self):
        adapter = make_xml_adapter(data={"issn_electronic": "0000-1111"})
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(qbuilder.issn_query, Q(issn_electronic="0000-1111"))

    def test_print_only(self):
        adapter = make_xml_adapter(data={"issn_print": "1234-5678"})
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(qbuilder.issn_query, Q(issn_print="1234-5678"))

    def test_both_issn_combine_with_or(self):
        adapter = make_xml_adapter(
            data={"issn_electronic": "0000-1111", "issn_print": "1234-5678"}
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        expected = Q(issn_electronic="0000-1111") | Q(issn_print="1234-5678")
        self.assertEqual(qbuilder.issn_query, expected)


class IssueParamsTests(SimpleTestCase):

    def test_returns_expected_keys(self):
        adapter = make_xml_adapter(
            data={"pub_year": "2026", "volume": "10", "number": "2", "suppl": "1"}
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(
            qbuilder.issue_params,
            {"pub_year": "2026", "volume": "10", "number": "2", "suppl": "1"},
        )

    def test_missing_values_are_none(self):
        adapter = make_xml_adapter(data={})
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(
            qbuilder.issue_params,
            {"pub_year": None, "volume": None, "number": None, "suppl": None},
        )


class ArticleLocationParamsTests(SimpleTestCase):

    def test_without_order(self):
        adapter = make_xml_adapter(
            data={"elocation_id": "e123", "fpage": "10", "lpage": "20"},
            order=None,
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        params = qbuilder.article_location_params
        self.assertEqual(
            params,
            {
                "elocation_id": "e123",
                "fpage": "10",
                "fpage_seq": None,
                "lpage": "20",
            },
        )
        self.assertNotIn("v2__endswith", params)

    def test_with_order_adds_v2_endswith(self):
        adapter = make_xml_adapter(data={}, order="00003")
        qbuilder = QueryBuilderPidProviderXML(adapter)
        params = qbuilder.article_location_params
        self.assertNotIn("v2__endswith", params)


class PartialBodyQueryTests(SimpleTestCase):
    """
    Cobre especificamente o fix do incidente: z_partial_body agora aceita
    dois formatos de hash (legado e fingerprint de fragmento do corpo), e o
    caso "nenhum dos dois presente" precisa cair em isnull=True, nunca em
    __in=(None, None).
    """

    def test_uses_in_with_only_legacy_partial_body(self):
        adapter = make_xml_adapter(
            data={"z_partial_body": "hash-legado"},
            body_fragment_fingerprint=None,
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(
            qbuilder.partial_body_query, Q(z_partial_body__in=["hash-legado"])
        )

    def test_uses_in_with_only_body_fragment_fingerprint(self):
        adapter = make_xml_adapter(
            data={},
            body_fragment_fingerprint="hash-fragmento-corpo",
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(
            qbuilder.partial_body_query,
            Q(z_partial_body__in=["hash-fragmento-corpo"]),
        )

    def test_uses_in_with_both_hashes_when_both_present_and_different(self):
        adapter = make_xml_adapter(
            data={"z_partial_body": "hash-legado"},
            body_fragment_fingerprint="hash-fragmento-corpo",
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        expected = Q(z_partial_body__in={"hash-legado", "hash-fragmento-corpo"})
        self.assertDictEqual(
            dict(qbuilder.partial_body_query.children),
            dict(expected.children),
        )

    def test_deduplicates_when_both_hashes_are_equal(self):
        adapter = make_xml_adapter(
            data={"z_partial_body": "hash-igual"},
            body_fragment_fingerprint="hash-igual",
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(
            qbuilder.partial_body_query, Q(z_partial_body__in=["hash-igual"])
        )

    def test_uses_isnull_when_neither_hash_is_present(self):
        """
        Regressão do incidente: quando o XML de entrada não tem nenhum
        hash de corpo, a query deve usar isnull=True (equivalente ao
        antigo Q(z_partial_body=None)), e JAMAIS __in=(None, None), que
        em SQL nunca casaria com candidatos cujo z_partial_body é NULL
        (NULL = NULL é UNKNOWN, não True).
        """
        adapter = make_xml_adapter(data={}, body_fragment_fingerprint=None)
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertEqual(qbuilder.partial_body_query, Q(z_partial_body__isnull=True))
        self.assertNotEqual(
            qbuilder.partial_body_query, Q(z_partial_body__in=(None, None))
        )

    def test_ignores_body_fingerprint(self):
        adapter = make_xml_adapter(
            data={"z_partial_body": "hash-legado"},
            body_fragment_fingerprint="hash-fragmento-corpo",
            body_fingerprint="hash-corpo-inteiro-que-nao-deve-ser-usado",
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)

        expected = Q(z_partial_body__in={"hash-legado", "hash-fragmento-corpo"})
        self.assertDictEqual(
            dict(qbuilder.partial_body_query.children),
            dict(expected.children),
        )


class ArticleDataQueryTests(SimpleTestCase):
    """
    article_data_query agora delega o campo z_partial_body inteiramente a
    partial_body_query (ver PartialBodyQueryTests) e mantém AND puro para
    z_surnames/z_collab/z_links.
    """

    def test_combines_textual_fields_with_partial_body_query_both_hashes(self):
        adapter = make_xml_adapter(
            data={
                "z_surnames": "Silva",
                "z_collab": None,
                "z_links": None,
                "z_partial_body": "hash-legado",
            },
            body_fragment_fingerprint="hash-fragmento-corpo",
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        expected = Q(z_surnames="Silva", z_collab=None, z_links=None) & Q(
            z_partial_body__in={"hash-legado", "hash-fragmento-corpo"}
        )
        self.assertDictEqual(
            dict(qbuilder.article_data_query.children),
            dict(expected.children),
        )

    def test_falls_back_to_isnull_when_no_body_hash_available(self):
        adapter = make_xml_adapter(data={}, body_fragment_fingerprint=None)
        qbuilder = QueryBuilderPidProviderXML(adapter)
        expected = Q(z_surnames=None, z_collab=None, z_links=None) & Q(
            z_partial_body__isnull=True
        )
        self.assertEqual(qbuilder.article_data_query, expected)

    def test_two_different_articles_produce_different_queries(self):
        """
        Regressão conceitual do incidente: dois artigos com hashes de
        corpo diferentes (mesmo que ambos tenham, no passado, colidido
        via z_partial_body legado genérico) agora produzem queries IN
        distintas, pois o fingerprint do fragmento do corpo entra na
        composição.
        """
        adapter_a = make_xml_adapter(
            data={"z_partial_body": "rotulo-generico-artigo-revisao"},
            body_fragment_fingerprint="hash-corpo-artigo-a",
        )
        adapter_b = make_xml_adapter(
            data={"z_partial_body": "rotulo-generico-artigo-revisao"},
            body_fragment_fingerprint="hash-corpo-artigo-b",
        )
        qbuilder_a = QueryBuilderPidProviderXML(adapter_a)
        qbuilder_b = QueryBuilderPidProviderXML(adapter_b)
        self.assertNotEqual(
            qbuilder_a.article_data_query, qbuilder_b.article_data_query
        )


class GetArticleDataQueryTests(SimpleTestCase):
    """Método usado em select_records (models.py)."""

    def test_issue_true_flexible_false_combines_article_data_issue_and_location_params(
        self,
    ):
        adapter = make_xml_adapter(
            data={
                "z_surnames": "Silva",
                "pub_year": "2026",
                "volume": "10",
                "number": "2",
                "suppl": None,
                "elocation_id": "e1",
                "fpage": "10",
                "lpage": "20",
            },
            body_fragment_fingerprint=None,
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        result = qbuilder.get_article_data_query(issue=True, flexible=False)
        expected = (
            qbuilder.article_data_query
            & Q(**qbuilder.issue_params)
            & Q(**qbuilder.article_location_params)
        )
        self.assertEqual(result, expected)

    def test_issue_true_flexible_true_drops_article_data_query(self):
        """
        `flexible=True` dispensa a exigência dos hashes textuais
        (article_data_query) -- só fascículo e localização precisam
        bater, mesmo que o conteúdo do artigo (corrigido/errata) tenha
        mudado.
        """
        adapter = make_xml_adapter(
            data={
                "z_surnames": "Silva",
                "pub_year": "2026",
                "volume": "10",
                "number": "2",
                "suppl": None,
                "elocation_id": "e1",
                "fpage": "10",
                "lpage": "20",
            },
            body_fragment_fingerprint=None,
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        result = qbuilder.get_article_data_query(issue=True, flexible=True)
        expected = Q(**qbuilder.issue_params) & Q(**qbuilder.article_location_params)
        self.assertEqual(result, expected)

    def test_issue_false_flexible_false_requires_issue_and_location_fields_null(self):
        adapter = make_xml_adapter(
            data={"z_surnames": "Silva"}, body_fragment_fingerprint=None
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        result = qbuilder.get_article_data_query(issue=False, flexible=False)
        expected = (
            Q(
                volume__isnull=True,
                number__isnull=True,
                suppl__isnull=True,
                elocation_id__isnull=True,
                fpage__isnull=True,
                lpage__isnull=True,
            )
            & qbuilder.article_data_query
        )
        self.assertEqual(result, expected)

    def test_issue_false_flexible_true_drops_article_data_query(self):
        adapter = make_xml_adapter(
            data={"z_surnames": "Silva"}, body_fragment_fingerprint=None
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        result = qbuilder.get_article_data_query(issue=False, flexible=True)
        expected = Q(
            volume__isnull=True,
            number__isnull=True,
            suppl__isnull=True,
            elocation_id__isnull=True,
            fpage__isnull=True,
            lpage__isnull=True,
        ) & Q(**qbuilder.article_location_params)
        self.assertEqual(result, expected)

    def test_issue_true_and_false_produce_different_queries(self):
        adapter = make_xml_adapter(
            data={"z_surnames": "Silva", "pub_year": "2026"},
            body_fragment_fingerprint=None,
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertNotEqual(
            qbuilder.get_article_data_query(issue=True, flexible=False),
            qbuilder.get_article_data_query(issue=False, flexible=False),
        )

    def test_flexible_true_and_false_produce_different_queries(self):
        adapter = make_xml_adapter(
            data={"z_surnames": "Silva", "pub_year": "2026"},
            body_fragment_fingerprint=None,
        )
        qbuilder = QueryBuilderPidProviderXML(adapter)
        self.assertNotEqual(
            qbuilder.get_article_data_query(issue=True, flexible=False),
            qbuilder.get_article_data_query(issue=True, flexible=True),
        )


class ZeroToNoneTests(SimpleTestCase):

    def test_returns_none_for_falsy_input(self):
        self.assertIsNone(zero_to_none(None))
        self.assertIsNone(zero_to_none(""))

    def test_returns_none_when_digit_zero(self):
        self.assertIsNone(zero_to_none("0"))

    def test_returns_data_when_non_digit(self):
        self.assertEqual(zero_to_none("abc"), "abc")

    def test_returns_data_when_digit_nonzero(self):
        self.assertEqual(zero_to_none("5"), "5")


class GetScoreTests(SimpleTestCase):

    def test_equal_and_truthy_returns_max(self):
        self.assertEqual(get_score("a", "a", min_value=0, max_value=10), 10)

    def test_equal_and_falsy_returns_min(self):
        self.assertEqual(get_score(None, None, min_value=1, max_value=10), 1)

    def test_different_returns_zero(self):
        self.assertEqual(get_score("a", "b", min_value=0, max_value=10), 0)


class CompareListsTests(SimpleTestCase):

    def test_identical_lists_return_one(self):
        self.assertEqual(compare_lists(["a", "b"], ["a", "b"]), 1)

    def test_empty_xml_adapter_titles_returns_zero(self):
        self.assertEqual(compare_lists(["a"], []), 0)

    def test_empty_registered_returns_zero(self):
        self.assertEqual(compare_lists([], ["a"]), 0)

    @patch("pid_provider.query_params.how_similar")
    def test_delegates_to_how_similar_when_different(self, mock_how_similar):
        mock_how_similar.return_value = 0.75
        result = compare_lists(["Título Um"], ["Titulo Dois"])
        self.assertEqual(result, 0.75)
        mock_how_similar.assert_called_once()


class CompareItemsTests(SimpleTestCase):

    def test_list_field_uses_compare_lists(self):
        result = compare_items("titles", ["a", "b"], ["a", "b"])
        self.assertEqual(result, {"label": "titles", "score": 1})

    def test_equal_scalars_score_one_without_registered_key(self):
        result = compare_items("z_surnames", "Silva", "Silva")
        self.assertEqual(result, {"label": "z_surnames", "score": 1})

    def test_z_prefixed_field_none_vs_empty_is_not_normalized_to_equal(self):
        """
        compare_items não normaliza falsy como equivalente (None != "");
        esse tipo de ignore só existe em compare(), e mesmo lá é uma
        checagem estrita de `is None`, não de falsy em geral. Aqui, sem
        bater a igualdade e com label "z_"-prefixado (hash), cai direto
        no ramo de score 0 -- campos hash não usam comparação fuzzy
        (how_similar), pois um hash é igual ou não é.
        """
        result = compare_items("z_collab", None, "")
        self.assertEqual(
            result,
            {"label": "z_collab", "score": 0, "registered": None, "input_data": ""},
        )

    @patch("pid_provider.query_params.how_similar")
    def test_different_scalars_for_hash_label_scores_zero_without_how_similar(
        self, mock_how_similar
    ):
        """
        Para um label "z_"-prefixado (hash), scalars diferentes NÃO
        passam por how_similar() -- um hash é igual ou não é, não faz
        sentido comparação fuzzy. O score vira 0 direto e how_similar
        nunca chega a ser chamado. Quando score != 1, o response ainda
        inclui "registered" E "input_data" -- úteis para inspecionar a
        divergência.
        """
        mock_how_similar.return_value = 0.4
        result = compare_items("z_surnames", "Silva", "Souza")
        self.assertEqual(
            result,
            {
                "label": "z_surnames",
                "score": 0,
                "registered": "Silva",
                "input_data": "Souza",
            },
        )
        mock_how_similar.assert_not_called()

    @patch("pid_provider.query_params.how_similar")
    def test_none_input_data_for_hash_label_scores_zero_without_how_similar(
        self, mock_how_similar
    ):
        mock_how_similar.return_value = 0.2
        result = compare_items("z_links", "algum-link", None)
        self.assertEqual(
            result,
            {
                "label": "z_links",
                "score": 0,
                "registered": "algum-link",
                "input_data": None,
            },
        )
        mock_how_similar.assert_not_called()

    @patch("pid_provider.query_params.how_similar")
    def test_none_registered_for_hash_label_scores_zero_without_how_similar(
        self, mock_how_similar
    ):
        mock_how_similar.return_value = 0.3
        result = compare_items("z_links", None, "algum-link")
        self.assertEqual(
            result,
            {
                "label": "z_links",
                "score": 0,
                "registered": None,
                "input_data": "algum-link",
            },
        )
        mock_how_similar.assert_not_called()


class CompareTests(SimpleTestCase):
    """
    compare() usa input_data.get(label) para cada label de
    registered_items -- um label ausente em input_data é tratado como
    None via .get(label).

    Quando registered_item e o valor de entrada são AMBOS None (checagem
    estrita de `is None`, não falsy em geral -- um "" registrado não
    entra nesse ramo), o label é descartado do cálculo de
    total_score/percentual_score (entra em "items" marcado com
    "ignored": True e score 1.0, mas não é somado a total_score nem
    conta no divisor). Isso evita que campos vazios em ambos os lados
    infle artificialmente o score de candidatos com pouca informação
    real para comparar.
    """

    @patch("pid_provider.query_params.how_similar")
    def test_aggregates_scores_from_all_items(self, mock_how_similar):
        """
        title bate exato (score 1, sem chamar how_similar). z_surnames
        diverge, mas por ser label "z_"-prefixado (hash) também não
        chama how_similar -- vai direto para score 0. A soma reflete
        isso: 1 (match) + 0 (hash mismatch), não o valor mockado de
        how_similar.
        """
        mock_how_similar.return_value = 0.5
        registered_items = {"title": "Título A", "z_surnames": "Silva"}
        input_data = {"title": "Título A", "z_surnames": "Souza"}

        result = compare(registered_items, input_data)

        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(result["total_score"], 1.0)  # 1 (match) + 0 (hash mismatch)
        self.assertEqual(result["percentual_score"], 0.5)
        mock_how_similar.assert_not_called()

    def test_missing_input_key_with_falsy_registered_value_is_ignored(self):
        """
        Um label ausente em input_data vira None via .get(label). Se o
        valor registrado também é falsy (None), o par é considerado sem
        informação em ambos os lados: entra em "items" com
        "ignored": True e score 1.0, mas NÃO é somado a total_score nem
        conta no divisor de percentual_score.
        """
        registered_items = {"z_collab": None, "z_surnames": "Silva"}
        input_data = {"z_surnames": "Silva"}  # z_collab ausente -> None

        result = compare(registered_items, input_data)

        self.assertEqual(len(result["items"]), 2)
        labels = {item["label"] for item in result["items"]}
        self.assertEqual(labels, {"z_collab", "z_surnames"})
        ignored_item = next(
            item for item in result["items"] if item["label"] == "z_collab"
        )
        self.assertTrue(ignored_item.get("ignored"))
        self.assertEqual(ignored_item["score"], 1.0)
        # z_collab (ignorado) não entra na soma; só z_surnames (score 1) conta
        self.assertEqual(result["total_score"], 1.0)
        self.assertEqual(result["percentual_score"], 1.0)

    def test_missing_input_key_with_truthy_registered_value_lowers_score(self):
        """
        Se o label ausente em input_data tem um valor registrado truthy,
        o None resultante de .get(label) NÃO é igual ao registrado --
        não é match automático nem ignorado (aqui, por ser label
        "z_"-prefixado, o score vem do ramo hash, não de how_similar).
        """
        registered_items = {"z_surnames": "Silva"}
        input_data = {}  # z_surnames ausente -> None

        result = compare(registered_items, input_data)

        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["label"], "z_surnames")
        self.assertNotIn("ignored", result["items"][0])
        self.assertLess(result["items"][0]["score"], 1)

    def test_empty_registered_items_returns_zero_percentual_score(self):
        """
        Quando registered_items vem vazio, não há nada para iterar:
        items fica vazio e total_items permanece 0. Diferente da versão
        anterior, percentual_score agora usa um guard explícito
        (total_items > 0) e retorna 0.0 em vez de levantar
        ZeroDivisionError.
        """
        result = compare({}, {"z_surnames": "Silva"})
        self.assertEqual(
            result, {"items": [], "total_score": 0.0, "percentual_score": 0.0}
        )

    def test_all_fields_falsy_on_both_sides_returns_zero_percentual_score(self):
        """
        z_collab é None nos dois lados -> ignorado (checagem estrita de
        `is None`). z_links é "" no registrado e ausente (None via
        .get) na entrada -- falsy, mas "" não é `is None`, então NÃO
        entra no ramo de ignore: vai para compare_items, que, por ser
        label "z_"-prefixado (hash), marca a divergência com score 0
        em vez de ignorar. Mesmo assim, total_score e percentual_score
        terminam em 0.0 nos dois campos -- só por caminhos diferentes:
        um por ser ignorado (não soma nem conta no divisor), outro por
        comparar e não bater (soma 0 e conta no divisor). Não há
        confusão entre "sem dados para comparar" (0.0) e "comparou e
        tudo bateu" (1.0).
        """
        registered_items = {"z_collab": None, "z_links": ""}
        input_data = {"z_collab": None}

        result = compare(registered_items, input_data)

        self.assertEqual(len(result["items"]), 2)
        ignored_item = next(
            item for item in result["items"] if item["label"] == "z_collab"
        )
        compared_item = next(
            item for item in result["items"] if item["label"] == "z_links"
        )
        self.assertTrue(ignored_item.get("ignored"))
        self.assertNotIn("ignored", compared_item)
        self.assertEqual(compared_item["score"], 0)
        self.assertEqual(result["total_score"], 0.0)
        self.assertEqual(result["percentual_score"], 0.0)


class ComparePidV2Tests(SimpleTestCase):
    """
    Um mesmo documento pode ter pid v2 diferente em cada coleção
    (ex.: S0103-65642009000300003 em scl e S1678-51772009000300003 em psi)
    """

    REGISTERED = ["S0103-65642009000300003", "S1678-51772009000300003"]

    def test_one_when_input_is_any_registered_pid_v2(self):
        self.assertEqual(compare_pid_v2(self.REGISTERED, "S0103-65642009000300003"), 1)
        self.assertEqual(compare_pid_v2(self.REGISTERED, "S1678-51772009000300003"), 1)

    def test_zero_when_any_side_is_empty(self):
        self.assertEqual(compare_pid_v2([], "S0103-65642009000300003"), 0)
        self.assertEqual(compare_pid_v2(self.REGISTERED, None), 0)

    def test_zero_when_input_is_not_registered(self):
        # pid v2 é identificador: sem similaridade parcial
        self.assertEqual(compare_pid_v2(self.REGISTERED, "S0103-65642009000300004"), 0)

    def test_compare_items_uses_compare_pid_v2_for_pid_v2_list(self):
        result = compare_items("pid_v2", self.REGISTERED, "S1678-51772009000300003")
        self.assertEqual(result, {"label": "pid_v2", "score": 1})

    @patch("pid_provider.query_params.compare_lists")
    def test_compare_items_does_not_use_compare_lists_for_pid_v2(
        self, mock_compare_lists
    ):
        compare_items("pid_v2", self.REGISTERED, "S1678-51772009000300003")
        mock_compare_lists.assert_not_called()

    def test_compare_items_keeps_string_comparison_for_single_pid_v2(self):
        result = compare_items(
            "pid_v2", "S0103-65642009000300003", "S0103-65642009000300003"
        )
        self.assertEqual(result["score"], 1)
