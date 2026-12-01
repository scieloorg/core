class TocSectionGetError(Exception):
    def __init__(self, message):
        super().__init__(f"Error while getting TocSection: {message}")


class IssueLegacyPIDNotFoundError(Exception):
    """O Issue não tem AMIssue (PID do fascículo) nas coleções informadas"""

    def __init__(self, issue, collection_acron_list):
        self.issue = issue
        self.collection_acron_list = collection_acron_list
        super().__init__(
            f"{issue} has no legacy PID (AMIssue) for collections {collection_acron_list}"
        )


class IssueLegacyKeyConflictError(Exception):
    """AMIssue (collection, pid) gerado para o Issue já pertence a outro Issue"""

    def __init__(self, issue, conflicts):
        self.issue = issue
        # [{"collection": acron3, "pid": pid, "issue_id": id do outro Issue}]
        self.conflicts = conflicts
        super().__init__(
            f"Legacy keys of {issue} already belong to other issues: {conflicts}"
        )
