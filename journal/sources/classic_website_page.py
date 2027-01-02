"""
Coleta e recorte das páginas do periódico no site clássico
(/revistas/{acron}/{prefixo}{página}.htm), como edboard.htm e instruc.htm.
"""

import logging

import lxml.html
from curl_cffi import requests as curl_requests
from curl_cffi.requests.exceptions import ConnectionError, RequestException
from lxml.etree import ParserError

from core.utils.bunny_shield import get as bunny_get
from journal import choices

logger = logging.getLogger(__name__)

# https primeiro; http só quando o host não aceita conexão TLS
SCHEMES = ("https", "http")
# Fingerprint TLS/HTTP2 e headers do Chrome: o fingerprint do Python é bloqueado por WAFs
IMPERSONATE = "chrome"
HEADERS = {"Accept-Language": "es-ES,es;q=0.9,pt-BR;q=0.8,pt;q=0.7,en;q=0.6"}
TIMEOUT = (10, 30)

EXSLT_NS = {"re": "http://exslt.org/regular-expressions"}

# Página clássica: marcadores do cabeçalho (título, ISSN, logo), em ordem de prioridade
HEADER_XPATHS = (
    r'//body//*[re:test(@class, "^titulo$", "i")]',
    r'//body//text()[re:test(., "\bISSN\b", "i")]/..',
    r'//body//img[re:test(@src, "logo", "i")]',
)
# Página clássica: bloco da navegação [Home] [Acerca...] / [Volver] ou <hr>
FOOTER_XPATHS = (
    r'a[re:test(@href, "(aboutj|edboard|instruc|subscrp)\.htm|history\.back", "i")]'
    r"/ancestor::*[self::p or self::center or self::div or self::td][1]",
    "hr",
)

# Página nova (/journal/.../about/#editors): as seções são marcadas por âncoras
SECTION_ANCHORS = "about|policy|editors|instructions|contact"
ANCHOR = r'*[re:test(@id, "^{0}$", "i") or re:test(@name, "^{0}$", "i")]'
SECTION_END_XPATHS = (
    "following::" + ANCHOR.format(f"({SECTION_ANCHORS})"),
    'following::section[re:test(@class, "journalContacts")]',
    "following::footer",
)


def parse_html(raw_html):
    """Documento lxml de raw_html, ou None se o HTML não puder ser lido."""
    try:
        return lxml.html.document_fromstring(raw_html)
    except ParserError:
        return None


def first_match(node, xpaths):
    """Primeiro nó encontrado pela primeira XPath de xpaths que casar."""
    for xpath in xpaths:
        found = node.xpath(f"({xpath})[1]", namespaces=EXSLT_NS)
        if found:
            return found[0]


def to_html(node):
    """HTML de node, ou None se ele não tiver texto."""
    if node is None or not node.text_content().strip():
        return None
    return lxml.html.tostring(node, encoding="unicode")


def document_order(node):
    return len(node.xpath("preceding::*"))


def extract_section(raw_html, anchor=None):
    """
    Recorta de raw_html só o conteúdo da página: com anchor, a seção da página
    nova marcada pela âncora; sem anchor, a página clássica sem cabeçalho e rodapé.
    Retorna o trecho ou None se não houver conteúdo.
    """
    document = parse_html(raw_html)
    if document is None:
        return None
    if anchor:
        return extract_anchor_section(document, anchor)
    return extract_classic_section(document)


def extract_classic_section(document):
    """
    Remove o cabeçalho e tudo antes dele, e a navegação/rodapé e tudo depois,
    sem tratar o conteúdo. A remoção segue a ordem do documento, então funciona
    mesmo quando o HTML malformado aninha a navegação dentro da tabela do conteúdo.
    """
    marker = first_match(document, HEADER_XPATHS)
    if marker is None:
        header = None
        body = document.find("body")
        footer = first_match(document, (f"//{xpath}" for xpath in FOOTER_XPATHS))
    else:
        # Páginas com dois <html> concatenados: o conteúdo está no body do marcador
        header = (marker.xpath("ancestor-or-self::table[last()]") or [marker])[0]
        body = marker.xpath("ancestor::body")[0]
        footer = first_match(header, (f"following::{xpath}" for xpath in FOOTER_XPATHS))

    removed = []
    if footer is not None:
        removed += [footer, *footer.xpath("following::*")]
    if header is not None:
        removed += [*header.xpath("preceding::*"), header]
    for element in removed:
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)

    return to_html(body)


def section_end(marker):
    """Primeiro limite depois da âncora: a seção seguinte, o h1 dela ou o rodapé."""
    ends = [first_match(marker, (xpath,)) for xpath in SECTION_END_XPATHS]
    headings = marker.xpath("following::h1")
    # Sem id no h1, a âncora vem antes do título: o segundo h1 é o da seção seguinte
    ends += headings[:1] if marker.tag == "h1" else headings[1:2]
    ends = [node for node in ends if node is not None]
    return min(ends, key=document_order, default=None)


def extract_anchor_section(document, anchor):
    """
    A página nova traz várias seções (sobre, política, corpo editorial, instruções).
    O recorte começa depois do título da seção (o h1) e para na seção seguinte
    ou no rodapé do site. O conteúdo permanece como está no HTML.
    """
    marker = first_match(document, ("//" + ANCHOR.format(anchor),))
    if marker is None:
        return None

    end = section_end(marker)
    # A âncora costuma ser um <a> vazio dentro de um <p>. O h1 seguinte,
    # ou o próprio h1 quando ele tem o id, é o título da seção.
    start = marker
    if marker.tag == "a" and marker.getparent() is not None:
        start = marker.getparent()
    skipped_title = marker.tag == "h1"

    fragment = lxml.html.Element("div")
    sibling = start.getnext()
    while sibling is not None and not (end is not None and end in sibling.iter()):
        following = sibling.getnext()
        if not skipped_title and sibling.tag == "h1":
            skipped_title = True
        else:
            fragment.append(sibling)
        sibling = following

    return to_html(fragment)


def decode_html(content):
    # PostgreSQL rejects NUL in text and JSON. Classic pages sometimes embed
    # 0x00 (UTF-16 leftovers, padded exports); it is not part of the markup.
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        text = content.decode("cp1252", errors="replace")
    return text.replace("\x00", "")


def request(session, address, schemes):
    """
    GET em address (sem protocolo), tentando cada protocolo de schemes
    enquanto a conexão falhar. Retorna (protocolo que conectou, resposta).
    """
    *fallbacks, last = schemes
    for scheme in fallbacks:
        try:
            return scheme, bunny_get(session, f"{scheme}://{address}")
        except ConnectionError as e:
            logger.info(f"{scheme}://{address}: {e}")
    return last, bunny_get(session, f"{last}://{address}")


def fetch_page(session, address, schemes):
    """
    Resultado de uma página: source_url, http_status, raw_html (None se falhou)
    e os protocolos para as próximas páginas do mesmo host.
    """
    result = {
        "source_url": f"{schemes[0]}://{address}",
        "http_status": None,
        "raw_html": None,
    }
    try:
        scheme, response = request(session, address, schemes)
        schemes = (scheme,)
        result.update(source_url=response.url, http_status=response.status_code)
        response.raise_for_status()
        text = decode_html(response.content)
        result["raw_html"] = text if text.strip() else None
    except RequestException as error:
        result["http_status"] = getattr(
            getattr(error, "response", None), "status_code", None
        )
    return result, schemes


def fetch_pages(base_url, journal_acron, page_name):
    """
    Uma página por idioma de CLASSIC_WEBSITE_PAGE_LANGUAGES: o resultado de
    fetch_page com o idioma.
    """
    host = base_url.split("://")[-1].rstrip("/")
    schemes = SCHEMES
    results = []
    # curl_cffi mantém o cookie do Bunny Shield e o fingerprint que o requests de fetch_data não tem.
    with curl_requests.Session(
        impersonate=IMPERSONATE, headers=HEADERS, timeout=TIMEOUT, verify=False
    ) as session:
        for language, _label in choices.CLASSIC_WEBSITE_PAGE_LANGUAGES:
            prefix = choices.CLASSIC_WEBSITE_PAGE_FILE_PREFIX[language]
            address = f"{host}/revistas/{journal_acron}/{prefix}{page_name}.htm"
            result, schemes = fetch_page(session, address, schemes)
            results.append({"language": language, **result})
    return results
