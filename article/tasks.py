import logging
import sys
from functools import partial

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from article import controller
from article.controller import ArticleIteratorBuilder
from article.models import AMArticle, Article, ArticleFormat, ArticleSource
from article.report import unavailable_items
from article.sources.preprint import harvest_preprints
from article.sources.xmlsps import load_article
from collection.models import Collection
from config import celery_app
from core.models import License
from core.utils.extracts_normalized_email import extracts_normalized_email
from core.utils.utils import _get_user
from journal.models import Journal
from pid_provider.models import PidProviderXML
from researcher.models import ResearcherIdentifier
from tracker.execution import (
    queue_is_full,
    send_waiting_for_broker,
    start_resumable,
    task_options,
)
from tracker.models import UnexpectedEvent

User = get_user_model()


@celery_app.task()
def load_funding_data(user, file_path):
    """
    Carrega dados de financiamento a partir de um arquivo CSV ou similar.

    Processa um arquivo de dados de financiamento e carrega as informações
    no banco de dados, associando-as aos artigos correspondentes.

    Args:
        user (int): ID do usuário que está executando a tarefa
        file_path (str): Caminho absoluto para o arquivo contendo dados de financiamento

    Returns:
        None

    Side Effects:
        - Lê arquivo de financiamento do sistema de arquivos
        - Cria/atualiza registros de financiamento no banco
        - Registra logs de processamento e erros

    Notes:
        - Utiliza controller.read_file para processamento
        - O formato do arquivo deve seguir o padrão esperado pelo sistema
    """
    user = User.objects.get(pk=user)

    controller.read_file(user, file_path)


@celery_app.task(bind=True, name=_("load_preprints"))
def load_preprint(self, user_id, oai_pmh_preprint_uri):
    """
    Coleta e carrega preprints de um endpoint OAI-PMH específico.

    Conecta-se a um servidor OAI-PMH para coletar metadados de preprints
    e carregá-los no sistema para posterior processamento.

    Args:
        self: Instância da tarefa Celery
        user_id (int): ID do usuário executando a tarefa (obrigatório)
        oai_pmh_preprint_uri (str): URI do endpoint OAI-PMH para coleta (obrigatório)

    Returns:
        None

    Side Effects:
        - Conecta ao endpoint OAI-PMH especificado
        - Coleta metadados de preprints disponíveis
        - Cria/atualiza registros de preprints no banco
        - Registra logs de processamento e eventuais erros

    Todo:
        - Implementar filtro para não coletar todos os registros sempre
        - Adicionar suporte a coleta incremental por data

    Examples:
        # Coletar preprints de repositório específico
        load_preprint.delay(
            user_id=1,
            oai_pmh_preprint_uri="http://repo.example.com/oai/request"
        )

    Notes:
        - Utiliza harvest_preprints para o processamento efetivo
        - A coleta completa pode ser demorada em repositórios grandes
    """
    user = User.objects.get(pk=user_id)
    ## fazer filtro para não coletar tudo sempre
    harvest_preprints(oai_pmh_preprint_uri, user)


@celery_app.task(bind=True)
def task_convert_xml_to_other_formats_for_articles(
    self, user_id=None, username=None, from_date=None, force_update=False
):
    """
    Dispara conversão de XML para outros formatos para todos os artigos com SPS package.

    Itera por todos os artigos que possuem sps_pkg_name e dispara
    tarefas individuais de conversão para cada um.

    Args:
        self: Instância da tarefa Celery
        user_id (int, optional): ID do usuário executando a tarefa
        username (str, optional): Nome do usuário executando a tarefa
        from_date (str, optional): Data inicial para filtrar artigos (não implementado)
        force_update (bool, optional): Força reprocessamento mesmo se já convertido

    Returns:
        None

    Side Effects:
        - Dispara múltiplas subtarefas convert_xml_to_other_formats
        - Registra UnexpectedEvent em caso de erro
        - Processa todos os artigos com sps_pkg_name

    Examples:
        # Converter todos os artigos
        task_convert_xml_to_other_formats_for_articles.delay(
            user_id=1,
            force_update=True
        )
    """
    try:
        user = _get_user(self.request, username, user_id)

        for item in Article.objects.filter(sps_pkg_name__isnull=False).iterator():
            try:
                convert_xml_to_other_formats.apply_async(
                    kwargs={
                        "user_id": user.id,
                        "username": user.username,
                        "item_id": item.id,
                        "force_update": force_update,
                    }
                )
            except Exception as exception:
                exc_type, exc_value, exc_traceback = sys.exc_info()
                UnexpectedEvent.create(
                    exception=exception,
                    exc_traceback=exc_traceback,
                    detail={
                        "task": "article.tasks.task_convert_xml_to_other_formats_for_articles",
                        "item": str(item),
                    },
                )
    except Exception as exception:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            exception=exception,
            exc_traceback=exc_traceback,
            detail={
                "task": "article.tasks.task_convert_xml_to_other_formats_for_articles",
            },
        )


@celery_app.task(bind=True)
def convert_xml_to_other_formats(
    self, user_id=None, username=None, item_id=None, force_update=None
):
    """
    Converte XML de um artigo específico para outros formatos (HTML, PDF, etc.).

    Verifica se o artigo já possui formatos gerados e, caso necessário,
    gera os formatos a partir do XML SPS armazenado.

    Args:
        self: Instância da tarefa Celery
        user_id (int, optional): ID do usuário executando a tarefa
        username (str, optional): Nome do usuário executando a tarefa
        item_id (int): ID do artigo a ser processado (obrigatório)
        force_update (bool, optional): Força regeneração mesmo se já existe

    Returns:
        None

    Side Effects:
        - Cria/atualiza registros ArticleFormat
        - Gera arquivos HTML, PDF e outros formatos
        - Registra logs de processamento

    Notes:
        - Pula processamento se ArticleFormat já existe e force_update=False
        - Utiliza ArticleFormat.generate_formats para conversão
    """
    user = _get_user(self.request, username, user_id)

    try:
        article = Article.objects.get(pk=item_id)
    except Article.DoesNotExist:
        logging.info(f"Not found {item_id}")
        return

    done = False
    try:
        article_format = ArticleFormat.objects.get(article=article)
        done = True
    except ArticleFormat.MultipleObjectsReturned:
        done = True
    except ArticleFormat.DoesNotExist:
        done = False

    if not done or force_update:
        ArticleFormat.generate_formats(user, article=article)


@celery_app.task(bind=True)
def transfer_license_statements_fk_to_article_license(
    self, user_id=None, username=None
):
    """
    Migra informações de licença de license_statements para o campo license.

    Processa artigos que não possuem license mas têm license_statements,
    transferindo as informações para o campo direto license.

    Args:
        self: Instância da tarefa Celery
        user_id (int, optional): ID do usuário executando a tarefa
        username (str, optional): Nome do usuário executando a tarefa

    Returns:
        None

    Side Effects:
        - Atualiza campo license em artigos
        - Cria registros License se necessário
        - Executa bulk_update para otimizar performance
        - Registra logs de processamento

    Notes:
        - Processa apenas artigos com license=None
        - Usa o primeiro license_statement como referência
        - Cria License automaticamente se não existir
    """
    user = _get_user(self.request, username, user_id)
    articles_to_update = []
    for instance in Article.objects.filter(license__isnull=True):
        if not instance.license_statements.exists():
            continue

        first = instance.license_statements.first()
        instance.license = first.license
        if not instance.license and first.data:
            data = first.data
            instance.license = License.create_or_update(
                user,
                license_type=data.get("license_type"),
                version=data.get("license_version"),
            )

        if not instance.license:
            continue
        instance.updated_by = user
        articles_to_update.append(instance)

    if articles_to_update:
        Article.objects.bulk_update(articles_to_update, ["license", "updated_by"])


def get_researcher_identifier_unnormalized():
    """
    Retorna identificadores de e-mail que não seguem formato padrão RFC 5322.

    Filtra objetos ResearcherIdentifier que possuem source_name="EMAIL"
    mas cujo campo identifier não corresponde ao padrão de e-mail válido.

    Returns:
        QuerySet: Queryset de ResearcherIdentifier com e-mails mal formatados

    Notes:
        - Usa regex para identificar e-mails fora do padrão
        - Utilizada pela tarefa normalize_stored_email para identificar registros a corrigir
        - Regex verifica formato básico: usuario@dominio.extensao
    """
    return ResearcherIdentifier.objects.filter(source_name="EMAIL").exclude(
        identifier__regex=r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
    )


@celery_app.task(bind=True)
def normalize_stored_email(
    self,
):
    """
    Normaliza e corrige endereços de e-mail mal formatados no banco de dados.

    Busca identificadores de pesquisadores do tipo EMAIL que não seguem
    o padrão RFC 5322 e aplica normalização para corrigir formatos inválidos.

    Args:
        self: Instância da tarefa Celery

    Returns:
        None

    Side Effects:
        - Identifica e-mails com formato inválido usando regex
        - Aplica normalização através de extracts_normalized_email
        - Executa bulk_update para otimizar performance em lotes

    Examples:
        # Executar normalização de e-mails
        normalize_stored_email.delay()

    Notes:
        - Processa apenas ResearcherIdentifier com source_name="EMAIL"
        - Usa regex para identificar e-mails que não seguem formato padrão
        - Operação é idempotente - pode ser executada múltiplas vezes
        - Performance otimizada com bulk_update para grandes volumes

    See Also:
        - get_researcher_identifier_unnormalized(): Função auxiliar para filtros
        - extracts_normalized_email(): Função de normalização de e-mails
    """
    updated_list = []
    re_identifiers = get_researcher_identifier_unnormalized()

    for re_identifier in re_identifiers:
        email = extracts_normalized_email(raw_email=re_identifier.identifier)
        if email:
            re_identifier.identifier = email
            updated_list.append(re_identifier)

    ResearcherIdentifier.objects.bulk_update(updated_list, ["identifier"])


@celery_app.task(bind=True)
def task_export_articles_to_articlemeta(
    self,
    collection_acron_list=None,
    journal_acron_list=None,
    year_of_publication=None,
    from_pub_year=None,
    until_pub_year=None,
    from_date=None,
    until_date=None,
    days_to_go_back=None,
    force_update=None,
    user_id=None,
    username=None,
):
    """
    Exporta artigos em lote para a base de dados ArticleMeta com filtros flexíveis.

    Processa e exporta múltiplos artigos para o sistema ArticleMeta baseado
    em critérios de filtragem por coleção, periódico, ano ou data.

    Args:
        self: Instância da tarefa Celery
        collection_acron_list (list, optional): Lista de acrônimos de coleções
        journal_acron_list (list, optional): Lista de acrônimos de periódicos
        year_of_publication (int, optional): Ano específico de publicação
        from_pub_year (int, optional): Ano inicial para filtro de publicação
        until_pub_year (int, optional): Ano final para filtro de publicação
        from_date (str, optional): Data inicial para filtro (formato ISO)
        until_date (str, optional): Data final para filtro (formato ISO)
        days_to_go_back (int, optional): Número de dias para retroceder da data atual
        force_update (bool, optional): Força reprocessamento mesmo se já exportado
        user_id (int, optional): ID do usuário executando a tarefa
        username (str, optional): Nome do usuário executando a tarefa

    Returns:
        dict: Resultado da operação com estatísticas de processamento

    Side Effects:
        - Exporta múltiplos artigos para ArticleMeta
        - Atualiza status de exportação dos artigos
        - Registra UnexpectedEvent em caso de erro

    Examples:
        # Exportar por coleção e período
        task_export_articles_to_articlemeta.delay(
            collection_acron_list=["scl", "arg"],
            from_pub_year=2023,
            until_pub_year=2024
        )

        # Exportar artigos dos últimos 7 dias
        task_export_articles_to_articlemeta.delay(
            days_to_go_back=7,
            force_update=True
        )

    Notes:
        - Utiliza controller.bulk_export_articles_to_articlemeta internamente
        - Pode processar grandes volumes de dados
    """
    try:
        user = _get_user(self.request, username=username, user_id=user_id)

        result = controller.bulk_export_articles_to_articlemeta(
            user,
            collection_acron_list=collection_acron_list,
            journal_acron_list=journal_acron_list,
            from_pub_year=from_pub_year,
            until_pub_year=until_pub_year,
            from_date=from_date,
            until_date=until_date,
            days_to_go_back=days_to_go_back,
            force_update=force_update,
        )

        return result

    except Exception as e:
        exc_type, exc_value, exc_traceback = sys.exc_info()

        UnexpectedEvent.create(
            action="task_export_articles_to_articlemeta",
            item="",
            exception=e,
            exc_traceback=exc_traceback,
            detail={
                "collection_acron_list": collection_acron_list,
                "journal_acron_list": journal_acron_list,
                "year_of_publication": year_of_publication,
                "from_pub_year": from_pub_year,
                "until_pub_year": until_pub_year,
                "from_date": str(from_date) if from_date else None,
                "until_date": str(until_date) if until_date else None,
                "days_to_go_back": days_to_go_back,
                "force_update": force_update,
                "user_id": user_id,
                "username": username,
                "task_id": self.request.id if hasattr(self.request, "id") else None,
            },
        )

        # Re-raise para que o Celery possa tratar a exceção adequadamente
        raise


@celery_app.task(bind=True)
def task_export_article_to_articlemeta(
    self,
    pid_v3=None,
    collection_acron_list=None,
    force_update=True,
    user_id=None,
    username=None,
):
    """
    Exporta um artigo específico para a base de dados ArticleMeta.

    Processa e exporta um único artigo identificado pelo PID v3
    para o sistema ArticleMeta, com controle de atualizações forçadas.

    Args:
        self: Instância da tarefa Celery
        pid_v3 (str, optional): PID v3 do artigo a exportar (obrigatório)
        collection_acron_list (list, optional): Lista de acrônimos de coleções para filtro
        force_update (bool): Força reexportação mesmo se já exportado
        user_id (int, optional): ID do usuário executando a tarefa
        username (str, optional): Nome do usuário executando a tarefa

    Returns:
        bool: True se exportação foi bem-sucedida, False caso contrário

    Side Effects:
        - Exporta artigo específico para ArticleMeta
        - Atualiza status de exportação do artigo
        - Registra UnexpectedEvent em caso de erro

    Raises:
        ValueError: Se pid_v3 não for fornecido
        Article.DoesNotExist: Se artigo com o PID não for encontrado

    Examples:
        # Exportar artigo específico
        task_export_article_to_articlemeta.delay(
            pid_v3="S1234-56782024000100001",
            force_update=True
        )

    Notes:
        - Utiliza controller.export_article_to_articlemeta internamente
        - Requer que o artigo exista na base local antes da exportação
    """
    item = pid_v3 or ""

    try:
        if not pid_v3:
            raise ValueError("task_export_article_to_articlemeta requires pid_v3")

        article = Article.objects.get(
            pid_v3=pid_v3,
            valid=True,
            is_classic_public=True,
        )
        item = str(article)

        user = _get_user(self.request, username=username, user_id=user_id)

        return controller.export_article_to_articlemeta(
            user,
            article,
            collection_acron_list=collection_acron_list,
            force_update=force_update,
        )
    except Article.DoesNotExist as exception:
        return False

    except Exception as exception:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            action="article.tasks.task_export_article_to_articlemeta",
            item=item,
            exception=exception,
            exc_traceback=exc_traceback,
            detail={
                "collection_acron_list": collection_acron_list,
                "pid_v3": pid_v3,
                "force_update": force_update,
            },
        )


@celery_app.task(bind=True)
def task_fix_article_status(
    self,
    username=None,
    user_id=None,
    collection_acron_list=None,
    journal_acron_list=None,
    journal_id=None,
    mark_as_invalid=False,
    mark_as_public=False,
    mark_as_duplicated=False,
    deduplicate=False,
):
    """
    Marca artigos com diferentes status baseado em filtros de coleções e periódicos.

    Aceita filtros por lista de coleções/periódicos ou um journal_id direto.
    Itera pelos periódicos correspondentes e aplica as operações de marcação.

    Args:
        self: Instância da tarefa Celery
        username (str, optional): Nome do usuário executando a tarefa
        user_id (int, optional): ID do usuário executando a tarefa
        collection_acron_list (list, optional): Lista de acrônimos de coleções
        journal_acron_list (list, optional): Lista de acrônimos de periódicos
        journal_id (int, optional): ID direto de um periódico específico
        mark_as_invalid (bool): Se True, marca artigos como invalid
        mark_as_public (bool): Se True, marca artigos como public
        mark_as_duplicated (bool): Se True, marca artigos como duplicated
        deduplicate (bool): Se True, marca artigos como deduplicated

    Returns:
        dict: Resumo da operação com contadores

    Side Effects:
        - Altera status de artigos no banco
        - Registra UnexpectedEvent em caso de erro

    Examples:
        task_fix_article_status.delay(
            collection_acron_list=["scl"],
            mark_as_invalid=True,
            mark_as_public=True,
        )

        task_fix_article_status.delay(
            journal_id=42,
            deduplicate=True,
        )
    """
    try:
        user = _get_user(self.request, username=username, user_id=user_id)

        operations = {
            "invalid": mark_as_invalid,
            "public": mark_as_public,
            "duplicated": mark_as_duplicated,
            "deduplicated": deduplicate,
        }

        if not any(operations.values()):
            raise ValueError("At least one marking operation must be specified")

        # Determinar lista de journal_ids a processar
        if journal_id:
            journal_id_list = [journal_id]
        else:
            journal_id_list = Journal.get_ids(collection_acron_list, journal_acron_list)

        journals_processed = 0

        for jid in journal_id_list:
            if Article.objects.filter(journal_id=jid).count() == 0:
                continue

            if mark_as_invalid:
                Article.mark_items_as_invalid(journal_id=jid)

            if mark_as_public:
                Article.mark_items_as_public(journal_id=jid)

            if mark_as_duplicated or deduplicate:
                Article.deduplicate_items(
                    user,
                    journal_id=jid,
                    mark_as_duplicated=mark_as_duplicated,
                    deduplicate=deduplicate,
                )

            journals_processed += 1

        return {
            "status": "success",
            "journals_processed": journals_processed,
            "operations": {k: v for k, v in operations.items() if v},
            "filters": {
                "collections": collection_acron_list,
                "journals": journal_acron_list,
                "journal_id": journal_id,
            },
        }

    except Exception as e:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            exception=e,
            exc_traceback=exc_traceback,
            detail={
                "task": "task_fix_article_status",
                "collection_acron_list": collection_acron_list,
                "journal_acron_list": journal_acron_list,
                "journal_id": journal_id,
                "operations": {
                    "mark_as_invalid": mark_as_invalid,
                    "mark_as_public": mark_as_public,
                    "mark_as_duplicated": mark_as_duplicated,
                    "deduplicate": deduplicate,
                },
            },
        )
        raise


@celery_app.task(bind=True)
def task_check_article_availability(
    self,
    user_id=None,
    username=None,
    article_id=None,
    collection_acron_list=None,
    timeout=None,
    is_activate=None,
    force_update=False,
):
    """
    Verifica e atualiza o status de disponibilidade de um artigo específico.

    Executa verificações de URLs, assets e outros recursos do artigo
    para determinar se está completamente disponível online.

    Args:
        self: Instância da tarefa Celery
        user_id (int, optional): ID do usuário executando a tarefa
        username (str, optional): Nome do usuário executando a tarefa
        article_id (int, optional): ID do artigo a verificar (obrigatório)
        collection_acron_list (list, optional): Lista de acrônimos de coleções para filtro
        timeout (int, optional): Timeout em segundos para verificações HTTP
        is_activate (bool, optional): Se deve ativar artigo após verificação
        force_update (bool): Força nova verificação mesmo se recente

    Returns:
        None

    Side Effects:
        - Atualiza status de disponibilidade do artigo
        - Verifica URLs de assets (PDF, HTML, etc.)
        - Registra timestamps de última verificação
        - Registra UnexpectedEvent em caso de erro

    Notes:
        - Utiliza Article.check_availability para executar verificações
        - Pode ser utilizada para monitoramento de saúde dos artigos
    """
    try:
        user = _get_user(self.request, username, user_id)
        article = Article.objects.get(id=article_id)
        for collection in _select_article_collections(article, collection_acron_list):
            article.check_availability(
                user,
                force_update=force_update,
                timeout=timeout,
                collection=collection,
            )
    except Exception as exception:
        logging.exception(f"Error processing article ID {article_id}: {str(exception)}")
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            exception=exception,
            exc_traceback=exc_traceback,
            detail={
                "task": "article.tasks.task_check_article_availability",
                "article_id": article_id,
                "collection_acron_list": collection_acron_list,
                "timeout": timeout,
                "is_activate": is_activate,
                "force_update": force_update,
            },
        )


@celery_app.task(bind=True)
def task_recheck_article_availability(
    self,
    username=None,
    user_id=None,
    days=30,
    collection_acron_list=None,
    journal_acron_list=None,
    from_pub_year=None,
    until_pub_year=None,
    pub_year_list=None,
    limit=None,
    timeout=None,
):
    """
    Verifica novamente a disponibilidade dos artigos cuja verificação (por
    coleção) foi feita há mais de ``days`` dias e gera um relatório (CSV em
    ReportCSV) das URLs indisponíveis dos itens verificados.

    Args:
        days: idade mínima, em dias, da verificação a refazer
        collection_acron_list / journal_acron_list: filtros opcionais
        from_pub_year / until_pub_year: intervalo (inclusivo) do ano de
            publicação do artigo (Article.pub_date_year)
        pub_year_list: alternativa ao intervalo, anos específicos
            (ex.: [2001, 2010, 2025])
        limit: máximo de pares (artigo, coleção) por execução, dos mais
            antigos para os mais recentes
        timeout: timeout (segundos) da consulta de cada URL

    Returns:
        dict com totais (pares selecionados, verificados, ignorados, com
        falha e itens indisponíveis) e id do ReportCSV (None se não houve
        pares a verificar)
    """
    params = {
        "days": days,
        "collection_acron_list": collection_acron_list,
        "journal_acron_list": journal_acron_list,
        "from_pub_year": from_pub_year,
        "until_pub_year": until_pub_year,
        "pub_year_list": pub_year_list,
        "limit": limit,
        "timeout": timeout,
    }
    try:
        user = _get_user(self.request, username=username, user_id=user_id)
        return unavailable_items.generate_report(user, **params)
    except Exception as e:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            action="article.tasks.task_recheck_article_availability",
            item=str(days),
            exception=e,
            exc_traceback=exc_traceback,
            detail=params,
        )
        raise


def _send_to_pipeline(task_exec, item, kwargs):
    """
    Envia um artigo ao pipeline, esperando o broker se estiver fora do ar. Um
    problema com o artigo é registrado em ``task_exec`` e não interrompe o laço.
    """
    with task_exec.recording_errors(item=item):
        send_waiting_for_broker(
            task_process_article_pipeline.apply_async,
            on_recovery=task_exec.add_event,
            kwargs=kwargs,
            # sem isso, a mensagem leva os parâmetros duas vezes
            kwargsrepr=item,
        )
        task_exec.total_processed += 1


@celery_app.task(**task_options())
def task_harvest_articles(
    self,
    username=None,
    user_id=None,
    collection_acron_list=None,
    journal_acron_list=None,
    from_date=None,
    until_date=None,
    force_update=None,
    export_to_articlemeta=False,
    auto_solve_pid_conflict=None,
    limit=None,
    timeout=None,
    opac_url=None,
    stop=None,
    checkpoint=None,
    parent_execution_id=None,
):
    """
    Coleta os documentos do OPAC ou do ArticleMeta e despacha cada um para
    ``task_process_article_pipeline``.

    - A execução fica registrada no ``TaskTracker`` (ver
      ``tracker.execution``): parâmetros, progresso, problemas encontrados e
      resultado.
    - Um problema numa página ou num documento é registrado e a coleta
      continua.
    - Retomável (ver ``tracker.execution.resumable``): ao passar do
      orçamento de tempo, a coleta para entre duas páginas, grava o ponto de
      parada de cada harvester (``checkpoint["harvest"]``) no
      ``TaskTracker`` e agenda a
      continuação, ligada a esta execução (``parent_execution_id``). O
      ``SoftTimeLimitExceeded`` também gera continuação, a partir da última
      página completa.
    - Se o broker (Redis) ficar fora do ar, a coleta espera ele voltar; se
      demorar demais, é interrompida na página em curso, sem perdê-la.
    - Se a fila do pipeline estiver cheia (``MAX_QUEUE_LENGTH``), a coleta
      para entre duas páginas e a continuação vai para o fim da fila.
    - Se a execução for interrompida (inclusive pela recusa da
      continuação), o erro também vai para ``UnexpectedEvent`` e segue
      adiante.
    """
    item = "-".join((collection_acron_list or []) + (journal_acron_list or []))
    task_exec, resumption = start_resumable(self, locals(), item=item, reraise=True)
    try:
        with resumption.running():
            user = _get_user(self.request, username=username, user_id=user_id)

            common_kwargs = {
                "user_id": user.id,
                "username": user.username,
                "force_update": force_update,
                "export_to_articlemeta": export_to_articlemeta,
                "auto_solve_pid_conflict": auto_solve_pid_conflict,
                "timeout": timeout,
            }

            builder = ArticleIteratorBuilder(
                user=user,
                collection_acron_list=collection_acron_list,
                journal_acron_list=journal_acron_list,
                from_date=from_date,
                until_date=until_date,
                force_update=force_update,
                limit=limit,
                timeout=timeout,
                opac_url=opac_url,
                stop=stop,
                on_error=task_exec.add_exception,
                should_stop=resumption.should_stop,
                checkpoint=resumption.state.get("harvest"),
            )
            resumption.keep("harvest", builder.get_checkpoint)
            resumption.stop_when(
                "queue_full", partial(queue_is_full, task_process_article_pipeline)
            )

            for item_kwargs in builder.from_harvest():
                if item_kwargs is None:
                    continue
                document = (
                    f"{item_kwargs.get('collection_acron')} {item_kwargs.get('pid')}"
                )
                _send_to_pipeline(task_exec, document, {**item_kwargs, **common_kwargs})
                resumption.step()

            resumption.finish()
    except Exception as e:
        UnexpectedEvent.create(
            action="task_harvest_articles",
            item=item,
            exception=e,
            exc_traceback=e.__traceback__,
            detail={**resumption.kwargs, "progress": resumption.progress()},
        )
        raise


@celery_app.task(**task_options())
def task_dispatch_articles(
    self,
    username=None,
    user_id=None,
    # --- filtros comuns ---
    collection_acron_list=None,
    journal_acron_list=None,
    from_pub_year=None,
    until_pub_year=None,
    from_date=None,
    until_date=None,
    force_update=None,
    export_to_articlemeta=False,
    auto_solve_pid_conflict=None,
    # --- ativa pid_provider ---
    proc_status_list=None,
    # --- ativa article ---
    data_status_list=None,
    # restringe article aos com erro na carga destes atributos
    failed_attribute_list=None,
    # --- ativa article_source ---
    article_source_status_list=None,
    # --- timeout (segundos) para baixar XML e verificar disponibilidade ---
    timeout=None,
    # --- retomada ---
    checkpoint=None,
    parent_execution_id=None,
):
    """
    Despacha os artigos pendentes (ArticleSource, PidProviderXML e Article)
    para ``task_process_article_pipeline``.

    Retomável, como ``task_harvest_articles``: se a fila do pipeline estiver
    cheia (``MAX_QUEUE_LENGTH``) ou ao passar do orçamento de tempo, para e
    agenda a continuação. Os status gravados no banco dizem o que falta; o
    checkpoint guarda só a etapa e o último id despachado (ver
    ``ArticleIteratorBuilder.from_pending``).
    """
    item = "-".join((collection_acron_list or []) + (journal_acron_list or []))
    task_exec, resumption = start_resumable(self, locals(), item=item, reraise=True)
    try:
        with resumption.running():
            user = _get_user(self.request, username=username, user_id=user_id)

            common_kwargs = {
                "user_id": user.id,
                "username": user.username,
                "force_update": force_update,
                "export_to_articlemeta": export_to_articlemeta,
                "auto_solve_pid_conflict": auto_solve_pid_conflict,
                "timeout": timeout,
            }

            builder = ArticleIteratorBuilder(
                user=user,
                collection_acron_list=collection_acron_list,
                journal_acron_list=journal_acron_list,
                from_pub_year=from_pub_year,
                until_pub_year=until_pub_year,
                from_date=from_date,
                until_date=until_date,
                force_update=force_update,
                should_stop=resumption.should_stop,
                checkpoint=resumption.state.get("dispatch"),
            )
            resumption.keep("dispatch", partial(getattr, builder, "checkpoint"))
            resumption.stop_when(
                "queue_full",
                partial(queue_is_full, task_process_article_pipeline),
                every=settings.RESUMABLE_TASK_PROGRESS_INTERVAL,
            )

            for item_kwargs in builder.from_pending(
                article_source_status_list=article_source_status_list,
                proc_status_list=proc_status_list,
                data_status_list=data_status_list,
                failed_attribute_list=failed_attribute_list,
            ):
                _send_to_pipeline(
                    task_exec, str(item_kwargs), {**item_kwargs, **common_kwargs}
                )
                resumption.step()

            resumption.finish()
    except Exception as e:
        UnexpectedEvent.create(
            action="task_dispatch_articles",
            item=item,
            exception=e,
            exc_traceback=e.__traceback__,
            detail={**resumption.kwargs, "progress": resumption.progress()},
        )
        raise


def _published_collection_ids(article_source, document, is_public):
    """
    Coleções em que esta coleta comprova que o documento está publicado:
    o OPAC acabou de listá-lo como público (is_public True) e o XML veio
    deste ArticleSource.

    Só vale a evidência da coleta em andamento. ArticleSource gravados em
    coletas anteriores não servem: a fonte do XML pode ter mudado (Upload,
    ArticleMeta) e o documento pode ter deixado de ser público. Reprocessar
    por article_source_id ou pp_xml_id, portanto, consulta todas as URLs.
    """
    if (
        article_source
        and article_source.collection_id
        and is_public is True
        and (document or {}).get("source_type") == ArticleSource.SOURCE_TYPE_OPAC
    ):
        return {article_source.collection_id}
    return set()


def _select_article_collections(article, collection_acron_list=None):
    """
    Coleções do artigo (Article.collections), opcionalmente restritas a
    collection_acron_list. O pós-processamento (disponibilidade, exportação
    para ArticleMeta) é feito separadamente para cada uma delas.
    """
    collections = article.collections or []
    if collection_acron_list:
        collections = [c for c in collections if c.acron3 in collection_acron_list]
    return collections


def _process_article_in_collection(
    user,
    article,
    collection,
    export_to_articlemeta=False,
    force_update=None,
    timeout=None,
    published_collection_ids=None,
):
    """
    Pós-criação/atualização do Article em UMA coleção: verifica a
    disponibilidade das URLs da coleção e, se solicitado, despacha a
    exportação para ArticleMeta restrita à coleção.

    Falha numa coleção é registrada e não interrompe as demais.
    """
    try:
        # sem force_update, reconsulta só se os registros da coleção estiverem
        # desatualizados (PidProviderXML atualizado após a verificação); ver
        # Article.is_availability_outdated
        article.check_availability(
            user,
            force_update=force_update,
            timeout=timeout,
            published_collection_ids=published_collection_ids,
            collection=collection,
        )

        if not export_to_articlemeta:
            return
        if not article.valid or not article.is_classic_public:
            return
        if not article.classic_available([collection.acron3]).exists():
            return
        task_export_article_to_articlemeta.delay(
            pid_v3=article.pid_v3,
            collection_acron_list=[collection.acron3],
            force_update=force_update,
            user_id=user.id,
            username=user.username,
        )
    except Exception as e:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            action="article.tasks._process_article_in_collection",
            item=f"{article} {collection.acron3}",
            exception=e,
            exc_traceback=exc_traceback,
            detail={
                "collection": collection.acron3,
                "export_to_articlemeta": export_to_articlemeta,
                "force_update": force_update,
            },
        )


# compression: há uma mensagem por artigo; comprimida, ocupa metade do espaço
# na memória do Redis
@celery_app.task(bind=True, compression="gzip")
def task_process_article_pipeline(
    self,
    # Entrada para fluxo A (XML URL → ArticleSource → PidProviderXML)
    xml_url=None,
    collection_acron=None,
    pid=None,
    source_date=None,
    # Entrada para fluxo B (ArticleSource existente → PidProviderXML)
    article_source_id=None,
    # Entrada direta para etapa C (PidProviderXML → Article)
    pp_xml_id=None,
    # Controle do fluxo
    export_to_articlemeta=False,
    collection_acron_list=None,
    force_update=None,
    auto_solve_pid_conflict=None,
    version=None,
    user_id=None,
    username=None,
    is_public=None,
    document=None,
    timeout=None,
):
    try:
        unexpected_event_item = xml_url
        user = _get_user(self.request, username=username, user_id=user_id)

        article_source = None
        if article_source_id:
            article_source = ArticleSource.objects.get(id=article_source_id)
        elif xml_url:
            if not collection_acron:
                raise ValueError(
                    "collection_acron is required when xml_url is provided"
                )
            if not pid:
                raise ValueError("pid is required when xml_url is provided")
            article_source = ArticleSource.create_or_update(
                user=user,
                url=xml_url,
                source_date=source_date,
                collection=Collection.get(collection_acron),
                pid=pid,
                force_update=force_update,
                auto_solve_pid_conflict=auto_solve_pid_conflict,
                is_public=is_public,
                detail=document,
                timeout=timeout,
            )

        if article_source:
            unexpected_event_item = str(article_source)
            pp_xml_id = article_source.get_pid_provider_xml_id()

        if not pp_xml_id:
            raise ValueError(
                "No valid entry point provided. Please provide either xml_url, "
                "article_source_id, pp_xml_id or pid_v3."
            )

        pp_xml = PidProviderXML.objects.select_related("current_version").get(
            id=pp_xml_id
        )
        unexpected_event_item = str(pp_xml)

        article = load_article(user, pp_xml=pp_xml)
        unexpected_event_item = str(article)

        pp_xml.collections.set(article.collections)

        published_collection_ids = _published_collection_ids(
            article_source, document, is_public
        )
        for collection in _select_article_collections(article, collection_acron_list):
            _process_article_in_collection(
                user,
                article,
                collection,
                export_to_articlemeta=export_to_articlemeta,
                force_update=force_update,
                timeout=timeout,
                published_collection_ids=published_collection_ids,
            )
    except Exception as e:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            action="article.tasks.task_process_article_pipeline",
            item=unexpected_event_item,
            exception=e,
            exc_traceback=exc_traceback,
            detail={
                "xml_url": xml_url,
                "article_source_id": article_source_id,
                "pp_xml_id": pp_xml_id,
                "pid": pid,
                "collection_acron": collection_acron,
                "export_to_articlemeta": export_to_articlemeta,
                "force_update": force_update,
            },
        )
        raise


@celery_app.task(bind=True)
def task_create_article_visual_counts(
    self, user_id=None, username=None, article_id=None
):
    """
    Preenche os totais visuais dos artigos já carregados que têm XML.
    """
    user = _get_user(self.request, username=username, user_id=user_id)
    articles = Article.objects.filter(pp_xml__isnull=False)
    if article_id:
        articles = articles.filter(pk=article_id)
    for article in articles.iterator():
        logging.info(f"Starting visual counts for article id={article.pk} ({article})")
        try:
            article.create_or_update_article_visual_counts(user)
        except Exception as e:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            UnexpectedEvent.create(
                action="article.tasks.task_create_article_visual_counts",
                item=str(article),
                exception=e,
                exc_traceback=exc_traceback,
                detail={"article_id": article.id},
            )
