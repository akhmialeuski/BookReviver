"""The upkeep of the stage records of a book: the one place that says whether the result of a stage is up to date.

Whoever changes something a stage reads, a setting, an edit, a recipe, the place or the kind of a page, the version an
earlier stage stands on, writes that thing and names the cause of the change in ``stale_reason`` of the repository of
the stage records. When the change of the book has done its work and before it commits, the database of the book hands
the upkeep what the change wrote of the things the stages read, as ``WrittenInputs``, and the upkeep judges the records
that may read it: those of the pages that were written, those of the pages from the place a page was added at, removed
from or moved over, since each of them may stand on the other side of the book now, and those of the whole book when a
recipe, a value of a part of the book or the processors the book was checked against were written. The right half of a
scan is made by what the left half keeps, so it is judged with the left one.

A record is judged by ``StageFreshness``, which works out the identifier the inputs of its stage give now. A record
whose current version was accepted in this change has no basis yet and takes that identifier as its basis. Any other is
up to date while its inputs give its basis and stale when they give another, so a page whose inputs go back to what
they were is up to date again with nothing computed. A record that failed, one of a stage done by hand and one whose
processor is not installed are not worked out and stay as they are.

The cause decides nothing about freshness. It only says why a record the upkeep finds stale went out of date: the
cause the operation named, the order for a page the change only moved, and the processors for a check against other
versions. ``PageStage.judged`` keeps the cause of a record that was already stale while the change wrote nothing it
reads, and drops it when a second change of another cause reaches the record.

The upkeep is synchronous and reads and writes through the repositories it is given, so it runs inside the transaction
of the change and the records commit with what made them stale.
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from attrs import evolve

from bookreviver.domain.pages import Page
from bookreviver.domain.stages import Stage
from bookreviver.services.stage_freshness import StageFreshness

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from bookreviver.core.plugins import ProcessorCatalog
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.stages import PageStage, WrittenInputs
    from bookreviver.ports.persistence import BookRepositories


class StageUpkeep:
    """Keeps the stage records of a book in step with the inputs of their stages, built once by the container."""

    def __init__(self, *, processors: ProcessorCatalog) -> None:
        """Judge the records against the processors of the application.

        :param processors: The processors the application can run, with the versions installed.
        :type processors: ProcessorCatalog
        """
        self.freshness = StageFreshness(processors=processors)

    def keep(self, repos: BookRepositories, written: WrittenInputs) -> None:
        """Judge the records that read what a change wrote, in the transaction of the change.

        :param repos: Repositories of the transaction of the change.
        :type repos: BookRepositories
        :param written: What the change wrote of the things the stages of the pages read.
        :type written: WrittenInputs
        """
        if written.nothing:
            return

        if written.book:
            self._write(repos, self.every_record(repos), written)
            return

        page_ids: set[PageId] = set(written.page_ids)
        if written.moved_from is not None:
            order = repos.pages.order()
            page_ids.update(page_id for page_id, key in order.keys.items() if key >= written.moved_from)
        if not page_ids:
            return

        records = repos.page_stages.list_for_pages(page_ids)
        # A page that was written and has a record is stored, while one the change deleted has neither
        if halves := self._other_halves(repos, {record.page_id for record in records}) - page_ids:
            records = [*records, *repos.page_stages.list_for_pages(halves)]

        self._write(repos, records, written)

    @staticmethod
    def _other_halves(repos: BookRepositories, page_ids: Collection[PageId]) -> set[PageId]:
        """Find the pages that are made by what a written page keeps: the other half of the scan of a left half.

        The split of a scan makes both halves by what the left one keeps for the step, so a write to a left half is a
        write to an input of the right one. The pages of one scan are read for one left half, and the pages of the book
        once for more.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param page_ids: The pages a change wrote that are stored.
        :type page_ids: Collection[PageId]
        :returns: The other pages of the scans the written left halves are of.
        :rtype: set[PageId]
        """
        if not page_ids:
            return set()
        scan_ids = {
            page.scan_id
            for page in repos.pages.list_by_ids(page_ids)
            if page.scan_id is not None and page.slot == Page.LEFT_HALF
        }
        if not scan_ids:
            return set()
        pages = repos.pages.list_all() if len(scan_ids) > 1 else repos.pages.list_for_scan(next(iter(scan_ids)))
        return {page.id for page in pages if page.scan_id in scan_ids}

    @staticmethod
    def every_record(repos: BookRepositories) -> list[PageStage]:
        """Read the records of every stage a recipe runs, over the whole book.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :returns: The records, a stage at a time.
        :rtype: list[PageStage]
        """
        records: list[PageStage] = []
        for stage in Stage:
            if not stage.manual:
                records.extend(repos.page_stages.list_for_stage(stage))
        return records

    def out_of_step(
        self, repos: BookRepositories, records: Sequence[PageStage], written: WrittenInputs
    ) -> list[PageStage]:
        """Give the records whose basis or state is not what the inputs of their stages give now, as they should be.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param records: Records read in that transaction.
        :type records: Sequence[PageStage]
        :param written: What the change wrote, which gives the cause of each record it takes out of date.
        :type written: WrittenInputs
        :returns: Each such record with its basis, its state and its cause put right, and none of the records that are
                  in step.
        :rtype: list[PageStage]
        """
        expected = self.freshness.expected(repos, records)
        moment = datetime.now(UTC)
        changed: list[PageStage] = []

        for record in records:
            if (inputs_id := expected.get(record.key)) is None:
                continue
            if record.basis_id is None:
                # The version was accepted in this change, under the inputs the change leaves
                changed.append(evolve(record, basis_id=inputs_id))
                continue

            cause = written.reason(record.page_id, command=repos.page_stages.stale_reason)
            if (judged := record.judged(inputs_id, cause=cause, at=moment)) is not record:
                changed.append(judged)

        return changed

    def _write(self, repos: BookRepositories, records: Sequence[PageStage], written: WrittenInputs) -> None:
        """Write the records that are out of step with the inputs of their stages, in one statement.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param records: Records read in that transaction.
        :type records: Sequence[PageStage]
        :param written: What the change wrote.
        :type written: WrittenInputs
        """
        if changed := self.out_of_step(repos, records, written):
            repos.page_stages.save_many(changed)
