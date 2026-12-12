from django.shortcuts import render
from django.utils.translation import gettext_lazy as _

from article.report.source_dates import monthly_source_date_range


def article_source_dates_view(request):
    return render(
        request,
        "article/report/source_dates.html",
        {
            "rows": monthly_source_date_range(),
            "header_title": _("Article Source Dates by Month"),
            "page_title": _("Article Source Dates by Month"),
            "header_icon": "table",
        },
    )
