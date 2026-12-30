"""The jobs a run of a stage puts on the queue of its book when it ends well.

A run that ends well queues a collection of the book's versions that are no longer current, behind itself, so their
files go as soon as the run has replaced them, without the user asking. A run of the page split that made pages is
followed by the detection of the content of the pages that have none, and a run of the stage that places the pages on
the sheet of the book by the drawing of the leaves of another size and a run of the stage over them, which has the owner
of the run, so its steps send the same keys of the providers.
"""

from typing import TYPE_CHECKING

from bookreviver.domain.jobs import JobKind, StageRun
from bookreviver.domain.stages import Stage
from bookreviver.services.leaves import Leaves

if TYPE_CHECKING:
    from bookreviver.core.book import Book
    from bookreviver.domain.jobs import Job
    from bookreviver.services.job_starter import JobStarter
    from bookreviver.services.pages import PageService


class RunFollowUps:
    """Puts the jobs that follow from a run of a stage on the queue of its book."""

    def __init__(self, *, starter: JobStarter, pages: PageService) -> None:
        """Queue through the starter and the page service.

        :param starter: Putter of new jobs on the queue of a book, which queues the collection after a run and the run
                        that passes the leaves drawn again through its stage.
        :type starter: JobStarter
        :param pages: The page service, which queues the detection of the content of the pages a split made and draws
                      the leaves of the book again on the sheet a run placed the pages on.
        :type pages: PageService
        """
        self._starter = starter
        self._pages = pages

    async def follow(self, book: Book, job: Job, *, done: bool) -> None:
        """Queue what follows from a run that ended well.

        :param book: The open book.
        :type book: Book
        :param job: The run that ended.
        :type job: Job
        :param done: Whether the run processed at least one page, which the detection follows from.
        :type done: bool
        """
        # The collection is put at the end of the queue, so the book is never free between this job and it
        self._starter.queue_collection(book)
        if done and job.stage is Stage.PAGE_SPLIT:
            self._pages.detect_new_pages(book)
        # A run that found every page fresh still draws the leaves an earlier run left waiting
        if job.stage is Leaves.SHEET_STAGE and not job.asked(StageRun).follows_sheet:
            await self._redraw_leaves(book, job)

    async def _redraw_leaves(self, book: Book, job: Job) -> None:
        """Draw the leaves of the book again on the sheet the run placed its pages on, and run the stage over them.

        Only a step the run went through counts, so a run that stops before the step of the sheet draws no leaf and
        leaves the stage of the leaves as it was. A leaf passes every step, so the result of the stage keeps the leaf it
        read until the stage passes the new one. Both jobs follow from the running one, and a job put next up goes right
        after the running job, ahead of the one put next up before it, so the run of the leaves is put first and the
        drawing of the leaves goes ahead of it. The run of the leaves goes as far as the run did, follows the sheet, so
        it draws no leaf again: a leaf whose drawing fails waits for the next run of the stage instead of queueing runs
        without end. It has the owner of the run, whose keys its steps send.

        :param book: The open book.
        :type book: Book
        :param job: The run that ended.
        :type job: Job
        """
        run = job.asked(StageRun)
        redraw = await self._pages.follow_sheet(book, run.through_step_id)
        if not redraw.pages:
            return

        leaves = StageRun(
            stage=run.stage, page_ids=redraw.pages, through_step_id=run.through_step_id, follows_sheet=True
        )
        await self._starter.enqueue(book, JobKind.RUN_STAGE, leaves, next_up=True, owner=job.owner)
        if redraw.pending:
            self._pages.prepare_next(book)
