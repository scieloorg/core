from config import celery_app
from editorialboard.models import EditorialBoardHTML
from journal.tasks import collect_classic_website_page_html


@celery_app.task(bind=True)
def collect_editorial_board_html(
    self,
    user_id=None,
    username=None,
    collection_acron_list=None,
    exclude_collection_acron_list=None,
    only_missing=False,
    editors_anchor_collection_acron_list=None,
    base_url=None,
):
    """
    Coleta o HTML do corpo editorial (edboard.htm). Ver collect_classic_website_page_html.

    Args:
        editors_anchor_collection_acron_list: coleções cuja página tem a âncora
            #editors (ex. ["scl"]). As demais, como o México, seguem o
            recorte do site clássico.
    """
    collect_classic_website_page_html(
        EditorialBoardHTML,
        user_id=user_id,
        username=username,
        collection_acron_list=collection_acron_list,
        exclude_collection_acron_list=exclude_collection_acron_list,
        only_missing=only_missing,
        anchor_collection_acron_list=editors_anchor_collection_acron_list,
        base_url=base_url,
    )
