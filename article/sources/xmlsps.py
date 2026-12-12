from collections import Counter
from datetime import datetime
from itertools import product

from django.utils.translation import gettext_lazy as _
from packtools.sps.models.article_abstract import ArticleAbstract
from packtools.sps.models.article_and_subarticles import ArticleAndSubArticles
from packtools.sps.models.article_contribs import ArticleContribs, XMLContribs
from packtools.sps.models.article_data_availability import DataAvailability
from packtools.sps.models.article_doi_with_lang import DoiWithLang
from packtools.sps.models.article_ids import ArticleIds
from packtools.sps.models.article_license import ArticleLicense
from packtools.sps.models.article_titles import ArticleTitles
from packtools.sps.models.dates import ArticleDates
from packtools.sps.models.fig import ArticleFigs
from packtools.sps.models.formula import ArticleFormulas
from packtools.sps.models.front_articlemeta_issue import ArticleMetaIssue
from packtools.sps.models.funding_group import FundingGroup
from packtools.sps.models.graphic import Graphic, InlineGraphic, XmlGraphic
from packtools.sps.models.journal_meta import ISSN, Title
from packtools.sps.models.kwd_group import ArticleKeywords
from packtools.sps.models.tablewrap import ArticleTableWrappers
from packtools.sps.models.v2.article_toc_sections import ArticleTocSections
from packtools.sps.models.v2.related_articles import RelatedArticles
from packtools.sps.models.visual_resource_base import XmlVisualResource

from article import choices
from article.models import (
    Article,
    ArticleAffiliation,
    ArticleCount,
    ArticleCountType,
    ArticleFunding,
    ContribCollab,
    ContribPerson,
    DataAvailabilityStatement,
    DocumentAbstract,
    DocumentTitle,
)
from core.models import Language, LicenseStatement, License
from core.utils.extracts_normalized_email import extracts_normalized_email
from doi.models import DOI
from institution.models import Sponsor
from issue.models import Issue, TableOfContents, AMIssue
from issue.articlemeta.loader import load_issue_sections
from journal.models import Journal

# Researcher no longer used - replaced by ContribPerson
# from researcher.models import Affiliation, Researcher
from vocabulary.models import Keyword


def add_error(errors, function_name, error, **kwargs):
    """
    Helper para adicionar erros de forma padronizada.

    Args:
        errors: Lista de erros para adicionar o novo erro
        function_name: Nome da função onde o erro ocorreu
        error: Objeto Exception capturado
        **kwargs: Parâmetros adicionais para contexto do erro
    """
    error_dict = {
        "function": function_name,
        "error_type": error.__class__.__name__,
        "error_message": str(error),
        "timestamp": datetime.now().isoformat(),
    }
    error_dict.update(kwargs)
    errors.append(error_dict)


class FailedAttributes:
    """
    Identifica os atributos de Article que tiveram erro na carga.

    `start(attribute)` marca o início da carga de um atributo; os erros
    adicionados a `errors` até o próximo `start` (ou `names()`) são
    atribuídos a ele. Assim os erros das funções auxiliares (ex.:
    get_or_create_language chamada por create_or_update_keywords) e a
    exceção que interrompe a carga contam para o atributo em carga.
    """

    def __init__(self, errors):
        self.errors = errors
        self.attribute = None
        self.size = len(errors)
        self._names = []

    def start(self, attribute):
        self._close()
        self.attribute = attribute
        self.size = len(self.errors)

    def _close(self):
        if (
            self.attribute
            and len(self.errors) > self.size
            and self.attribute not in self._names
        ):
            self._names.append(self.attribute)

    def names(self):
        self._close()
        self.attribute = None
        self.size = len(self.errors)
        return list(self._names)


def load_article(user, pp_xml):
    """
    Carrega um artigo a partir de XML.

    Este método processa um arquivo XML de artigo científico e cria/atualiza
    todos os objetos relacionados no banco de dados, incluindo metadados,
    autores, afiliações, resumos, palavras-chave, etc.

    Args:
        user: Usuário responsável pela operação (obrigatório)
        pp_xml: Objeto PidProviderXML relacionado (obrigatório)

    Returns:
        Article: Instância do artigo processado com todos os relacionamentos
                criados. Retorna None se não foi possível processar.

    Raises:
        ValueError: Se nenhuma fonte de dados (xml, file_path ou v3) for fornecida
                   ou se o usuário não for informado

    Note:
        - Erros durante o processamento são coletados em `errors`
        - Mensagens de progresso são coletadas em `messages` e passadas
          como `detail` para `event.finish(...)`, que as persiste no evento
        - O processamento continua mesmo com falhas parciais
        - O campo article.valid indica se o processamento foi completo
    """
    article = None
    messages = [f"load article {pp_xml}"]
    errors = []
    failed = FailedAttributes(errors)

    # Validações iniciais
    if not user:
        raise ValueError("User is required")

    if not pp_xml:
        raise ValueError("load_article() requires params: pp_xml")

    xml_with_pre = pp_xml.xml_with_pre
    if not xml_with_pre:
        Article.objects.filter(pp_xml=pp_xml).exclude(
            data_status=choices.DATA_STATUS_INVALID,
        ).update(
            data_status=choices.DATA_STATUS_INVALID,
        )
        raise ValueError(f"Unable to get XML to load article from {pp_xml}")

    try:
        xmltree = xml_with_pre.xmltree
        pid_v3 = xml_with_pre.v3
        # o XML é lido do arquivo "{v3}.xml" (XMLVersion), então
        # xml_with_pre.sps_pkg_name tende a ser o nome do arquivo (pid v3);
        # o nome do pacote registrado está em pp_xml.pkg_name
        sps_pkg_name = pp_xml.pkg_name or xml_with_pre.sps_pkg_name

        messages.append(f"Pid Provider XML: {pid_v3} {sps_pkg_name}")

        failed.start(choices.LOAD_ATTRIBUTE_JOURNAL)
        journal = get_journal(xmltree=xmltree, errors=errors)
        if not journal:
            raise ValueError(
                f"Not found journal for pid provider xml: {pid_v3} {sps_pkg_name}"
            )
        failed.start(choices.LOAD_ATTRIBUTE_ISSUE)
        issue = get_issue(
            xmltree=xmltree,
            journal=journal,
            item=pid_v3,
            errors=errors,
        )
        if not issue:
            raise ValueError(
                f"Not found issue for pid provider xml: {pid_v3} {sps_pkg_name}"
            )

        # CRIAÇÃO/OBTENÇÃO DO OBJETO PRINCIPAL
        failed.start(choices.LOAD_ATTRIBUTE_ARTICLE)
        try:
            article = Article.objects.get(
                pp_xml=pp_xml,
            )
        except Article.MultipleObjectsReturned:
            article = Article.objects.filter(
                pp_xml=pp_xml,
            ).order_by("-updated").first()
        except Article.DoesNotExist:
            article = Article.create_or_update(
                user=user,
                pid_v3=pid_v3,
                sps_pkg_name=sps_pkg_name,
            )
        messages.append(f"...Article {pid_v3} {sps_pkg_name}")

        # Configurar todos os campos antes de salvar (Sugestão 9)
        article.valid = False
        # article.data_status = choices.DATA_STATUS_PENDING
        article.pp_xml = pp_xml
        article.sps_pkg_name = sps_pkg_name

        # CAMPOS SIMPLES EXTRAÍDOS DO XML
        failed.start(choices.LOAD_ATTRIBUTE_PIDS)
        set_pids(xmltree=xmltree, article=article, errors=errors)
        failed.start(choices.LOAD_ATTRIBUTE_PUB_DATE)
        set_date_pub(xmltree=xmltree, article=article, errors=errors)
        failed.start(choices.LOAD_ATTRIBUTE_LICENSE)
        set_license(user, xmltree=xmltree, article=article, errors=errors)
        failed.start(choices.LOAD_ATTRIBUTE_PAGES)
        set_first_last_page_elocation_id(
            xmltree=xmltree, article=article, errors=errors
        )
        failed.start(choices.LOAD_ATTRIBUTE_ARTICLE_TYPE)
        article.article_type = get_or_create_article_type(
            xmltree=xmltree, user=user, errors=errors
        )
        failed.start(choices.LOAD_ATTRIBUTE_PEER_REVIEW_STATS)
        add_peer_review_dates(xmltree=xmltree, article=article, errors=errors)

        # FOREIGN KEYS SIMPLES
        failed.start(choices.LOAD_ATTRIBUTE_ARTICLE)
        article.journal = journal
        article.issue = issue
        article.save()

        messages.append(
            f"Saving article {article.pid_v3} {sps_pkg_name} {xml_with_pre.main_doi}"
        )

        failed.start(choices.LOAD_ATTRIBUTE_DATA_AVAILABILITY_STATUS)
        add_data_availability_status(
            xmltree=xmltree, errors=errors, article=article, user=user
        )

        # MANY-TO-MANY (requerem que o objeto esteja salvo)
        failed.start(choices.LOAD_ATTRIBUTE_LANGUAGES)
        article.languages.set(
            get_or_create_languages(xmltree=xmltree, user=user, errors=errors)
        )

        failed.start(choices.LOAD_ATTRIBUTE_SECTIONS)
        article.sections.set(
            get_or_create_toc_sections(
                xmltree=xmltree, user=user, errors=errors, issue=article.issue
            )
        )
        failed.start(choices.LOAD_ATTRIBUTE_TITLES)
        article.titles.set(
            create_or_update_titles(
                xmltree=xmltree, user=user, item=pid_v3, errors=errors
            )
        )
        failed.start(choices.LOAD_ATTRIBUTE_ABSTRACTS)
        article.abstracts.set(
            create_or_update_abstract(
                xmltree=xmltree, user=user, article=article, item=pid_v3, errors=errors
            )
        )
        failed.start(choices.LOAD_ATTRIBUTE_KEYWORDS)
        article.keywords.set(
            create_or_update_keywords(
                xmltree=xmltree, user=user, item=pid_v3, errors=errors
            )
        )
        failed.start(choices.LOAD_ATTRIBUTE_CONTRIB_PERSONS)
        article.contrib_persons.all().delete()
        create_or_update_contrib_persons(
            xmltree=xmltree, article=article, user=user, item=pid_v3, errors=errors
        )
        failed.start(choices.LOAD_ATTRIBUTE_CONTRIB_COLLABS)
        create_or_update_contrib_collabs(
            xmltree=xmltree, article=article, user=user, item=pid_v3, errors=errors
        )
        failed.start(choices.LOAD_ATTRIBUTE_FUNDINGS)
        article.fundings.set(
            get_or_create_fundings(
                xmltree=xmltree, user=user, item=pid_v3, errors=errors
            )
        )
        failed.start(choices.LOAD_ATTRIBUTE_DOI)
        article.doi.set(get_or_create_doi(xmltree=xmltree, user=user, errors=errors))

        failed.start(choices.LOAD_ATTRIBUTE_RELATED_ARTICLES)
        add_related_articles(xmltree=xmltree, article=article, user=user, errors=errors)

        failed.start(choices.LOAD_ATTRIBUTE_COUNTS)
        create_or_update_article_counts(
            xmltree=xmltree, article=article, user=user, errors=errors
        )

        failed.start(choices.LOAD_ATTRIBUTE_LEGACY_KEYS)
        try:
            article.create_legacy_keys(user)
        except Exception as e:
            # artigo gravado; falta de chaves legadas fica registrada como
            # erro do artigo (não é marcado como completo)
            add_error(errors, "create_legacy_keys", e)
        failed.start(choices.LOAD_ATTRIBUTE_PIDS)
        if not article.pid_v2:
            raise ValueError(f"Article has no PID v2: {article.pid_v3}")

        return finish(article, errors, messages, failed.names())
    except Exception as e:
        # a exceção conta para o atributo que estava em carga
        add_error(errors, "load_article", e)
        finish(article, errors, messages, failed.names())
        raise


def finish(article, errors, messages, failed_attributes=None):
    if not article:
        return

    # substitui o resultado da carga anterior: um atributo corrigido sai da lista
    article.failed_attributes = failed_attributes or None

    detail = {}
    if errors:
        detail["errors"] = errors
    if messages:
        detail["messages"] = messages

    # atualmente o nome do campo é errors, mas reusá-lo para outros detalhes
    article.errors = detail
    if errors:
        article.save()
    else:
        article.mark_as_completed()
    return article


def add_peer_review_dates(xmltree, article, errors):
    """
    Extrai e adiciona as datas e estatísticas de peer review do XML ao artigo.

    Args:
        xmltree: Árvore XML do artigo
        article: Objeto Article para atualizar
        errors: Lista para coletar erros
    """
    try:
        dates = ArticleDates(xmltree=xmltree)

        # Obter estatísticas completas de peer review
        peer_review_stats = dates.get_peer_reviewed_stats(serialize_dates=True)

        # Armazenar estatísticas completas em JSON
        article.peer_review_stats = peer_review_stats

        # Extrair datas individuais em formato ISO
        article.preprint_dateiso = peer_review_stats.get("preprint_date")
        article.received_dateiso = peer_review_stats.get("received_date")
        article.accepted_dateiso = peer_review_stats.get("accepted_date")

        # Extrair intervalos em dias
        article.days_preprint_to_received = peer_review_stats.get(
            "days_from_preprint_to_received"
        )
        article.days_received_to_accepted = peer_review_stats.get(
            "days_from_received_to_accepted"
        )
        article.days_accepted_to_published = peer_review_stats.get(
            "days_from_accepted_to_published"
        )
        article.days_preprint_to_published = peer_review_stats.get(
            "days_from_preprint_to_published"
        )
        article.days_receive_to_published = peer_review_stats.get(
            "days_from_received_to_published"
        )

        # Extrair flags de estimativa
        article.days_preprint_to_received_estimated = peer_review_stats.get(
            "estimated_days_from_preprint_to_received"
        )
        article.days_received_to_accepted_estimated = peer_review_stats.get(
            "estimated_days_from_received_to_accepted"
        )
        article.days_accepted_to_published_estimated = peer_review_stats.get(
            "estimated_days_from_accepted_to_published"
        )
        article.days_preprint_to_published_estimated = peer_review_stats.get(
            "estimated_days_from_preprint_to_published"
        )
        article.days_receive_to_published_estimated = peer_review_stats.get(
            "estimated_days_from_received_to_published"
        )

    except Exception as e:
        add_error(errors, "add_peer_review_dates", e)


def add_data_availability_status(xmltree, errors, article, user):
    """
    Extrai a declaração de disponibilidade de dados do XML.

    Lógica de validação:
    - Valor inválido: preserva em invalid_data_availability_status e marca como "invalid"
    - Valor válido explícito: limpa invalid_data_availability_status
    - Valor ausente: mantém invalid_data_availability_status inalterado (preserva histórico)

    Args:
        xmltree: Árvore XML do artigo
        errors: Lista para coletar erros
        article: Instância do modelo Article
        user: Usuário responsável pela operação
    """
    try:
        status = None
        items = []
        xml = DataAvailability(xmltree=xmltree)
        for item in xml.items:
            status = status or item.get("specific_use")
            lang = item.get("parent_lang")
            if not lang:
                continue
            text = item.get("text")
            if not text:
                continue
            items.append({"language": lang, "text": text})

        # Valida o status extraído do XML
        if status is None:
            # Valor ausente no XML (orientação mais recente do SPS)
            article.data_availability_status = choices.DATA_AVAILABILITY_STATUS_ABSENT
            article.invalid_data_availability_status = None
        elif status not in choices.DATA_AVAILABILITY_STATUS_VALID_VALUES:
            # Valor inválido encontrado no XML
            article.invalid_data_availability_status = status
            article.data_availability_status = choices.DATA_AVAILABILITY_STATUS_INVALID
        else:
            # Valor válido explícito presente
            article.invalid_data_availability_status = None
            article.data_availability_status = status

        # SAVE OBRIGATÓRIO ANTES DE ADICIONAR OS ITENS M2M
        article.save()

        for item in items:
            DataAvailabilityStatement.create_or_update(
                user=user, article=article, **item
            )
    except Exception as e:
        add_error(errors, "add_data_availability_status", e)


def get_or_create_doi(xmltree, user, errors):
    """
    Extrai e cria objetos DOI a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        user: Usuário criador
        errors: Lista para coletar erros

    Returns:
        list: Lista de objetos DOI criados
    """
    data = []
    try:
        doi_with_lang = DoiWithLang(xmltree=xmltree).data
        for doi in doi_with_lang:
            if not doi.get("value"):
                continue
            try:
                lang = get_or_create_language(doi.get("lang"), user=user, errors=errors)
                obj = DOI.get_or_create(
                    value=doi.get("value"),
                    language=lang,
                    creator=user,
                )
                data.append(obj)
            except Exception as e:
                add_error(errors, "get_or_create_doi", e, item=doi)
    except Exception as e:
        add_error(errors, "get_or_create_doi", e)
    return data


def get_journal(xmltree, errors):
    """
    Obtém o journal a partir do XML.

    Tenta primeiro pelo título, depois pelo ISSN.

    Args:
        xmltree: Árvore XML do artigo
        errors: Lista para coletar erros

    Returns:
        Journal: Objeto Journal ou None se não encontrado
    """
    try:
        return Journal.objects.get(title=Title(xmltree=xmltree).journal_title)
    except (Journal.DoesNotExist, Journal.MultipleObjectsReturned):
        pass
    except Exception as e:
        add_error(errors, "get_journal", e)

    try:
        issn = ISSN(xmltree=xmltree)
        return Journal.get(
            issn_electronic=issn.epub,
            issn_print=issn.ppub,
        )
    except Journal.DoesNotExist:
        return None
    except Exception as e:
        add_error(errors, "get_journal", e)
        return None


def get_or_create_fundings(xmltree, user, item, errors):
    """
    Extrai e cria objetos de financiamento a partir do XML.

    Processa funding-source e award-id em combinações para criar
    objetos ArticleFunding com seus respectivos sponsors.

    Args:
        xmltree: Árvore XML do artigo
        user: Usuário criador
        item: Identificador do item (para log)
        errors: Lista para coletar erros

    Returns:
        list: Lista de objetos ArticleFunding criados

    Example:
        fundings_award_group:
        [{
            'funding-source': ['São Paulo Research Foundation', 'CAPES', 'CNPq'],
            'award-id': ['2009/53363-8, 2009/52807-0, 2009/51766-8']
        }]
    """
    data = []
    try:
        fundings_award_group = FundingGroup(xmltree=xmltree).award_groups
        if fundings_award_group:
            for fundings_award in fundings_award_group:
                results = product(
                    fundings_award.get("funding-source", []),
                    fundings_award.get("award-id", []),
                )
                for result in results:
                    try:
                        fs, award_id = result
                        if not fs or not award_id:
                            continue
                        sponsor = create_or_update_sponsor(
                            funding_name=fs, user=user, item=item, errors=errors
                        )
                        if sponsor:
                            obj = ArticleFunding.get_or_create(
                                award_id=award_id,
                                funding_source=sponsor,
                                user=user,
                            )
                            if obj:
                                data.append(obj)
                    except Exception as e:
                        add_error(
                            errors, "get_or_create_fundings", e, item=item, data=result
                        )
    except Exception as e:
        add_error(errors, "get_or_create_fundings", e, item=item)
    return data


def get_or_create_toc_sections(xmltree, user, errors, issue):
    """
    Extrai e cria seções do sumário (TOC) a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        user: Usuário criador
        errors: Lista para coletar erros

    Returns:
        list: Lista de objetos TocSection criados
    """
    data = []
    try:
        if not issue.table_of_contents.exists():
            # AMIssue criados no core (Issue.create_legacy_keys) não aceitam
            # dados do ArticleMeta; não há de onde extrair sections
            for am_issue in AMIssue.objects.filter(new_record=issue).exclude(allow_import_from_am=False):
                load_issue_sections(user, issue, am_issue=am_issue)
        toc_sections = ArticleTocSections(xmltree=xmltree).sections
        for item in toc_sections:
            section_title = item.get("section")
            if not section_title:
                continue
            try:
                issue_sections = TableOfContents.get_items_by_title(
                    issue=issue, title=section_title
                )
                if not issue_sections.exists():
                    raise TableOfContents.DoesNotExist(
                        f"Unable to find TOC section {section_title} for issue {issue}"
                    )
                for obj in issue_sections:
                    data.append(obj)
            except Exception as e:
                add_error(errors, "get_or_create_toc_sections", e, item=item)

    except Exception as e:
        add_error(errors, "get_or_create_toc_sections", e)
    return data


def set_license(user, xmltree, article, errors):
    """
    Define a licença do artigo a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        article: Objeto Article para atualizar
        errors: Lista para coletar erros
    """
    try:
        xml_licenses = ArticleLicense(xmltree=xmltree).licenses
        for xml_license in xml_licenses:
            if url := xml_license.get("link"):
                data = LicenseStatement.parse_url(url)
                article.license = License.create_or_update(
                    user=user,
                    license_type=data.get("license_type"),
                    version=data.get("license_version"),
                )
                break
    except Exception as e:
        add_error(errors, "set_license", e)


def create_or_update_keywords(xmltree, user, item, errors):
    """
    Extrai e cria palavras-chave a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        user: Usuário criador
        item: Identificador do item (para log)
        errors: Lista para coletar erros

    Returns:
        list: Lista de objetos Keyword criados
    """
    data = []
    try:
        article_keywords = ArticleKeywords(xmltree=xmltree)
        article_keywords.configure(tags_to_convert_to_html={"bold": "b"})

        for kwd in article_keywords.items:
            try:
                lang = get_or_create_language(kwd.get("lang"), user=user, errors=errors)
                obj = Keyword.create_or_update(
                    user=user,
                    vocabulary=None,
                    language=lang,
                    text=kwd.get("plain_text"),
                    html_text=kwd.get("html_text"),
                )
                data.append(obj)
            except Exception as e:
                add_error(errors, "create_or_update_keywords", e, item=item, data=kwd)
    except Exception as e:
        add_error(errors, "create_or_update_keywords", e, item=item)
    return data


def create_or_update_abstract(xmltree, user, article, item, errors):
    """
    Extrai e cria resumos do artigo a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        user: Usuário criador
        article: Objeto Article relacionado
        item: Identificador do item (para log)
        errors: Lista para coletar erros

    Returns:
        list: Lista de objetos DocumentAbstract criados
    """
    data = []
    try:
        abstract = ArticleAbstract(xmltree=xmltree)
        abstract.configure(tags_to_convert_to_html={"bold": "b", "italic": "i"})

        if xmltree.find(".//abstract") is not None:
            for ab in abstract.get_abstracts():
                if not ab:
                    continue
                try:
                    lang = get_or_create_language(
                        ab.get("lang"), user=user, errors=errors
                    )
                    obj = DocumentAbstract.create_or_update(
                        user=user,
                        article=article,
                        language=lang,
                        text=ab.get("plain_text"),
                        rich_text=ab.get("html_text"),
                    )
                    data.append(obj)
                except Exception as e:
                    add_error(
                        errors, "create_or_update_abstract", e, item=item, data=ab
                    )
    except Exception as e:
        add_error(errors, "create_or_update_abstract", e, item=item)
    return data


def create_or_update_contrib_persons(xmltree, article, user, item, errors):
    """
    Extrai e cria contribuidores (ContribPerson) a partir do XML.

    Processa informações de autores incluindo nomes, ORCID,
    afiliações e emails.

    Args:
        xmltree: Árvore XML do artigo
        article: Instância do artigo
        user: Usuário criador
        item: Identificador do item (para log)
        errors: Lista para coletar erros

    Returns:
        list: Lista de objetos ContribPerson criados
    """
    article_lang = None
    try:
        article_lang = ArticleAndSubArticles(xmltree=xmltree).main_lang
    except Exception as e:
        add_error(errors, "create_or_update_contrib_persons.get_main_lang", e)

    data = []
    try:
        authors = XMLContribs(xmltree=xmltree).contribs

        for author in authors:
            try:
                contrib_name = author.get("contrib_name", None)
                if contrib_name is None and author.get("collab"):
                    # colaboração (grupo/consórcio), registrada como
                    # ContribCollab em create_or_update_contrib_collabs
                    continue
                if contrib_name is not None:
                    given_names = contrib_name.get("given-names")
                    surname = contrib_name.get("surname")
                    suffix = contrib_name.get("suffix")
                else:
                    surname = None
                    suffix = None
                    given_names = None

                contrib_ids = author.get("contrib_ids", None)
                if contrib_ids is not None:
                    orcid = contrib_ids.get("orcid")
                else:
                    orcid = None

                affs = author.get("affs", [])
                if not affs:
                    # Create ContribPerson without affiliation
                    obj = ContribPerson.create_or_update(
                        user=user,
                        article=article,
                        given_names=given_names,
                        last_name=surname,
                        suffix=suffix,
                        orcid=orcid,
                        email=author.get("email"),
                        affiliation=None,
                    )
                    data.append(obj)
                else:
                    # When an author has multiple affiliations in XML, we create one
                    # ContribPerson record per affiliation. This is intentional as per
                    # SciELO's data model where each author-affiliation combination
                    # should be tracked separately.
                    for aff in affs:
                        raw_email = author.get("email") or aff.get("email")
                        email = extracts_normalized_email(raw_email=raw_email)

                        # Create ArticleAffiliation from XML affiliation data
                        affiliation = ArticleAffiliation.create_or_update(
                            user=user,
                            article=article,
                            raw_institution_name=aff.get("orgname"),
                            raw_level_1=aff.get("orgdiv1"),
                            raw_level_2=aff.get("orgdiv2"),
                            raw_country_name=aff.get("country_name"),
                            raw_country_code=aff.get("country_code"),
                            raw_state_name=aff.get("state"),
                            raw_city_name=aff.get("city"),
                        )

                        # Create ContribPerson with affiliation
                        obj = ContribPerson.create_or_update(
                            user=user,
                            article=article,
                            given_names=given_names,
                            last_name=surname,
                            suffix=suffix,
                            orcid=orcid,
                            email=email,
                            affiliation=affiliation,
                        )
                        data.append(obj)
            except Exception as e:
                add_error(
                    errors,
                    "create_or_update_contrib_persons",
                    e,
                    item=item,
                    author=author,
                    affiliation=author.get("affs", []),
                )
    except Exception as e:
        add_error(errors, "create_or_update_contrib_persons", e, item=item)
    return data


def create_or_update_contrib_collabs(xmltree, article, user, item, errors):
    """
    Extrai e cria colaborações (ContribCollab) a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        article: Instância do artigo
        user: Usuário criador
        item: Identificador do item (para log)
        errors: Lista para coletar erros

    Returns:
        list: Lista de objetos ContribCollab criados
    """
    data = []
    try:
        authors = ArticleContribs(xmltree=xmltree).contribs
        for author in authors:
            try:
                if collab := author.get("collab"):
                    affiliation = None
                    # Process affiliation data if present
                    # Note: ContribCollab supports only one affiliation per instance,
                    # so we use the first affiliation when multiple are present in XML
                    if affs := author.get("affs"):
                        aff = affs[0]  # Use first affiliation
                        # Create ArticleAffiliation from XML affiliation data
                        affiliation = ArticleAffiliation.create_or_update(
                            user=user,
                            article=article,
                            raw_institution_name=aff.get("orgname"),
                            raw_level_1=aff.get("orgdiv1"),
                            raw_level_2=aff.get("orgdiv2"),
                            raw_country_name=aff.get("country_name"),
                            raw_state_name=aff.get("state"),
                            raw_city_name=aff.get("city"),
                        )

                    # Create ContribCollab with affiliation
                    obj = ContribCollab.create_or_update(
                        article=article,
                        collab=collab,
                        affiliation=affiliation,
                        user=user,
                    )
                    data.append(obj)
            except Exception as e:
                add_error(
                    errors,
                    "create_or_update_contrib_collabs",
                    e,
                    item=item,
                    author=author,
                )
    except Exception as e:
        add_error(errors, "create_or_update_contrib_collabs", e, item=item)
    return data


def set_pids(xmltree, article, errors):
    """
    Define os PIDs (identificadores persistentes) do artigo.

    Args:
        xmltree: Árvore XML do artigo
        article: Objeto Article para atualizar
        errors: Lista para coletar erros
    """
    try:
        pids = ArticleIds(xmltree=xmltree).data
        if pids.get("v2") or pids.get("v3"):
            article.set_pids(pids, save=False)
    except Exception as e:
        add_error(errors, "set_pids", e)


def set_date_pub(xmltree, article, errors):
    """
    Define as datas de publicação do artigo.

    Args:
        xmltree: Árvore XML do artigo
        article: Objeto Article para atualizar
        errors: Lista para coletar erros
    """
    try:
        obj_date = ArticleDates(xmltree=xmltree)
        dates = obj_date.article_date or obj_date.collection_date
        article.set_date_pub(dates, False)
    except Exception as e:
        add_error(errors, "set_date_pub", e)


def set_first_last_page_elocation_id(xmltree, article, errors):
    """
    Define paginação e elocation-id do artigo.

    Args:
        xmltree: Árvore XML do artigo
        article: Objeto Article para atualizar
        errors: Lista para coletar erros
    """
    try:
        xml = ArticleMetaIssue(xmltree=xmltree)
        article.first_page = xml.fpage
        article.last_page = xml.lpage
        article.elocation_id = xml.elocation_id
    except Exception as e:
        add_error(errors, "set_first_last_page_elocation_id", e)


def create_or_update_titles(xmltree, user, item, errors):
    """
    Extrai e cria títulos do artigo a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        user: Usuário criador
        item: Identificador do item (para log)
        errors: Lista para coletar erros

    Returns:
        list: Lista de objetos DocumentTitle criados
    """
    data = []
    try:
        titles = ArticleTitles(
            xmltree=xmltree, tags_to_convert_to_html={"bold": "b"}
        ).article_title_list

        for title in titles:
            try:
                lang = get_or_create_language(
                    title.get("lang"), user=user, errors=errors
                )
                if title.get("plain_text") or title.get("html_text"):
                    obj = DocumentTitle.create_or_update(
                        title=title.get("plain_text"),
                        rich_text=title.get("html_text"),
                        language=lang,
                        user=user,
                    )
                    data.append(obj)
            except Exception as e:
                add_error(errors, "create_or_update_titles", e, item=item, title=title)
    except Exception as e:
        add_error(errors, "create_or_update_titles", e, item=item)
    return data


def get_or_create_article_type(xmltree, user, errors):
    """
    Obtém o tipo de artigo a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        user: Usuário (não utilizado atualmente)
        errors: Lista para coletar erros

    Returns:
        str: Tipo do artigo ou None se houver erro
    """
    try:
        return ArticleAndSubArticles(xmltree=xmltree).main_article_type
    except Exception as e:
        add_error(errors, "get_or_create_article_type", e)
        return None


def get_issue(xmltree, journal, item, errors):
    """
    Extrai e cria o fascículo (issue) a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        user: Usuário criador
        journal: Objeto Journal relacionado
        item: Identificador do item (para log)
        errors: Lista para coletar erros

    Returns:
        Issue: Objeto Issue criado ou None se houver erro
    """
    try:
        issue_data = None
        issue_data = ArticleMetaIssue(xmltree=xmltree).data
        obj = Issue.get(
            journal=journal,
            year=issue_data.get("pub_year"),
            number=issue_data.get("number"),
            volume=issue_data.get("volume"),
            supplement=issue_data.get("suppl"),
        )
        return obj
    except Exception as e:
        add_error(
            errors,
            "get_issue",
            e,
            item=item,
            issue=issue_data,
        )
        return None


def get_or_create_language(lang, user, errors):
    """
    Obtém ou cria um objeto Language.

    Args:
        lang: Código do idioma (ISO 639-1)
        user: Usuário criador
        errors: Lista para coletar erros

    Returns:
        Language: Objeto Language ou None se houver erro
    """
    try:
        obj = Language.get_or_create(code2=lang, creator=user)
        return obj
    except Exception as e:
        add_error(errors, "get_or_create_language", e, lang=lang)
        return None


def get_or_create_languages(xmltree, user, errors):
    """
    Obtém os idiomas do documento: o do article e os dos sub-articles de
    tradução. Idiomas presentes apenas em metadados (trans-title,
    trans-abstract, kwd-group etc.) não são idiomas do documento.

    Args:
        xmltree: Árvore XML do artigo
        user: Usuário criador
        errors: Lista para coletar erros

    Returns:
        list: Objetos Language, sem repetição, começando pelo idioma principal
    """
    data = []
    try:
        langs = []
        for item in ArticleAndSubArticles(xmltree=xmltree).data:
            if (
                item.get("parent_name") == "article"
                or item.get("article_type") == "translation"
            ):
                lang = item.get("lang")
                if lang and lang not in langs:
                    langs.append(lang)
        for lang in langs:
            if obj := get_or_create_language(lang, user, errors):
                data.append(obj)
    except Exception as e:
        add_error(errors, "get_or_create_languages", e)
    return data


def create_or_update_sponsor(funding_name, user, item, errors):
    """
    Cria ou atualiza um patrocinador/financiador.

    Args:
        funding_name: Nome do financiador
        user: Usuário criador
        item: Identificador do item (para log)
        errors: Lista para coletar erros

    Returns:
        Sponsor: Objeto Sponsor criado ou None se houver erro
    """
    try:
        return Sponsor.get_or_create(
            user=user,
            name=funding_name,
            acronym=None,
            level_1=None,
            level_2=None,
            level_3=None,
            location=None,
            official=None,
            is_official=None,
            url=None,
            institution_type=None,
        )
    except Exception as e:
        add_error(
            errors, "create_or_update_sponsor", e, item=item, funding_name=funding_name
        )
        return None


def add_related_articles(xmltree, article, user, errors):
    """
    Extrai e adiciona artigos relacionados a partir do XML.

    Args:
        xmltree: Árvore XML do artigo
        article: Objeto Article para adicionar os relacionamentos
        user: Usuário responsável pela operação
        errors: Lista para coletar erros
    """
    try:
        related_articles = RelatedArticles(xmltree)

        for related_article_data in related_articles.related_articles():
            try:
                # Extrair dados do artigo relacionado
                href = related_article_data.get("href")
                if not href:
                    continue

                ext_link_type = related_article_data.get("ext-link-type")
                related_type = related_article_data.get("related-article-type")

                # Adicionar relacionamento ao artigo
                article.add_related_article(
                    user=user,
                    href=href,
                    ext_link_type=ext_link_type,
                    related_type=related_type,
                )

            except Exception as e:
                add_error(
                    errors,
                    "add_related_articles.process_item",
                    e,
                    related_article_data=related_article_data,
                )

    except Exception as e:
        add_error(errors, "add_related_articles", e)


class GraphicWithNode(Graphic):
    @property
    def data(self):
        data = super().data
        data["node"] = self.node
        return data


class InlineGraphicWithNode(InlineGraphic):
    @property
    def data(self):
        data = super().data
        data["node"] = self.node
        return data


class XmlGraphicWithNode(XmlGraphic):
    def __init__(self, xmltree):
        resource_types = [
            ("graphic", GraphicWithNode),
            ("inline-graphic", InlineGraphicWithNode),
        ]
        XmlVisualResource.__init__(self, xmltree, resource_types=resource_types)


def count_items_by_parent_lang(items, count_type, counter):
    for item in items:
        counter[(count_type, item.get("parent_lang") or None)] += 1

def count_graphics_and_inline_graphics(xmltree, counter):
    """
    Conta graphics e inline-graphics por idioma do artigo,
    ignorando graphics que são descendentes de fig/table-wrap.
    """
    for item in XmlGraphicWithNode(xmltree).data:
        tag = item.get("tag")
        lang = item.get("parent_lang") or None
        if tag == ArticleCountType.TYPE_INLINE_GRAPHIC:
            counter[(ArticleCountType.TYPE_INLINE_GRAPHIC, lang)] += 1
        elif tag == ArticleCountType.TYPE_GRAPHIC:
            node = item.get("node")
            if node is not None and any(
                ancestor.tag in ("fig", "table-wrap") for ancestor in node.iterancestors()
            ):
                continue
            counter[(ArticleCountType.TYPE_GRAPHIC, lang)] += 1

def count_visual_and_formula_items(xmltree):
    """
    Conta fig, table-wrap, fórmulas e graphics por idioma do article/sub-article.
    """
    counter = Counter()
    count_items_by_parent_lang(
        items=ArticleFigs(xmltree).get_all_figs,
        count_type=ArticleCountType.TYPE_FIG,
        counter=counter,
    )
    count_items_by_parent_lang(
        items=ArticleTableWrappers(xmltree).get_all_table_wrappers,
        count_type=ArticleCountType.TYPE_TABLE_WRAP,
        counter=counter,
    )
    formulas = ArticleFormulas(xmltree)
    count_items_by_parent_lang(
        items=formulas.disp_formula_items,
        count_type=ArticleCountType.TYPE_DISP_FORMULA,
        counter=counter,
    )
    count_items_by_parent_lang(
        items=formulas.inline_formula_items,
        count_type=ArticleCountType.TYPE_INLINE_FORMULA,
        counter=counter,
    )
    count_graphics_and_inline_graphics(xmltree, counter)

    return counter


def create_or_update_article_counts(xmltree, article, user, errors):
    """
    Substitui os totais visuais/fórmulas do artigo a partir do xmltree.
    """
    counter = count_visual_and_formula_items(xmltree)
    kept_ids = []
    for (count_type_code, lang), count in counter.items():
        language = get_or_create_language(lang, user, errors) if lang else None
        if lang and not language:
            add_error(
                errors,
                "create_or_update_article_counts",
                ValueError(f"Missing language for {count_type_code}"),
                count_type=count_type_code,
                lang=lang,
            )
        count_type, _ = ArticleCountType.objects.get_or_create(code=count_type_code)
        article_count, _ = ArticleCount.objects.update_or_create(
            article=article,
            count_type=count_type,
            language=language,
            defaults={"count": count},
        )
        kept_ids.append(article_count.pk)
    article.counts.exclude(pk__in=kept_ids).delete()
