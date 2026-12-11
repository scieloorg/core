class XMLSPSArticleSaveError(Exception): ...


class LicenseDoesNotExist(Exception): ...


class LoadArticlePublisherNameException(Exception): ...


class LoadArticleFundingError(Exception): ...


class LoadArticleTocSectionError(Exception): ...


class LoadArticleKeywordError(Exception): ...


class LoadArticleAbstractError(Exception): ...


class LoadArticleContribError(Exception): ...


class LoadArticleCollabError(Exception): ...


class LoadArticleTitleError(Exception): ...


class LoadArticleSponsorError(Exception): ...


class LoadArticleIssueError(Exception): ...


class ArticlePidV2IssuePIDMismatchError(Exception):
    """O PID v2 do artigo não corresponde ao PID do fascículo (AMIssue)"""

    def __init__(self, article, mismatches):
        self.article = article
        # [{"collection": acron3, "issue_pid": pid do AMIssue}]
        self.mismatches = mismatches
        super().__init__(
            f"pid_v2 {article.pid_v2} of {article} does not match issue PIDs: {mismatches}"
        )


class ArticlePidV2JournalNotFoundError(Exception):
    """O ISSN do PID v2 do artigo não corresponde a nenhum SciELOJournal do periódico"""

    def __init__(self, article):
        self.article = article
        super().__init__(
            f"pid_v2 {article.pid_v2} of {article} does not match any "
            f"issn_scielo of {article.journal}"
        )
