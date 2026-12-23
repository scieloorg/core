class LegacyKeysNotFoundError(Exception):
    """O registro não tem chaves legadas (AM*) para as coleções solicitadas"""

    def __init__(self, obj, collection_acron_list=None, is_active=None):
        self.obj = obj
        self.collection_acron_list = collection_acron_list
        self.is_active = is_active
        super().__init__(
            f"No legacy keys found for {obj} "
            f"(collection_acron_list={collection_acron_list}, is_active={is_active})"
        )


class LegacyKeysExportNotAllowedError(Exception):
    """
    O registro tem chaves legadas, mas nenhuma permite exportação para o
    ArticleMeta (allow_export_to_am=False). Bloqueio intencional, não é falha.
    """

    def __init__(self, obj, collection_acron_list=None):
        self.obj = obj
        self.collection_acron_list = collection_acron_list
        super().__init__(
            f"Export of {obj} to ArticleMeta is not allowed "
            f"(collection_acron_list={collection_acron_list})"
        )
