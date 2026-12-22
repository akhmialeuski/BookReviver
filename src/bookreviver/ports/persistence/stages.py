"""The repository port of the records of the stages of the pages, each naming the current version of one stage."""

from abc import abstractmethod
from typing import TYPE_CHECKING

from bookreviver.domain.stages import PageStage, PageStageKey
from bookreviver.ports.persistence.base import KeyedRepository

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from bookreviver.domain.ids import (
        PageId,
        PageVersionId,
    )
    from bookreviver.domain.stage_summaries import StageTally, StepTally
    from bookreviver.domain.stages import Stage, StaleReason
    from bookreviver.domain.versions import ProcessorRef


class PageStageRepository(KeyedRepository[PageStage, PageStageKey]):
    """The current version of each stage of each page, addressed by the page and the stage.

    Deleting a page removes its records. A record keeps its row when its head version or its recipe is deleted, and
    loses only that reference. Storing a record raises ``NotFoundError`` when its page, its head version or its recipe
    is not stored, and ``find`` returns None for a stage that has not run on the page.

    :ivar stale_reason: What the operation of this transaction is, for the records it makes stale, or None when it names
                        nothing. It never decides whether a record is stale.
    """

    stale_reason: StaleReason | None = None

    def name_cause(self, cause: StaleReason) -> None:
        """Name the cause of the records this transaction makes stale, unless the operation named one.

        A write that serves many operations names its own cause through this method, so the cause an operation named
        before the write stands.

        :param cause: Cause of a write whose operation named none.
        :type cause: StaleReason
        """
        if self.stale_reason is None:
            self.stale_reason = cause

    @abstractmethod
    def list_for_page(self, page_id: PageId) -> Sequence[PageStage]:
        """Return the records of one page in the order of the stages.

        :param page_id: Page owning the records.
        :type page_id: PageId
        :returns: Every record of the page.
        :rtype: Sequence[PageStage]
        """

    @abstractmethod
    def list_for_pages(self, page_ids: Collection[PageId]) -> Sequence[PageStage]:
        """Return the records of several pages in one read, by page and then in the order of the stages.

        :param page_ids: Pages whose records are read.
        :type page_ids: Collection[PageId]
        :returns: Every record of those pages.
        :rtype: Sequence[PageStage]
        """

    @abstractmethod
    def list_replaced(self, stage: Stage, processor: ProcessorRef) -> Sequence[PageStage]:
        """Return the records of a stage of the book whose current version a replaced version of a processor made.

        :param stage: The stage whose records are read.
        :type stage: Stage
        :param processor: The processor by key and installed version: a record is returned when its current version was
                          made by the same key in another version, whatever the state of the record.
        :type processor: ProcessorRef
        :returns: The records, by page identifier.
        :rtype: Sequence[PageStage]
        """

    @abstractmethod
    def list_for_stage(self, stage: Stage) -> Sequence[PageStage]:
        """Return the records of one stage over the pages of a book, by page identifier.

        :param stage: The stage.
        :type stage: Stage
        :returns: Every record of the stage in the book.
        :rtype: Sequence[PageStage]
        """

    @abstractmethod
    def step_tally(self) -> Sequence[StepTally]:
        """Count the pages of every stage of a book that a run stopped at each step, in one grouped query.

        Only pages with an image are counted, and a record that failed is left out, since its step belongs to a run that
        did not end. A page run through every step that is on has no step and is not counted.

        :returns: One tally for each step of a stage that a page stopped at, in no particular order.
        :rtype: Sequence[StepTally]
        """

    @abstractmethod
    def head_ids(self) -> Collection[PageVersionId]:
        """Return the identifiers of the versions that are the current version of a stage of a page of the book.

        :returns: The distinct head versions.
        :rtype: Collection[PageVersionId]
        """

    @abstractmethod
    def tally(self) -> Sequence[StageTally]:
        """Count the records of every stage of the book by state, in one grouped query.

        Only pages with an image are counted, so a placeholder never is. A page counts as marked for review when the
        current version of its record carries a review mark the user has not marked good, and the record is not failed,
        which is ``PageVersion.open_review``. A page counts toward check
        when its record is stale or failed or the page is marked, once however many of these hold. A stage that no page
        has a record of has no tally.

        :returns: One tally for each stage that has a record, in no particular order.
        :rtype: Sequence[StageTally]
        """
