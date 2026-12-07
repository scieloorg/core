from wagtail.admin.panels import Panel


class DOIInvoiceLinesPanel(Panel):
    """
    Lista somente leitura das linhas da fatura (calculadas, ver
    DOIInvoice.calculate). Não altera o form.
    """

    class BoundPanel(Panel.BoundPanel):
        template_name = "doi_manager/panels/invoice_lines.html"

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            invoice = self.instance
            context["invoice"] = invoice
            context["lines"] = (
                invoice.lines.select_related("fee").all() if invoice and invoice.pk else []
            )
            return context


class DOIDepositEventsPanel(Panel):
    """
    Linha do tempo somente leitura do depósito (triagem, XML, envio e
    resultado da Crossref). Não altera o form.
    """

    class BoundPanel(Panel.BoundPanel):
        template_name = "doi_manager/panels/deposit_events.html"

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            deposit = self.instance
            context["events"] = (
                deposit.events.all() if deposit and deposit.pk else []
            )
            return context
