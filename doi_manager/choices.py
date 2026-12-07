from django.utils.translation import gettext_lazy as _

# situação do depósito (lote enviado à Crossref)
DEPOSIT_STATUS_PREPARED = "prepared"
DEPOSIT_STATUS_SUBMITTED = "submitted"
DEPOSIT_STATUS_SUCCESS = "success"
DEPOSIT_STATUS_PARTIAL = "partial"
DEPOSIT_STATUS_FAILURE = "failure"

DEPOSIT_STATUS = [
    (DEPOSIT_STATUS_PREPARED, _("Prepared")),
    (DEPOSIT_STATUS_SUBMITTED, _("Submitted")),
    (DEPOSIT_STATUS_SUCCESS, _("Success")),
    (DEPOSIT_STATUS_PARTIAL, _("Partial success")),
    (DEPOSIT_STATUS_FAILURE, _("Failure")),
]

# resultado do registro de cada DOI do depósito
ITEM_STATUS_PENDING = "pending"
ITEM_STATUS_SUCCESS = "success"
ITEM_STATUS_WARNING = "warning"
ITEM_STATUS_FAILURE = "failure"

ITEM_STATUS = [
    (ITEM_STATUS_PENDING, _("Pending")),
    (ITEM_STATUS_SUCCESS, _("Success")),
    (ITEM_STATUS_WARNING, _("Warning")),
    (ITEM_STATUS_FAILURE, _("Failure")),
]

# tipos de registro da Crossref (as taxas variam por tipo)
RECORD_TYPE_JOURNAL_ARTICLE = "journal_article"
RECORD_TYPE_JOURNAL_ISSUE = "journal_issue"
RECORD_TYPE_JOURNAL_TITLE = "journal_title"
RECORD_TYPE_OTHER = "other"

RECORD_TYPE = [
    (RECORD_TYPE_JOURNAL_ARTICLE, _("Journal article")),
    (RECORD_TYPE_JOURNAL_ISSUE, _("Journal issue")),
    (RECORD_TYPE_JOURNAL_TITLE, _("Journal title")),
    (RECORD_TYPE_OTHER, _("Other")),
]

# categoria do conteúdo para a fatura: recente (current) ou antigo (backfile)
CONTENT_CURRENT = "current"
CONTENT_BACKFILE = "backfile"

CONTENT_CATEGORY = [
    (CONTENT_CURRENT, _("Current content")),
    (CONTENT_BACKFILE, _("Backfile content")),
]

# linhas da fatura: registros novos recentes e antigos são cobrados;
# atualizações (DOI já registrado antes) não são cobradas
INVOICE_LINE_UPDATE = "update"

INVOICE_LINE_CATEGORY = CONTENT_CATEGORY + [
    (INVOICE_LINE_UPDATE, _("Update (not charged)")),
]

# situação da fatura
INVOICE_STATUS_DRAFT = "draft"
INVOICE_STATUS_ISSUED = "issued"
INVOICE_STATUS_PAID = "paid"

INVOICE_STATUS = [
    (INVOICE_STATUS_DRAFT, _("Draft")),
    (INVOICE_STATUS_ISSUED, _("Issued")),
    (INVOICE_STATUS_PAID, _("Paid")),
]
