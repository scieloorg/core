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
