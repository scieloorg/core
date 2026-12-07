from django.utils.translation import gettext_lazy as _

# situação do depósito (lote enviado à Crossref)
DEPOSIT_STATUS_PREPARED = "prepared"
DEPOSIT_STATUS_SUBMITTED = "submitted"
DEPOSIT_STATUS_SUCCESS = "success"
DEPOSIT_STATUS_PARTIAL = "partial"
DEPOSIT_STATUS_FAILURE = "failure"
# o DOI não é de um prefixo do histórico do periódico (não é depositado)
DEPOSIT_STATUS_NOT_APPLICABLE = "not_applicable"

DEPOSIT_STATUS = [
    (DEPOSIT_STATUS_PREPARED, _("Prepared")),
    (DEPOSIT_STATUS_SUBMITTED, _("Submitted")),
    (DEPOSIT_STATUS_SUCCESS, _("Success")),
    (DEPOSIT_STATUS_PARTIAL, _("Partial success")),
    (DEPOSIT_STATUS_FAILURE, _("Failure")),
    (DEPOSIT_STATUS_NOT_APPLICABLE, _("Not applicable")),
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

# origem da senha da conta Crossref (a senha não é guardada no banco)
PASSWORD_SOURCE_ENV_VAR = "env_var"
PASSWORD_SOURCE_SECRET_FILE = "secret_file"

PASSWORD_SOURCE = [
    (PASSWORD_SOURCE_ENV_VAR, _("Environment variable")),
    (PASSWORD_SOURCE_SECRET_FILE, _("Secret file (Docker / Kubernetes secret)")),
]

# servidor da Crossref: produção ou teste (test.crossref.org)
CROSSREF_SERVER_PRODUCTION = "production"
CROSSREF_SERVER_TEST = "test"

CROSSREF_SERVER = [
    (CROSSREF_SERVER_PRODUCTION, _("Production")),
    (CROSSREF_SERVER_TEST, _("Test")),
]

# como o depósito foi disparado
DEPOSIT_TRIGGER_AUTOMATIC = "automatic"
DEPOSIT_TRIGGER_MANUAL = "manual"

DEPOSIT_TRIGGER = [
    (DEPOSIT_TRIGGER_AUTOMATIC, _("Automatic")),
    (DEPOSIT_TRIGGER_MANUAL, _("Manual")),
]

# eventos do depósito (linha do tempo, como LogEvent do doi_request)
EVENT_STAGE_TRIAGE = "triage"
EVENT_STAGE_XML = "xml"
EVENT_STAGE_SUBMISSION = "submission"
EVENT_STAGE_FEEDBACK = "feedback"

EVENT_STAGE = [
    (EVENT_STAGE_TRIAGE, _("Triage")),
    (EVENT_STAGE_XML, _("XML")),
    (EVENT_STAGE_SUBMISSION, _("Submission")),
    (EVENT_STAGE_FEEDBACK, _("Crossref result")),
]

EVENT_STATUS_INFO = "info"
EVENT_STATUS_SUCCESS = "success"
EVENT_STATUS_WARNING = "warning"
EVENT_STATUS_ERROR = "error"

EVENT_STATUS = [
    (EVENT_STATUS_INFO, _("Info")),
    (EVENT_STATUS_SUCCESS, _("Success")),
    (EVENT_STATUS_WARNING, _("Warning")),
    (EVENT_STATUS_ERROR, _("Error")),
]
