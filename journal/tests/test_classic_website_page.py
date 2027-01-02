import hashlib
from unittest.mock import patch

from curl_cffi.requests.exceptions import ConnectionError, HTTPError, Timeout
from django.test import TestCase

from collection.models import Collection
from journal import choices
from journal.models import AuthorInstructionsHTML, Journal, SciELOJournal
from journal.sources.classic_website_page import extract_section
from journal.tasks import (
    collect_author_instructions_html,
    fetch_classic_website_page_html,
    get_scielo_journals_queryset,
)

HEADER = """
<table><tr>
  <td><a href="/scielo.php?script=sci_serial"><img src="/img/revistas/apuntes/plogo.jpg"></a>
    <p class="issn">ISSN versión impresa 0252-1865</p></td>
  <td><p class="titulo">INSTRUCCIONES A LOS AUTORES</p></td>
</tr></table>
"""
CONTENT = """
<p>Normas para el envío de artículos</p>
<table><tr><td><ol><li>Los artículos deberán ser inéditos.</li></ol></td></tr></table>
"""
NAV = """
<p align="center">[<a href="/scielo.php?script=sci_serial">Home</a>]
  [<a href="eaboutj.htm">Acerca de esta revista</a>] [<a href="eedboard.htm">Cuerpo editorial</a>]</p>
"""
FOOTER = "<hr><p>© Universidad del Pacífico, Lima</p><script>track()</script>"
STANDARD_PAGE = (
    f"<html><head><title>Instrucciones a los autores</title></head>"
    f"<body>{HEADER}{CONTENT}{NAV}{FOOTER}</body></html>"
)

EDITORS_PAGE = """
<html><body>
<nav><a href="/journal/rsp/about/#editors">Editorial Board</a>
<p>ISSN 0034-8910</p></nav>
<h1>ABOUT THE JOURNAL</h1>
<p>Focus and scope of the journal.</p>
<hr>
<p><a name="editors"></a></p>
<h1>EDITORIAL BOARD</h1>
<p><strong>Editors-in-chief</strong></p>
<table><tr><td></td><td>
<ul><li>Carlos Augusto Monteiro, Universidade de São Paulo</li></ul>
</td></tr></table>
<p>Marilia Sá Carvalho, Fundação Oswaldo Cruz</p>
<p>• Marcia Pinheiro Margis, Universidade Federal do Rio Grande do Sul</p>
<hr>
<p><a name="instructions"></a></p>
<h1>INSTRUCTIONS TO AUTHORS</h1>
<p>Submit the manuscript.</p>
<section class="journalContacts"><p>Faculdade de Saúde Pública</p></section>
</body></html>
"""


class ExtractClassicSectionTest(TestCase):
    def assertOnlyContent(self, section):
        self.assertIn("Los artículos deberán ser inéditos", section)
        self.assertIn("Normas para el envío", section)
        for outside in (
            "ISSN",
            "INSTRUCCIONES A LOS AUTORES",
            "Cuerpo editorial",
            "Lima",
            "track()",
        ):
            self.assertNotIn(outside, section)

    def test_standard_page(self):
        self.assertOnlyContent(extract_section(STANDARD_PAGE))

    def test_hr_and_nav_links_before_content_are_ignored(self):
        page = f"<html><body><hr>{NAV}{HEADER}<hr>{CONTENT}{NAV}{FOOTER}</body></html>"
        self.assertOnlyContent(extract_section(page))

    def test_nav_nested_inside_content_table(self):
        page = (
            f"<html><body>{HEADER}<table><tr><td>Los artículos deberán ser inéditos</td></tr>"
            f"<tr><td>Normas para el envío</td></tr>{NAV}</table>{FOOTER}</body></html>"
        )
        self.assertOnlyContent(extract_section(page))

    def test_content_wrapped_in_div(self):
        page = f"<html><body><div class='Section1'>{HEADER}{CONTENT}{NAV}{FOOTER}</div></body></html>"
        self.assertOnlyContent(extract_section(page))

    def test_concatenated_html_documents(self):
        page = (
            "<html><head><title>Instrucciones</title></head></html>"
            f"<html><head></head><body>{HEADER}{CONTENT}{NAV}{FOOTER}</body></html>"
        )
        self.assertOnlyContent(extract_section(page))

    def test_without_header_starts_at_body(self):
        page = f"<html><body>{CONTENT}{NAV}{FOOTER}</body></html>"
        self.assertOnlyContent(extract_section(page))

    def test_hr_is_footer_when_nav_links_are_missing(self):
        page = f"<html><body>{HEADER}{CONTENT}{FOOTER}</body></html>"
        self.assertOnlyContent(extract_section(page))

    def test_unavailable_page_keeps_message(self):
        page = (
            f"<html><body>{HEADER}<p>Información aún no disponible.</p>"
            '<p>[<a href="javascript:history.back()">Volver</a>]</p><hr></body></html>'
        )
        section = extract_section(page)

        self.assertIn("Información aún no disponible", section)
        self.assertNotIn("Volver", section)

    def test_returns_none_without_content(self):
        self.assertIsNone(extract_section(f"<html><body>{HEADER}{NAV}</body></html>"))
        self.assertIsNone(extract_section("<!-- -->"))


class ExtractAnchorSectionTest(TestCase):
    def test_cuts_at_the_editors_anchor(self):
        section = extract_section(EDITORS_PAGE, "editors")

        self.assertIn("Carlos Augusto Monteiro", section)
        self.assertIn("Editors-in-chief", section)
        self.assertNotIn("EDITORIAL BOARD", section)
        self.assertIn("Marilia Sá Carvalho", section)
        self.assertIn("Marcia Pinheiro Margis", section)
        self.assertNotIn("ISSN", section)
        self.assertNotIn("Focus and scope", section)
        self.assertNotIn("Submit the manuscript", section)
        self.assertNotIn("Faculdade de Saúde Pública", section)

    def test_cuts_at_the_instructions_anchor(self):
        section = extract_section(EDITORS_PAGE, "instructions")

        self.assertIn("Submit the manuscript", section)
        self.assertNotIn("INSTRUCTIONS TO AUTHORS", section)
        self.assertNotIn("Carlos Augusto Monteiro", section)
        self.assertNotIn("Faculdade de Saúde Pública", section)

    def test_id_on_the_heading_drops_the_title(self):
        page = """
        <html><body>
        <p>ISSN 0034-8910</p>
        <h1 id="editors">EDITORIAL BOARD</h1>
        <p><strong>Editor-in-Chief</strong></p>
        <ul><li>Alex Branco Fraga, Universidade Federal do Rio Grande do Sul</li></ul>
        <h1>INSTRUCTIONS TO AUTHORS</h1>
        <p>Submit the manuscript.</p>
        </body></html>
        """
        section = extract_section(page, "editors")

        self.assertNotIn("EDITORIAL BOARD", section)
        self.assertIn("Alex Branco Fraga", section)
        self.assertNotIn("Submit the manuscript", section)
        self.assertNotIn("ISSN", section)

    def test_returns_none_without_the_anchor(self):
        self.assertIsNone(extract_section(STANDARD_PAGE, "instructions"))


def instruc_url(prefix, scheme="https"):
    return f"{scheme}://www.scielo.org.pe/revistas/apuntes/{prefix}instruc.htm"


class FakeResponse:
    def __init__(self, url, status_code=200, content=b""):
        self.url = url
        self.status_code = status_code
        self.content = content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise HTTPError(f"HTTP Error {self.status_code}", 0, self)


class FakeSession:
    """
    responses: {prefixo do idioma ou URL: valor}
    valor: bytes (200), int (status), exceção, FakeResponse ou lista deles
    (um por chamada); ausente = 404
    """

    def __init__(self, responses):
        self.responses = responses
        self.calls = []
        self.cookies = type(
            "FakeCookies", (), {"jar": [], "set": lambda *args, **kwargs: None}
        )()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        pass

    def get(self, url):
        self.calls.append(url)
        prefix = url.rsplit("/", 1)[-1][0]
        value = self.responses.get(url, self.responses.get(prefix, 404))
        if isinstance(value, list):
            value = value.pop(0)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, FakeResponse):
            return value
        if isinstance(value, int):
            return FakeResponse(url, status_code=value)
        return FakeResponse(url, content=value)

    def post(self, url, data=None, headers=None, allow_redirects=True):
        self.calls.append(url)
        return FakeResponse(url, status_code=200)


class FetchClassicWebsitePageHTMLTest(TestCase):
    def setUp(self):
        self.collection = Collection.objects.create(
            acron3="per", domain="www.scielo.org.pe", is_active=True
        )
        self.journal = Journal.objects.create(title="Apuntes")
        self.scielo_journal = SciELOJournal.objects.create(
            collection=self.collection,
            journal=self.journal,
            journal_acron="apuntes",
        )

    def collect(self, responses, **kwargs):
        session = FakeSession(responses)
        with patch(
            "journal.sources.classic_website_page.curl_requests.Session",
            return_value=session,
        ):
            fetch_classic_website_page_html(
                model_label="journal.AuthorInstructionsHTML",
                scielo_journal_id=self.scielo_journal.id,
                **kwargs,
            )
        return session

    def get(self, language):
        return AuthorInstructionsHTML.objects.get(
            scielo_journal=self.scielo_journal, language=language
        )

    def test_base_url_overrides_the_collection_domain(self):
        session = self.collect(
            {"e": b"<html>Normas</html>"}, base_url="https://classic.example.org/"
        )

        self.assertEqual(
            "https://classic.example.org/revistas/apuntes/einstruc.htm",
            session.calls[0],
        )

    def test_bunny_challenge_is_replaced_by_the_page(self):
        challenge = b'<html><body data-pow="user#ch#1#sig">Hold tight</body></html>'
        with patch("core.utils.bunny_shield.solve", return_value="user#ch#1#sig#0"):
            session = self.collect(
                {
                    instruc_url("e"): [
                        FakeResponse(instruc_url("e"), 403, challenge),
                        FakeResponse(instruc_url("e"), 200, b"<html>Normas</html>"),
                    ]
                }
            )

        self.assertIn(
            "https://www.scielo.org.pe/.bunny-shield/verify-pow", session.calls
        )
        obj = self.get("es")
        self.assertEqual(choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK, obj.status)
        self.assertEqual("<html>Normas</html>", obj.raw_html)

    def test_all_languages_are_collected(self):
        session = self.collect(
            {
                "e": b"<html>Normas</html>",
                "p": b"<html>Normas pt</html>",
                "i": b"<html>Rules</html>",
            }
        )

        self.assertEqual(
            [instruc_url("e"), instruc_url("p"), instruc_url("i")], session.calls
        )
        self.assertEqual(3, AuthorInstructionsHTML.objects.count())
        for language, raw_html in (
            ("es", "<html>Normas</html>"),
            ("pt", "<html>Normas pt</html>"),
            ("en", "<html>Rules</html>"),
        ):
            obj = self.get(language)
            self.assertEqual(choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK, obj.status)
            self.assertEqual(raw_html, obj.raw_html)
            self.assertIsNone(obj.detail)

    def test_classic_section_is_saved(self):
        self.collect({"e": STANDARD_PAGE.encode("utf-8")})

        obj = self.get("es")
        self.assertIn("Los artículos deberán ser inéditos", obj.extracted_html)
        self.assertNotIn("ISSN", obj.extracted_html)
        self.assertNotIn("Lima", obj.extracted_html)

    def test_anchor_section_is_saved_when_requested(self):
        self.collect({"e": EDITORS_PAGE.encode("utf-8")}, anchor=True)

        obj = self.get("es")
        self.assertIn("Submit the manuscript", obj.extracted_html)
        self.assertNotIn("Carlos Augusto Monteiro", obj.extracted_html)

    def test_classic_extraction_is_kept_without_the_flag(self):
        self.collect({"e": EDITORS_PAGE.encode("utf-8")})

        obj = self.get("es")
        self.assertIn("Focus and scope", obj.extracted_html)

    def test_missing_language_does_not_affect_others(self):
        self.collect({"p": b"<html>Normas</html>"})

        self.assertEqual(
            choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK, self.get("pt").status
        )
        self.assertEqual(instruc_url("p"), self.get("pt").source_url)
        for language in ("es", "en"):
            obj = self.get(language)
            self.assertEqual(
                choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_NOT_FOUND, obj.status
            )
            self.assertEqual(404, obj.http_status)
            self.assertIsNone(obj.raw_html)

    def test_status_is_computed_per_language(self):
        self.collect({"e": 403, "p": b"   ", "i": 500})

        self.assertEqual(
            choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_ERROR, self.get("es").status
        )
        self.assertEqual(403, self.get("es").http_status)
        self.assertEqual(instruc_url("e"), self.get("es").source_url)
        self.assertEqual(
            choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_ERROR, self.get("pt").status
        )
        self.assertEqual(200, self.get("pt").http_status)
        self.assertEqual(
            choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_ERROR, self.get("en").status
        )
        self.assertEqual(500, self.get("en").http_status)

    def test_http_is_kept_for_next_languages(self):
        session = self.collect(
            {
                instruc_url("e"): ConnectionError("SSL handshake failed"),
                instruc_url("e", "http"): 404,
                instruc_url("p", "http"): b"<html>Normas</html>",
            }
        )

        self.assertEqual(
            [
                instruc_url("e"),
                instruc_url("e", "http"),
                instruc_url("p", "http"),
                instruc_url("i", "http"),
            ],
            session.calls,
        )
        self.assertEqual(instruc_url("e", "http"), self.get("es").source_url)
        self.assertEqual(404, self.get("es").http_status)
        self.assertEqual(instruc_url("p", "http"), self.get("pt").source_url)

    def test_timeout_does_not_switch_protocol(self):
        session = self.collect({"e": Timeout("timed out"), "p": b"<html>pt</html>"})

        self.assertEqual(
            [instruc_url("e"), instruc_url("p"), instruc_url("i")], session.calls
        )
        self.assertEqual(
            choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_ERROR, self.get("es").status
        )
        self.assertIsNone(self.get("es").http_status)
        self.assertEqual(instruc_url("e"), self.get("es").source_url)
        self.assertEqual(
            choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK, self.get("pt").status
        )

    def test_source_url_follows_redirect(self):
        self.collect(
            {"e": FakeResponse(instruc_url("e", "http"), content=b"<html>es</html>")}
        )

        self.assertEqual(instruc_url("e", "http"), self.get("es").source_url)

    def test_connection_error_on_all_protocols(self):
        self.collect({"e": ConnectionError("refused"), "p": b"<html>pt</html>"})

        obj = self.get("es")
        self.assertEqual(choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_ERROR, obj.status)
        self.assertIsNone(obj.http_status)
        self.assertEqual(instruc_url("e"), obj.source_url)
        self.assertEqual(
            choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK, self.get("pt").status
        )

    def test_decode_latin1_html(self):
        self.collect({"e": "<html>Envío de artículos</html>".encode("latin-1")})

        self.assertIn("Envío de artículos", self.get("es").raw_html)

    def test_decode_utf8_html(self):
        self.collect({"e": "<html>Instruções</html>".encode("utf-8")})

        self.assertEqual("<html>Instruções</html>", self.get("es").raw_html)

    def test_nul_bytes_are_stripped_before_save(self):
        self.collect({"e": b"<html>Normas\x00</html>"})

        obj = self.get("es")
        self.assertEqual("<html>Normas</html>", obj.raw_html)
        self.assertEqual(
            hashlib.sha256(b"<html>Normas</html>").hexdigest(), obj.content_hash
        )

    def test_same_content_updates_only_fetched_at(self):
        self.collect({"e": b"<html>Normas</html>"})
        obj = self.get("es")
        first_fetched_at = obj.fetched_at
        first_hash = obj.content_hash

        self.collect({"e": b"<html>Normas</html>"})

        obj.refresh_from_db()
        self.assertEqual(3, AuthorInstructionsHTML.objects.count())
        self.assertEqual(first_hash, obj.content_hash)
        self.assertGreater(obj.fetched_at, first_fetched_at)

    def test_new_content_updates_raw_html(self):
        self.collect({"e": b"<html>Normas</html>"})
        self.collect({"e": b"<html>Nuevas normas</html>"})

        obj = self.get("es")
        self.assertEqual("<html>Nuevas normas</html>", obj.raw_html)
        self.assertEqual(
            hashlib.sha256(b"<html>Nuevas normas</html>").hexdigest(), obj.content_hash
        )

    def test_failure_keeps_previous_raw_html(self):
        self.collect({"e": b"<html>Normas</html>"})
        self.collect({})

        obj = self.get("es")
        self.assertEqual(
            choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_NOT_FOUND, obj.status
        )
        self.assertEqual("<html>Normas</html>", obj.raw_html)


class GetExtractedHTMLTest(TestCase):
    def setUp(self):
        collection = Collection.objects.create(acron3="per", domain="www.scielo.org.pe")
        self.scielo_journal = SciELOJournal.objects.create(
            collection=collection,
            journal=Journal.objects.create(title="Apuntes"),
            journal_acron="apuntes",
        )
        for language, html, status in (
            ("es", "<p>Normas</p>", choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK),
            ("pt", "<p>Normas pt</p>", choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK),
            ("en", "<p>Rules</p>", choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_ERROR),
        ):
            AuthorInstructionsHTML.objects.create(
                scielo_journal=self.scielo_journal,
                language=language,
                extracted_html=html,
                status=status,
            )

    def test_page_language_comes_first(self):
        self.assertEqual(
            "<p>Normas pt</p>",
            AuthorInstructionsHTML.get_extracted_html(self.scielo_journal, "pt-br"),
        )

    def test_falls_back_in_collect_order(self):
        self.assertEqual(
            "<p>Normas</p>",
            AuthorInstructionsHTML.get_extracted_html(self.scielo_journal, "en"),
        )

    def test_html_is_sanitized(self):
        AuthorInstructionsHTML.objects.filter(language="es").update(
            extracted_html=(
                '<p onclick="steal()">Normas<script>steal()</script></p>'
                '<a href="javascript:steal()">enlace</a><iframe src="//x.org"></iframe>'
            )
        )

        html = AuthorInstructionsHTML.get_extracted_html(self.scielo_journal, "es")

        self.assertIn("Normas", html)
        self.assertIn("enlace", html)
        for unsafe in ("steal", "onclick", "javascript:", "<script", "<iframe"):
            self.assertNotIn(unsafe, html)


class CollectClassicWebsitePageHTMLTest(TestCase):
    def setUp(self):
        self.journal = Journal.objects.create(title="Apuntes")
        self.items = {}
        for acron3 in ("arg", "mex", "scl"):
            collection = Collection.objects.create(
                acron3=acron3, domain=f"www.{acron3}.org", is_active=True
            )
            self.items[acron3] = SciELOJournal.objects.create(
                collection=collection, journal=self.journal, journal_acron="apuntes"
            )

    def acrons(self, **kwargs):
        return set(
            get_scielo_journals_queryset(AuthorInstructionsHTML, **kwargs).values_list(
                "collection__acron3", flat=True
            )
        )

    def test_exclude_collections(self):
        self.assertEqual(
            {"mex"}, self.acrons(exclude_collection_acron_list=["arg", "scl"])
        )

    def test_include_and_exclude_collections(self):
        self.assertEqual(
            {"arg"},
            self.acrons(
                collection_acron_list=["arg", "mex"],
                exclude_collection_acron_list=["mex"],
            ),
        )

    def test_only_missing(self):
        for language, _label in choices.CLASSIC_WEBSITE_PAGE_LANGUAGES:
            AuthorInstructionsHTML.objects.create(
                scielo_journal=self.items["arg"],
                language=language,
                status=choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK,
            )
        AuthorInstructionsHTML.objects.create(
            scielo_journal=self.items["mex"],
            language="es",
            status=choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK,
        )
        AuthorInstructionsHTML.objects.create(
            scielo_journal=self.items["mex"],
            language="pt",
            status=choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_NOT_FOUND,
        )
        self.assertEqual({"mex", "scl"}, self.acrons(only_missing=True))

    def test_ignores_collections_without_domain(self):
        Collection.objects.filter(acron3="mex").update(domain=None)
        Collection.objects.filter(acron3="scl").update(domain="")
        self.assertEqual({"arg"}, self.acrons())

    def test_ignores_journals_without_acronym(self):
        self.items["scl"].journal_acron = ""
        self.items["scl"].save()
        self.assertEqual({"arg", "mex"}, self.acrons())

    def test_dispatches_one_task_per_journal(self):
        with patch("journal.tasks.group") as mocked_group:
            collect_author_instructions_html(
                anchor_collection_acron_list=["scl"],
                base_url="https://classic.example.org",
            )

        kwargs = {
            signature.kwargs["scielo_journal_id"]: signature.kwargs
            for signature in mocked_group.call_args.args[0]
        }
        self.assertEqual({item.id for item in self.items.values()}, set(kwargs))
        self.assertTrue(kwargs[self.items["scl"].id]["anchor"])
        self.assertFalse(kwargs[self.items["mex"].id]["anchor"])
        for item in kwargs.values():
            self.assertEqual("journal.AuthorInstructionsHTML", item["model_label"])
            self.assertEqual("https://classic.example.org", item["base_url"])
        mocked_group.return_value.apply_async.assert_called_once()
