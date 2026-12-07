"""
Depósito de DOI de artigos na Crossref (equivalente às tarefas do
doi_request: triage_deposit, load_xml_from_articlemeta, prepare_document,
register_doi e request_doi_status), para vários prefixos.

O prefixo do depósito leva em conta o histórico de prefixos do periódico
(JournalDOIPrefix):

- o DOI do artigo deve ser de um prefixo que o periódico tem ou já teve; se
  não for, o depósito não é aplicável (o DOI é de outro responsável)
- entre os períodos do periódico com o prefixo do DOI, vale o que contém a
  data de publicação do artigo; se nenhum contém, vale o mais recente (com
  um aviso na linha do tempo do depósito), pois o DOI continua sendo do
  prefixo mesmo depois que o periódico muda de prefixo
- o DOI criado para artigos sem DOI (suggest_doi) usa o prefixo do periódico
  na data do depósito

Etapas: create_article_deposit (triagem e XML), submit_deposit (envio) e
check_deposit_status (resultado de cada DOI). As tarefas estão em
doi_manager.tasks.
"""
import logging
from datetime import date, timedelta

from django.conf import settings
from django.core.files.base import ContentFile
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext as _
from lxml import etree
from packtools.sps.formats import crossref

from doi_manager import choices
from doi_manager.crossref_client import (
    BATCH_STATUS_COMPLETED,
    deposit_was_received,
    parse_submission_result,
)
from doi_manager.exceptions import CrossrefPasswordError, CrossrefRequestError
from doi_manager.models import (
    CrossRefConfiguration,
    DOIDeposit,
    DOIDepositItem,
    JournalDOIPrefix,
)

LOGGER = logging.getLogger(__name__)

# período padrão da seleção do depósito automático (como o exportDOI do
# doi_request), quando o prefixo ainda não tem depósito automático
DEFAULT_AUTO_DEPOSIT_DAYS = 30


class DepositNotApplicable(Exception):
    """
    O DOI não pode ser depositado por nenhum prefixo do histórico do
    periódico
    """


def get_doi_prefix(doi):
    if doi and "/" in doi:
        return doi.split("/")[0].strip().lower()


def get_publication_date(article):
    try:
        return date(
            int(article.pub_date_year),
            int(article.pub_date_month or 1),
            int(article.pub_date_day or 1),
        )
    except (TypeError, ValueError):
        return None


def get_journal_doi_prefix_period(article, prefix):
    """
    Período do histórico do periódico com o prefixo: o que contém a data de
    publicação do artigo ou, se nenhum contém, o mais recente.
    Retorna (JournalDOIPrefix ou None, aviso ou None)
    """
    periods = JournalDOIPrefix.objects.filter(
        journal=article.journal, crossref_configuration__prefix__iexact=prefix
    ).select_related("crossref_configuration__depositor")
    pub_date = get_publication_date(article)
    if pub_date:
        period = periods.filter(JournalDOIPrefix.period_filter(pub_date, pub_date)).first()
        if period:
            return period, None
    period = periods.order_by(F("start_date").desc(nulls_last=True)).first()
    if period:
        return period, _(
            "The publication date (%(date)s) is not in the periods of the "
            "journal with the DOI prefix %(prefix)s; using %(period)s"
        ) % {"date": pub_date or "-", "prefix": prefix, "period": period}
    return None, None


def resolve_crossref_configuration(article, doi, crossref_configuration=None):
    """
    Prefixo (CrossRefConfiguration) do depósito do DOI do artigo, de acordo
    com o histórico de prefixos do periódico.
    Retorna (CrossRefConfiguration, aviso ou None); DepositNotApplicable se o
    DOI não é de um prefixo do periódico
    """
    if not article.journal_id:
        raise DepositNotApplicable(_("The article has no journal"))
    prefix = get_doi_prefix(doi)
    if not prefix:
        raise DepositNotApplicable(_("Invalid DOI: %(doi)s") % {"doi": doi})
    if crossref_configuration and (crossref_configuration.prefix or "").lower() != prefix:
        raise DepositNotApplicable(
            _("The DOI prefix (%(doi_prefix)s) does not match the prefix %(prefix)s")
            % {"doi_prefix": prefix, "prefix": crossref_configuration.prefix}
        )
    period, warning = get_journal_doi_prefix_period(article, prefix)
    if not period:
        raise DepositNotApplicable(
            _("The DOI prefix %(prefix)s is not in the DOI prefix history of the journal")
            % {"prefix": prefix}
        )
    return period.crossref_configuration, warning


def get_suggested_doi(article, deposit_date=None):
    """
    DOI para artigo sem DOI (como SUGGEST_DOI_IDENTIFICATION do doi_request):
    prefixo do periódico na data do depósito / PID v2, se o prefixo cria DOI
    """
    if not article.journal_id or not article.pid_v2:
        return None
    crossref_configuration = JournalDOIPrefix.get_crossref_configuration(
        article.journal, deposit_date or timezone.now().date()
    )
    if crossref_configuration and crossref_configuration.suggest_doi:
        return f"{crossref_configuration.prefix}/{article.pid_v2}"


def get_article_dois(article):
    return [
        value
        for value in article.doi.exclude(value__isnull=True)
        .exclude(value="")
        .values_list("value", flat=True)
    ]


def find_all(root, name):
    # o XML gerado tem namespace padrão
    return root.xpath(f"//*[local-name()='{name}']")


def build_deposit_xml(article, crossref_configuration, doi=None):
    """
    Gera o XML de depósito do artigo (packtools pipeline_crossref) com os
    dados do responsável do prefixo; doi: DOI criado para artigo sem DOI.
    Retorna (xml, doi_batch_id, DOIs do XML)
    """
    xml = crossref.pipeline_crossref(article.xmltree, data=crossref_configuration.data)
    parser = etree.XMLParser(remove_blank_text=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(xml.encode("utf-8"), parser)
    if doi:
        doi_nodes = [
            node
            for node in find_all(root, "doi")
            if etree.QName(node.getparent()).localname == "doi_data"
        ]
        if doi_nodes and not (doi_nodes[0].text or "").strip():
            doi_nodes[0].text = doi
    batch_ids = find_all(root, "doi_batch_id")
    batch_id = batch_ids[0].text if batch_ids else None
    dois = []
    for node in find_all(root, "doi"):
        if etree.QName(node.getparent()).localname != "doi_data":
            continue
        value = (node.text or "").strip()
        if value and value.lower() not in [d.lower() for d in dois]:
            dois.append(value)
    xml = etree.tostring(
        root, encoding="utf-8", xml_declaration=True, pretty_print=True
    ).decode("utf-8")
    return xml, batch_id, dois


def get_xml_schema():
    path = getattr(settings, "DOI_MANAGER_CROSSREF_XSD", None)
    if path:
        return etree.XMLSchema(etree.parse(path))


def remove_citations(xml):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(xml.encode("utf-8"), parser)
    for node in find_all(root, "citation_list"):
        node.getparent().remove(node)
    return etree.tostring(
        root, encoding="utf-8", xml_declaration=True, pretty_print=True
    ).decode("utf-8")


def validate_deposit_xml(deposit, xml, schema=None):
    """
    Valida o XML no schema da Crossref (settings.DOI_MANAGER_CROSSREF_XSD);
    se inválido, tenta sem as referências, como o doi_request.
    Retorna o XML a depositar ou None (inválido)
    """
    schema = schema or get_xml_schema()
    if schema is None:
        deposit.add_event(
            choices.EVENT_STAGE_XML,
            choices.EVENT_STATUS_INFO,
            _("XML not validated: DOI_MANAGER_CROSSREF_XSD is not configured"),
        )
        return xml

    def errors(content):
        if schema.validate(etree.fromstring(content.encode("utf-8"))):
            return None
        return "\n".join(str(e) for e in schema.error_log)

    found = errors(xml)
    if not found:
        deposit.add_event(choices.EVENT_STAGE_XML, choices.EVENT_STATUS_SUCCESS, _("XML is valid"))
        return xml
    deposit.add_event(
        choices.EVENT_STAGE_XML,
        choices.EVENT_STATUS_WARNING,
        _("XML with references is invalid; trying without references"),
        found,
    )
    xml = remove_citations(xml)
    found = errors(xml)
    if not found:
        deposit.add_event(
            choices.EVENT_STAGE_XML,
            choices.EVENT_STATUS_SUCCESS,
            _("XML without references is valid"),
        )
        return xml
    deposit.add_event(
        choices.EVENT_STAGE_XML,
        choices.EVENT_STATUS_ERROR,
        _("XML without references is also invalid"),
        found,
    )
    return None


def is_deposited(doi):
    return DOIDepositItem.objects.filter(
        doi__iexact=doi, status=choices.ITEM_STATUS_SUCCESS
    ).exists()


def is_in_progress(article):
    return DOIDeposit.objects.filter(
        article=article,
        status__in=[choices.DEPOSIT_STATUS_PREPARED, choices.DEPOSIT_STATUS_SUBMITTED],
    ).exists()


def get_main_doi(article, crossref_configuration=None):
    """
    DOI do artigo a depositar: o primeiro DOI de um prefixo do histórico do
    periódico; sem DOI, o DOI criado (suggest_doi).
    Retorna (doi, CrossRefConfiguration, aviso, se o DOI foi criado);
    DepositNotApplicable se nenhum DOI é aplicável
    """
    dois = get_article_dois(article)
    if not dois:
        doi = get_suggested_doi(article)
        if not doi:
            raise DepositNotApplicable(_("The article has no DOI"))
        found, warning = resolve_crossref_configuration(article, doi, crossref_configuration)
        return doi, found, warning, True

    messages = []
    for doi in dois:
        try:
            found, warning = resolve_crossref_configuration(
                article, doi, crossref_configuration
            )
            return doi, found, warning, False
        except DepositNotApplicable as e:
            messages.append(f"{doi}: {e}")
    raise DepositNotApplicable("; ".join(messages))


def create_article_deposit(
    article,
    user=None,
    crossref_configuration=None,
    trigger=choices.DEPOSIT_TRIGGER_MANUAL,
    skip_deposited=False,
    account=None,
):
    """
    Cria o depósito do artigo: triagem (prefixo pelo histórico do periódico)
    e XML. Retorna o depósito (status prepared se pronto para envio) ou None
    se o artigo já foi depositado (skip_deposited) ou está em depósito
    """
    try:
        doi, found, warning, suggested = get_main_doi(article, crossref_configuration)
    except DepositNotApplicable as e:
        deposit = DOIDeposit.objects.create(
            crossref_configuration=crossref_configuration,
            article=article,
            trigger=trigger,
            deposited_by=user,
            creator=user,
            status=choices.DEPOSIT_STATUS_NOT_APPLICABLE,
        )
        deposit.add_event(choices.EVENT_STAGE_TRIAGE, choices.EVENT_STATUS_WARNING, str(e)[:255], str(e))
        return deposit

    if is_in_progress(article):
        LOGGER.info("DOI deposit of %s is in progress; skipping", article)
        return None
    if skip_deposited and is_deposited(doi):
        LOGGER.info("DOI %s already deposited; skipping", doi)
        return None

    deposit = DOIDeposit.objects.create(
        crossref_configuration=found,
        article=article,
        trigger=trigger,
        deposited_by=user,
        creator=user,
        crossref_account=account,
        status=choices.DEPOSIT_STATUS_PREPARED,
    )
    deposit.add_event(
        choices.EVENT_STAGE_TRIAGE,
        choices.EVENT_STATUS_SUCCESS,
        _("DOI %(doi)s will be deposited with the prefix %(prefix)s")
        % {"doi": doi, "prefix": found.prefix},
    )
    if suggested:
        deposit.add_event(
            choices.EVENT_STAGE_TRIAGE,
            choices.EVENT_STATUS_INFO,
            _("DOI created for the article: %(doi)s") % {"doi": doi},
        )
    if warning:
        deposit.add_event(choices.EVENT_STAGE_TRIAGE, choices.EVENT_STATUS_WARNING, warning[:255], warning)

    try:
        xml, batch_id, dois = build_deposit_xml(article, found, doi if suggested else None)
    except Exception as e:
        deposit.status = choices.DEPOSIT_STATUS_FAILURE
        deposit.save()
        deposit.add_event(
            choices.EVENT_STAGE_XML,
            choices.EVENT_STATUS_ERROR,
            _("Unable to generate the deposit XML"),
            f"{type(e).__name__}: {e}",
        )
        return deposit

    xml = validate_deposit_xml(deposit, xml)
    for value in dois or [doi]:
        DOIDepositItem.objects.create(deposit=deposit, doi=value, article=article, creator=user)
    deposit.batch_id = batch_id
    if xml is None:
        deposit.status = choices.DEPOSIT_STATUS_FAILURE
        deposit.save()
        return deposit
    deposit.deposit_file.save(f"{batch_id}.xml", ContentFile(xml.encode("utf-8")), save=False)
    deposit.save()
    deposit.add_event(choices.EVENT_STAGE_XML, choices.EVENT_STATUS_SUCCESS, _("Deposit XML generated"))
    return deposit


def get_client(deposit, user=None):
    account = deposit.crossref_account or deposit.crossref_configuration.get_deposit_account(user)
    if not account:
        raise CrossrefPasswordError(_("There is no Crossref account for the deposit"))
    if deposit.crossref_account_id is None:
        deposit.crossref_account = account
        deposit.save()
    return account.get_client(deposit.crossref_configuration.crossref_server)


def fail(deposit, stage, title, detail=None):
    deposit.status = choices.DEPOSIT_STATUS_FAILURE
    deposit.save()
    deposit.add_event(stage, choices.EVENT_STATUS_ERROR, title, detail)


def submit_deposit(deposit, user=None):
    """
    Envia o XML à Crossref. Retorna True se a Crossref recebeu o arquivo.
    CrossrefRequestError (falha de comunicação) é repassada para nova
    tentativa (ver tasks.task_submit_deposit)
    """
    if deposit.status != choices.DEPOSIT_STATUS_PREPARED or not deposit.deposit_file:
        return False
    try:
        client = get_client(deposit, user)
    except CrossrefPasswordError as e:
        fail(deposit, choices.EVENT_STAGE_SUBMISSION, _("Crossref account not available"), str(e))
        return False

    deposit.add_event(choices.EVENT_STAGE_SUBMISSION, choices.EVENT_STATUS_INFO, _("Sending XML to Crossref"))
    deposit.deposit_file.open("rb")
    try:
        content = deposit.deposit_file.read()
    finally:
        deposit.deposit_file.close()
    try:
        response = client.deposit(f"{deposit.batch_id}.xml", content)
    except CrossrefRequestError as e:
        deposit.add_event(
            choices.EVENT_STAGE_SUBMISSION,
            choices.EVENT_STATUS_ERROR,
            _("Unable to connect to Crossref; the deposit will be sent again"),
            str(e),
        )
        raise

    deposit.response = response
    deposit.deposit_date = timezone.now()
    if deposit_was_received(response):
        deposit.status = choices.DEPOSIT_STATUS_SUBMITTED
        deposit.save()
        deposit.add_event(
            choices.EVENT_STAGE_SUBMISSION,
            choices.EVENT_STATUS_SUCCESS,
            _("Crossref received the deposit"),
        )
        return True
    deposit.items.update(status=choices.ITEM_STATUS_FAILURE)
    fail(deposit, choices.EVENT_STAGE_SUBMISSION, _("Crossref refused the deposit"), response)
    return False


def check_deposit_status(deposit, user=None):
    """
    Consulta o resultado do depósito e grava o resultado de cada DOI.
    Retorna True se a Crossref concluiu o processamento.
    CrossrefRequestError é repassada para nova tentativa
    """
    if deposit.status != choices.DEPOSIT_STATUS_SUBMITTED:
        return True
    try:
        client = get_client(deposit, user)
    except CrossrefPasswordError as e:
        deposit.add_event(
            choices.EVENT_STAGE_FEEDBACK,
            choices.EVENT_STATUS_ERROR,
            _("Crossref account not available"),
            str(e),
        )
        return False

    deposit.n_checks += 1
    deposit.last_checked_at = timezone.now()
    deposit.save()
    try:
        text = client.get_submission_result(deposit.batch_id)
        result = parse_submission_result(text)
    except CrossrefRequestError as e:
        deposit.add_event(
            choices.EVENT_STAGE_FEEDBACK,
            choices.EVENT_STATUS_ERROR,
            _("Unable to get the result from Crossref"),
            str(e),
        )
        raise
    except etree.XMLSyntaxError as e:
        deposit.add_event(
            choices.EVENT_STAGE_FEEDBACK,
            choices.EVENT_STATUS_ERROR,
            _("Invalid result from Crossref"),
            f"{e}\n{text[:2000]}",
        )
        return False

    if result["status"] != BATCH_STATUS_COMPLETED:
        deposit.add_event(
            choices.EVENT_STAGE_FEEDBACK,
            choices.EVENT_STATUS_INFO,
            _("Waiting for Crossref to process the deposit (%(status)s)")
            % {"status": result["status"] or "-"},
        )
        return False

    deposit.feedback = text
    deposit.submission_id = result["submission_id"] or deposit.submission_id
    deposit.save()
    for record in result["records"]:
        if not record["doi"]:
            continue
        item = deposit.items.filter(doi__iexact=record["doi"]).first()
        if item is None:
            item = DOIDepositItem(deposit=deposit, doi=record["doi"], article=deposit.article)
        item.status = record["status"]
        item.message = record["message"]
        item.is_new_registration = record["is_new_registration"]
        item.resolved_citations = [list(c) for c in record["citations"]] or None
        item.save()
        deposit.add_event(
            choices.EVENT_STAGE_FEEDBACK,
            {
                choices.ITEM_STATUS_SUCCESS: choices.EVENT_STATUS_SUCCESS,
                choices.ITEM_STATUS_WARNING: choices.EVENT_STATUS_WARNING,
            }.get(item.status, choices.EVENT_STATUS_ERROR),
            _("Crossref result for %(doi)s: %(status)s")
            % {"doi": item.doi, "status": record["crossref_status"]},
            record["message"],
        )
    deposit.update_status_from_items()
    return True


def get_articles_to_deposit(crossref_configuration, from_date=None, until_date=None):
    """
    Artigos dos periódicos do histórico do prefixo, atualizados no período,
    com DOI do prefixo (ou sem DOI, se o prefixo cria DOI)
    """
    # Evita importação circular
    from article.choices import DATA_STATUS_EXCLUSION_LIST
    from article.models import Article

    prefix = crossref_configuration.prefix
    doi_filter = Q(doi__value__istartswith=f"{prefix}/")
    if crossref_configuration.suggest_doi:
        doi_filter |= Q(doi__isnull=True)
    queryset = Article.objects.filter(
        doi_filter,
        journal__in=crossref_configuration.journal_periods.values("journal"),
    ).exclude(data_status__in=DATA_STATUS_EXCLUSION_LIST)
    if from_date:
        queryset = queryset.filter(updated__gte=from_date)
    if until_date:
        queryset = queryset.filter(updated__lte=until_date)
    return queryset.distinct()


def get_auto_deposit_from_date(crossref_configuration, now=None):
    if crossref_configuration.last_auto_deposit_at:
        return crossref_configuration.last_auto_deposit_at
    return (now or timezone.now()) - timedelta(days=DEFAULT_AUTO_DEPOSIT_DAYS)


def find_articles(identifiers):
    """
    Artigos pelos identificadores (PID v2, PID v3 ou DOI).
    Retorna (artigos, identificadores não encontrados)
    """
    # Evita importação circular
    from article.models import Article

    articles = []
    not_found = []
    for identifier in identifiers:
        article = (
            Article.objects.filter(
                Q(pid_v2=identifier) | Q(pid_v3=identifier) | Q(doi__value__iexact=identifier)
            )
            .order_by("-updated")
            .first()
        )
        if article:
            if article not in articles:
                articles.append(article)
        else:
            not_found.append(identifier)
    return articles, not_found


def get_prefixes_user_can_deposit(user):
    if not user or not user.is_authenticated:
        return CrossRefConfiguration.objects.none()
    if user.is_superuser:
        return CrossRefConfiguration.objects.all()
    return CrossRefConfiguration.objects.filter(
        crossref_accounts__users=user, crossref_accounts__is_active=True
    ).distinct()
