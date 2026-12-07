class DOIRegistrationFeeNotFoundError(Exception):
    """
    Não há taxa (DOIRegistrationFee) cadastrada para um tipo de registro na
    data do depósito
    """

    def __init__(self, missing):
        # missing: lista de (record_type, data do depósito)
        self.missing = missing
        items = ", ".join(f"{record_type} ({date})" for record_type, date in missing)
        super().__init__(f"DOI registration fee not found: {items}")


class CrossrefPasswordError(Exception):
    """
    Não foi possível obter a senha da conta Crossref (origem não configurada,
    referência inválida ou senha ausente)
    """


class CrossrefRequestError(Exception):
    """
    Falha de comunicação com a Crossref (conexão ou status HTTP diferente
    de 200)
    """
