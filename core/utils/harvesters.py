import logging
from datetime import datetime
from typing import Any, Callable, Dict, Generator, Optional
from urllib.parse import urlencode

from celery.exceptions import SoftTimeLimitExceeded

from core.utils.utils import fetch_data


class HarvestErrorsMixin:
    """
    Registra os problemas da coleta sem interrompê-la.

    Cada problema vira um dict em ``self.errors`` e, se informado,
    é passado para ``on_error`` (ex.: ``TaskExecution.add_exception``), para
    que fique registrado mesmo que a tarefa seja interrompida depois.
    """

    def _init_errors(self, on_error: Optional[Callable[[dict], Any]] = None):
        self.errors = []
        self.on_error = on_error

    def _register_error(self, message, url=None, exception=None, **extra):
        error = {
            "harvester": type(self).__name__,
            "collection_acron": getattr(self, "collection_acron", None),
            "journal": getattr(self, "journal", None),
            "url": url,
            "message": message,
            **extra,
        }
        if exception is not None:
            error["error_type"] = type(exception).__name__
            error["error"] = str(exception)
        logging.error(f"Harvest error: {error}")
        self.errors.append(error)
        if self.on_error:
            try:
                self.on_error(error)
            except Exception as e:
                logging.exception(f"Unable to register harvest error {error}: {e}")
        return error


class ResumableHarvestMixin:
    """
    Permite parar a coleta entre páginas e retomá-la depois.

    - ``should_stop``: função consultada antes de buscar cada página; se
      retornar True, a coleta para ali (``self.stopped``), sem perder nem
      repetir documentos.
    - ``checkpoint()``: estado para retomar a coleta (``{"done": True}``
      quando terminou). Guarda a janela original (``from_date`` e
      ``until_date``) e a próxima página ainda não concluída: a posição
      recebida só muda quando outra página é concluída.
    - ``resume(state)``: aplica um estado obtido de ``checkpoint()``.
    """

    def _init_state(self, should_stop: Optional[Callable[[], bool]] = None):
        self.should_stop = should_stop
        self.stopped = False
        self.done = False

    def _must_stop(self):
        if self.should_stop and self.should_stop():
            self.stopped = True
        return self.stopped

    def harvest_documents(self) -> Generator[Dict[str, Any], None, None]:
        yield from self._harvest_documents()
        if not self.stopped:
            self.done = True

    def checkpoint(self):
        if self.done:
            return {"done": True}
        return self._checkpoint()


class AMHarvester(HarvestErrorsMixin, ResumableHarvestMixin):
    """
    Harvester para coletar documentos do ArticleMeta.

    Um erro numa página é registrado e a coleta segue para a página
    seguinte. Como o ArticleMeta não informa o total de páginas, a coleta
    para depois de ``max_consecutive_errors`` páginas seguidas com erro.
    """

    def __init__(
        self,
        record_type: str,
        collection_acron: str,
        from_date: Optional[str] = None,
        until_date: Optional[str] = None,
        limit: Optional[int] = None,
        timeout: int = 30,
        verify: bool = False,
        journal: Optional[str] = None,
        on_error: Optional[Callable[[dict], Any]] = None,
        max_consecutive_errors: int = 3,
        should_stop: Optional[Callable[[], bool]] = None,
        offset: int = 0,
    ):
        """
        Inicializa o harvester do ArticleMeta.

        Args:
            collection_acron: Acrônimo da coleção (ex: 'scl', 'mex')
            from_date: Data inicial no formato YYYY-MM-DD
            until_date: Data final no formato YYYY-MM-DD
            limit: Número de documentos por página
            timeout: Timeout em segundos para requisições
            on_error: Função chamada com cada problema registrado
            max_consecutive_errors: Páginas seguidas com erro antes de parar
            should_stop: Função consultada antes de cada página para parar
            offset: Posição inicial (para retomar uma coleta)
        """
        self._init_errors(on_error)
        self._init_state(should_stop)
        self.offset = offset or 0
        self.max_consecutive_errors = max_consecutive_errors
        self.record_type = record_type
        self.base_url = f"https://articlemeta.scielo.org/api/v1/{self.record_type}/identifiers"
        self.collection_acron = collection_acron
        self.from_date = from_date or "1997-01-01"
        self.until_date = until_date or datetime.utcnow().isoformat()[:10]
        self.limit = limit or 1000
        self.timeout = timeout
        self.verify = verify
        self.journal = journal

    def _harvest_documents(self) -> Generator[Dict[str, Any], None, None]:
        """
        Função geradora que retorna documentos do ArticleMeta.

        Yields:
            Dict contendo:
                - pid_v2: Identificador PID v2
                - pid_v3: Identificador PID v3 (se disponível)
                - collection_acron: Acrônimo da coleção
                - processing_date: Data de processamento
                - journal_acron: Acrônimo do periódico (se disponível)
                - publication_year: Ano de publicação (se disponível)
                - xml_url: URL para obter o XML completo
                - source_type: 'articlemeta'
                - metadata: Metadados adicionais do documento
        """
        consecutive_errors = 0

        while True:
            if self._must_stop():
                return
            offset = self.offset

            # Monta parâmetros da requisição
            params = {
                "collection": self.collection_acron,
                "limit": self.limit,
                "offset": offset,
                "from": self.from_date,
                "until": self.until_date,
            }
            if self.journal:
                params["issn"] = self.journal

            # Constrói URL
            url = f"{self.base_url}?{urlencode(params)}"

            logging.info(f"Fetching AM documents from: {url}")

            try:
                response = fetch_data(
                    url, json=True, timeout=self.timeout, verify=self.verify
                )
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                consecutive_errors += 1
                self._register_error(
                    "Unable to fetch page", url=url, exception=e, offset=offset
                )
                if consecutive_errors >= self.max_consecutive_errors:
                    self._register_error(
                        f"Harvest stopped after {consecutive_errors} "
                        "consecutive pages with errors",
                        url=url,
                        offset=offset,
                    )
                    break
                self.offset += self.limit
                continue

            consecutive_errors = 0

            # Processa objetos retornados
            objects = (response or {}).get("objects") or []

            if not objects:
                logging.info(
                    f"No more documents found for collection {self.collection_acron}"
                )
                break

            for item in objects:
                try:
                    document = self._build_document(item)
                except SoftTimeLimitExceeded:
                    raise
                except Exception as e:
                    self._register_error(
                        "Unable to read document data",
                        url=url,
                        exception=e,
                        offset=offset,
                        item=item,
                    )
                    continue
                if document:
                    yield document

            self.offset += self.limit

    def _checkpoint(self):
        return {
            "from_date": self.from_date,
            "until_date": self.until_date,
            "offset": self.offset,
        }

    def resume(self, state):
        state = state or {}
        self.from_date = state.get("from_date") or self.from_date
        self.until_date = state.get("until_date") or self.until_date
        self.offset = state.get("offset") or 0

    def _build_document(self, item):
        # Extrai dados básicos
        pid_v2 = item.get("code")
        if not pid_v2:
            self._register_error("Document without PID v2", item=item)
            return None

        logging.info(item)
        # Constrói URL do XML
        format_param = ""
        if self.record_type == "article":
            format_param = "&format=xmlrsps"
        url = (
            f"https://articlemeta.scielo.org/api/v1/{self.record_type}?"
            f"collection={self.collection_acron}&code={pid_v2}{format_param}"
        )

        # Monta dicionário padronizado
        return {
            "code": pid_v2,
            "collection": self.collection_acron,
            "pid_v2": pid_v2,
            "pid_v3": item.get("pid_v3"),  # Pode não existir no AM
            "collection_acron": self.collection_acron,
            "processing_date": item.get("processing_date"),
            "journal_acron": item.get("journal_acronym"),
            "publication_year": item.get("processing_year"),
            "url": url,
            "source_type": "articlemeta",
            "metadata": {
                "raw_data": item,
                "harvested_at": datetime.utcnow().isoformat(),
            },
        }

    def _extract_year(self, date_str: Optional[str]) -> Optional[str]:
        """Extrai o ano de uma string de data."""
        if date_str and len(date_str) >= 4:
            return date_str[:4]
        return None


class OPACHarvester(HarvestErrorsMixin, ResumableHarvestMixin):
    """
    Harvester para coletar documentos do OPAC.

    Se uma página falha, a coleta segue para a seguinte e busca a que
    falhou de novo no fim; se falhar outra vez, o erro é registrado. Só a
    falha da primeira página buscada encerra a coleta, porque sem ela não se
    sabe o total de páginas; essa falha também é registrada.
    """

    # tempo mínimo (segundos) para buscar de novo uma página que falhou: o
    # OPAC leva até 30 s para responder às páginas mais lentas
    RETRY_TIMEOUT = 60

    def __init__(
        self,
        domain: str = "https://www.scielo.br",
        collection_acron: str = "scl",
        from_date: Optional[str] = None,
        until_date: Optional[str] = None,
        limit: int = 100,
        timeout: int = 5,
        verify: bool = False,
        journal: Optional[str] = None,
        stop: Optional[str] = None,
        on_error: Optional[Callable[[dict], Any]] = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ):
        """
        Inicializa o harvester do OPAC.

        Args:
            domain: Domínio do OPAC (ex: 'www.scielo.br')
            collection_acron: Acrônimo da coleção (ex: 'scl')
            from_date: Data inicial em ISO 8601 (ex: 2024-01-31, 2024-01-31T10:30:15)
            until_date: Data final em ISO 8601 (padrão: agora, UTC, com segundos)
            limit: Número de documentos por página
            timeout: Timeout em segundos para requisições
            on_error: Função chamada com cada problema registrado
            should_stop: Função consultada antes de cada página para parar
        """
        self._init_errors(on_error)
        self._init_state(should_stop)
        # próxima página a buscar: só avança quando a página é concluída.
        # A retomada mantém a janela (from_date, until_date) e segue desta
        # página; avançar from_date para o updated do último documento
        # repetiria a página (o filtro é inclusivo) ou pularia documentos
        # com o mesmo updated.
        self.page = 1
        # total de páginas da janela, conhecido pela primeira resposta; vai
        # no checkpoint para que a continuação, se falhar a primeira página
        # que buscar, registre o erro e siga para as páginas seguintes
        self.total_pages = None
        # páginas que falharam, a buscar de novo no fim; também vão no checkpoint
        self.failed_pages = []
        self.domain = domain
        self.collection_acron = collection_acron
        # Datas e corte do counter_dict v2:
        # - o OPAC filtra por updated, em UTC, com begin_date <= updated <= end_date
        #   (limites inclusivos) e precisão de milissegundos (BSON);
        # - updated retorna com microssegundos (ex.: 2026-10-28T02:42:17.464000)
        #   e é guardado em ArticleSource.source_date;
        # - usar o source_date de uma coleta como from_date da seguinte inclui
        #   novamente o documento do limite (não há perda, só repetição);
        #   ex.: from_date=...02:42:17.464 inclui updated=...02:42:17.464000,
        #   from_date=...02:42:17.465 não inclui.
        self.from_date = from_date or "2000-01-01"
        # com hora: uma data sem hora (YYYY-MM-DD) equivale à meia-noite e
        # excluiria os documentos atualizados no próprio dia.
        # Truncada em segundos: documentos atualizados na fração de segundo
        # final ficam para a próxima coleta.
        self.until_date = until_date or datetime.utcnow().isoformat(
            timespec="seconds"
        )
        self.limit = limit or 100
        self.timeout = timeout or 5
        self.verify = verify
        self.journal = journal
        self.stop = stop

    def _harvest_documents(self) -> Generator[Dict[str, Any], None, None]:
        """
        Função geradora que retorna documentos do OPAC
        (counter_dict v2: documentos ordenados por data de atualização).

        Yields:
            Dict contendo:
                - pid_v1: Identificador PID v1
                - pid_v2: Identificador PID v2
                - pid_v3: Identificador PID v3
                - collection_acron: Acrônimo da coleção
                - journal_acron: Acrônimo do periódico
                - publication_date: Data de publicação
                - publication_year: Ano de publicação
                - xml_url: URL para obter o XML completo
                - origin_date: Data (YYYY-MM-DD) de atualização ou criação
                - updated: Data e hora (ISO 8601, com microssegundos) de
                  atualização ou criação
                - source_type: 'opac'
                - metadata: Metadados adicionais do documento
        """
        yield from self._harvest_pages()
        if not self.stopped:
            yield from self._harvest_failed_pages()

    def _page_url(self, page):
        params = {
            "begin_date": self.from_date,
            "end_date": self.until_date,
            "limit": self.limit,
        }
        if self.journal:
            params["journal"] = self.journal
        params["page"] = page
        return f"{self.domain}/api/v2/counter_dict?{urlencode(params)}"

    def _fetch_page(self, page, timeout):
        url = self._page_url(page)
        logging.info(f"Fetching OPAC documents from: {url}")
        # verify=False é necessário para evitar erros de SSL em ambientes
        # onde o certificado do OPAC não é reconhecido
        return fetch_data(url, json=True, timeout=timeout, verify=self.verify)

    def _has_next_page(self):
        if self.stop and self.page > self.stop:
            return False
        return not self.total_pages or self.page <= self.total_pages

    def _harvest_pages(self):
        """
        Percorre as páginas em ordem. A página que falha vai para
        ``failed_pages``, para ser buscada de novo no fim.
        """
        while self._has_next_page():
            if self._must_stop():
                return
            page = self.page
            try:
                response = self._fetch_page(page, self.timeout)
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                if not self.total_pages:
                    # sem a primeira página buscada não se sabe o total de
                    # páginas
                    self._register_error(
                        "Unable to fetch the first page: harvest stopped",
                        url=self._page_url(page),
                        exception=e,
                        page=page,
                    )
                    return
                logging.warning(f"Page {page} will be fetched again at the end: {e}")
                self.failed_pages.append(page)
                self.page += 1
                continue

            # Define total de páginas na primeira resposta
            if self.total_pages is None:
                self.total_pages = response.get("pages", 0)
                logging.info(f"Total pages to process: {self.total_pages}")

            if not response.get("documents") and (
                not self.total_pages or page >= self.total_pages
            ):
                logging.info(f"No documents found on page {page}")
                return

            yield from self._read_documents(response, page)
            # página concluída: todos os documentos já foram entregues
            self.page += 1

    def _harvest_failed_pages(self):
        """
        Busca de novo, uma vez e com mais tempo (``RETRY_TIMEOUT``), as
        páginas que falharam. Só a que falha outra vez é registrada como erro.
        """
        while self.failed_pages:
            if self._must_stop():
                return
            page = self.failed_pages[0]
            try:
                response = self._fetch_page(
                    page, max(self.timeout, self.RETRY_TIMEOUT)
                )
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                self._register_error(
                    "Unable to fetch page",
                    url=self._page_url(page),
                    exception=e,
                    page=page,
                )
            else:
                yield from self._read_documents(response, page)
            self.failed_pages.pop(0)

    def _read_documents(self, response, page):
        """Retorna os documentos da página, registrando os que têm problema."""
        url = self._page_url(page)
        documents = response.get("documents") or []
        if not documents:
            self._register_error(
                f"Page without documents (total pages: {self.total_pages})",
                url=url,
                page=page,
            )
        for item in documents:
            try:
                document = self._build_document(item)
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                self._register_error(
                    "Unable to read document data",
                    url=url,
                    exception=e,
                    page=page,
                    item=item,
                )
                continue
            if document:
                yield document

    def _checkpoint(self):
        return {
            "from_date": self.from_date,
            "until_date": self.until_date,
            "page": self.page,
            "total_pages": self.total_pages,
            "failed_pages": list(self.failed_pages),
        }

    def resume(self, state):
        state = state or {}
        self.from_date = state.get("from_date") or self.from_date
        self.until_date = state.get("until_date") or self.until_date
        self.page = state.get("page") or 1
        self.total_pages = state.get("total_pages")
        self.failed_pages = list(state.get("failed_pages") or [])

    def _build_document(self, item):
        pid_v3 = item.get("aid") or item.get("pid_v3")
        # Valida dados mínimos
        if not pid_v3 or not item.get("journal_acronym"):
            self._register_error(
                "Invalid document data: missing pid_v3 or journal_acronym",
                item=item,
            )
            return None

        # Constrói URL do XML
        journal_acron = item["journal_acronym"]
        xml_url = f"{self.domain}/j/{journal_acron}/a/{pid_v3}/?format=xml"

        # Extrai data de origem
        created = self._parse_iso_datetime(item.get("created"))
        updated = self._parse_iso_datetime(item.get("updated")) or created
        origin_date = updated and updated[:10]

        # Extrai ano de publicação
        pub_date = item.get("publication_date", "")
        publication_year = pub_date[:4] if len(pub_date) >= 4 else None

        # Monta dicionário padronizado
        return {
            "pid_v1": item.get("pid_v1"),
            "pid_v2": item.get("pid_v2"),
            "pid_v3": pid_v3,
            "collection_acron": self.collection_acron,
            "journal_acron": journal_acron,
            "publication_date": pub_date,
            "publication_year": publication_year,
            "url": xml_url,
            "origin_date": origin_date,
            "updated": updated,
            "source_type": "opac",
            # True ou False (v2: is_public; v1: status)
            "is_public": (
                item["is_public"] if "is_public" in item else item.get("status")
            ),
            "metadata": {
                "aop_pid": item.get("aop_pid"),
                "default_language": item.get("default_language"),
                "created_at": created,
                "updated_at": updated,
                "origin_date": origin_date,
                "raw_data": item,
                "harvested_at": datetime.utcnow().isoformat(),
            },
        }

    def _parse_iso_datetime(self, date_str: Optional[str]) -> Optional[str]:
        """
        Valida e normaliza data ISO 8601 retornada pelo counter_dict v2.

        Args:
            date_str: String de data ISO 8601 (ex: "2020-11-28T23:42:43.464000")

        Returns:
            Data e hora no formato ISO, com microssegundos
            (ex: "2020-11-28T23:42:43.464000") ou None se falhar
        """
        if not date_str:
            return None

        try:
            return datetime.fromisoformat(date_str).isoformat(
                timespec="microseconds"
            )
        except (ValueError, TypeError) as e:
            logging.warning(f"Failed to parse ISO date '{date_str}': {e}")
            return None

