"""
Cliente da API de depósito da Crossref (equivalente a crossref/client.py do
doi_request) e leitura das respostas.

- deposit: envia o XML de depósito (servlet/deposit, operation=doMDUpload)
- get_submission_result: consulta o resultado do depósito pelo
  doi_batch_id (servlet/submissionDownload, type=result)

As credenciais são enviadas no corpo de requisições POST, para não constarem
em URLs (logs de servidores e mensagens de exceção).
"""
from lxml import etree

import requests

from doi_manager import choices
from doi_manager.exceptions import CrossrefRequestError

SERVER_URLS = {
    choices.CROSSREF_SERVER_PRODUCTION: "https://doi.crossref.org",
    choices.CROSSREF_SERVER_TEST: "https://test.crossref.org",
}

# situação do lote no resultado da Crossref (atributo status de
# doi_batch_diagnostic)
BATCH_STATUS_COMPLETED = "completed"
BATCH_STATUS_UNKNOWN_SUBMISSION = "unknown_submission"

# situação de cada registro (record_diagnostic/@status) -> ITEM_STATUS
RECORD_STATUS = {
    "success": choices.ITEM_STATUS_SUCCESS,
    "warning": choices.ITEM_STATUS_WARNING,
    "failure": choices.ITEM_STATUS_FAILURE,
}


class CrossrefClient:
    def __init__(self, login, password, server=None, timeout=30):
        self.login = login
        self.password = password
        self.base_url = SERVER_URLS[server or choices.CROSSREF_SERVER_PRODUCTION]
        self.timeout = timeout

    def _post(self, path, data, files=None):
        try:
            response = requests.post(
                f"{self.base_url}{path}", data=data, files=files, timeout=self.timeout
            )
        except requests.RequestException as e:
            # a mensagem da exceção não contém as credenciais (POST)
            raise CrossrefRequestError(f"{type(e).__name__}: {e}")
        if response.status_code != 200:
            raise CrossrefRequestError(
                f"HTTP {response.status_code}: {response.text[:1000]}"
            )
        return response.text

    def deposit(self, filename, xml_content):
        """
        Envia o XML de depósito; retorna o texto da resposta da Crossref
        (ver deposit_was_received)
        """
        return self._post(
            "/servlet/deposit",
            data={
                "operation": "doMDUpload",
                "login_id": self.login,
                "login_passwd": self.password,
            },
            files={"mdFile": (filename, xml_content)},
        )

    def get_submission_result(self, batch_id):
        """
        Consulta o resultado do depósito; retorna o XML doi_batch_diagnostic
        (ver parse_submission_result)
        """
        return self._post(
            "/servlet/submissionDownload",
            data={
                "usr": self.login,
                "pwd": self.password,
                "doi_batch_id": batch_id,
                "type": "result",
            },
        )


def deposit_was_received(response_text):
    """
    A Crossref responde com uma página que contém SUCCESS quando recebe o
    arquivo (o resultado do registro é consultado depois)
    """
    return "SUCCESS" in (response_text or "")


def get_xml_text(node, path):
    found = node.find(path)
    if found is None or found.text is None:
        return None
    return found.text.strip()


def get_citation_number(key):
    """
    Número da referência a partir do atributo key da citação (por exemplo,
    "ref12" -> 12)
    """
    digits = "".join(c for c in key or "" if c.isdigit())
    return int(digits) if digits else None


def parse_submission_result(xml_text):
    """
    Lê o XML doi_batch_diagnostic da Crossref.

    Retorna um dicionário com status (do lote), submission_id, batch_id e
    records: lista de dicionários com doi, status (ITEM_STATUS), crossref_status,
    message, is_new_registration (True: "added"; False: "updated"; None:
    indefinido) e citations (lista de (número da referência, DOI resolvido))
    """
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(xml_text.encode("utf-8"), parser)
    result = {
        "status": (root.get("status") or "").lower(),
        "submission_id": get_xml_text(root, "submission_id"),
        "batch_id": get_xml_text(root, "batch_id"),
        "records": [],
    }
    for record in root.findall("record_diagnostic"):
        crossref_status = (record.get("status") or "").lower()
        message = get_xml_text(record, "msg") or ""
        lower_message = message.lower()
        is_new_registration = None
        if crossref_status == "success":
            if "added" in lower_message:
                is_new_registration = True
            elif "updated" in lower_message:
                is_new_registration = False
        citations = []
        for citation in record.findall(
            "citations_diagnostic/citation[@status='resolved_reference']"
        ):
            if citation.text:
                citations.append(
                    (get_citation_number(citation.get("key")), citation.text.strip())
                )
        result["records"].append(
            {
                "doi": get_xml_text(record, "doi"),
                "status": RECORD_STATUS.get(crossref_status, choices.ITEM_STATUS_FAILURE),
                "crossref_status": crossref_status,
                "message": message,
                "is_new_registration": is_new_registration,
                "citations": citations,
            }
        )
    return result
