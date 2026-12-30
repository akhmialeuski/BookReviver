"""The blank leaves of a book: the leaf that stands in place of the scan of a blank page, and the leaf that is added.

A blank page cut from a scan may show a leaf in place of its scan: a white leaf, or one of the colour of the paper of
the neighbouring pages. The leaf is the version of the page order that the processor of the role
``ProcessorRole.BLANK_LEAF`` makes, of the size of the pages of the book, and it becomes the current version of the
page order, so the stages after it read the leaf. A leaf passes every step unchanged, so it is drawn of the sheet the
pages of the book are placed on, and drawn again when a run places them on another (``Leaves.follow_sheet``). The page
keeps its scan and its version, so choosing the scan again removes the record of the page order and the page shows its
scan again.

``Leaves`` belongs to the ``PagesWork`` of a transaction, through which it reaches the repositories, so it writes
through the transaction of its caller, and the caller queues the job that writes the images after it.
"""

import statistics
from datetime import UTC, datetime
from typing import TYPE_CHECKING, ClassVar

from attrs import evolve, frozen

from bookreviver.core.content import BookContent
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.ids import PageVersionId
from bookreviver.domain.images import ColorMode
from bookreviver.domain.pages import BlankFill, NewPageOrigin, PageKind, RecipeKind
from bookreviver.domain.slices import SliceRequest
from bookreviver.domain.stages import PageStageKey, Stage
from bookreviver.domain.step_settings import BlankParam, PaperFill
from bookreviver.domain.versions import PageSize, VersionState
from bookreviver.services.pages_work import PAGE_OF_BATCH

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import PageId, StepId
    from bookreviver.domain.images import Rendition
    from bookreviver.domain.pages import NewPage, Page
    from bookreviver.domain.recipes import Step
    from bookreviver.domain.versions import PageVersion
    from bookreviver.services.pages_work import PagesWork

NO_BOOK_IMAGE: str = (
    'No page of the book that is cut from a scan and part of the book has a recorded size, so a blank leaf has no size '
    'to take. Give the size of the leaf.'
)


@frozen
class LeafRedraw:
    """What drawing the leaves of a book again on its sheet did.

    :ivar pages: The pages whose leaf changed or still waits to be drawn, which every stage that skips them has to pass
                 the new leaf through.
    :ivar dropped: The leaves still waiting for a job that were deleted for being of another size, whose files, if a
                   failed attempt left any, the caller removes after the transaction.
    :ivar pending: Whether a leaf waits for the ``prepare-pages`` job.
    """

    pages: tuple[PageId, ...] = ()
    dropped: tuple[PageVersion, ...] = ()
    pending: bool = False


class Leaves:
    """The blank leaves of the pages of one transaction.

    :cvar PAPER_KINDS: Kinds of page whose paper a leaf may take, which are the pages printed on the paper of the book.
    :cvar PAPER_RADIUS: How many pages on each side of a leaf are looked at for pages to take the paper from.
    :cvar PAPER_PAGES: Most pages a leaf takes its paper from, the nearest ones.
    :cvar SHEET_STAGE: The stage whose recipe for blank pages has the step that brings every page to the sheet of the
                       book, which a leaf takes.
    :ivar work: The pages of the transaction, through which the repositories are reached.
    """

    PAPER_KINDS: ClassVar[frozenset[PageKind]] = frozenset({PageKind.TEXT, PageKind.TITLE})
    PAPER_RADIUS: ClassVar[int] = 10
    PAPER_PAGES: ClassVar[int] = 6
    SHEET_STAGE: ClassVar[Stage] = Stage.GEOMETRY

    def __init__(self, work: PagesWork) -> None:
        """Stand the leaves of a transaction.

        :param work: The pages of the transaction.
        :type work: PagesWork
        """
        self.work = work

    def size(self) -> PageSize:
        """Return the size of a blank leaf that stands level with the pages of the book.

        A leaf has the sheet of the book once the book has one (``sheet``), and before that the median size of the
        pages cut from a scan.

        :returns: The size of the pages of the book, with the median resolution.
        :rtype: PageSize
        :raises ConflictError: If no page of the book has a recorded size yet.
        """
        median = self._median_size()
        if (sheet := self.sheet(through_step_id=None)) is None:
            return median
        return evolve(median, width_px=sheet[0], height_px=sheet[1])

    def sheet(self, through_step_id: StepId | None) -> tuple[int, int] | None:
        """Find the sheet a step of the recipe of blank pages of ``SHEET_STAGE`` brings every page of the book to.

        A leaf passes every step unchanged, so it is drawn of that sheet instead. The sheet is the one the parameters of
        the step set, and while they leave it to the book, the one most pages of the book were placed on by a step of
        the same processor, as the current version of each page records it.

        :param through_step_id: The last step a run went through, whose later steps place no page, or None for every
                                step that is on.
        :type through_step_id: StepId | None
        :returns: The width and the height in pixels, or None while the steps looked at hold no such step or no page
                  was placed on a sheet the book chose.
        :rtype: tuple[int, int] | None
        """
        recipes = self.work.repos.recipes.list_for_stage(self.SHEET_STAGE)
        recipe = next((recipe for recipe in recipes if recipe.kind is RecipeKind.BLANK), None)
        for _, step in () if recipe is None else recipe.indexed_steps_through(through_step_id):
            if (sheet := self._sheet_of(step)) is not None:
                return sheet
        return None

    def _sheet_of(self, step: Step) -> tuple[int, int] | None:
        """Find the sheet one step brings every page to, by its parameters or by the pages it placed.

        :param step: A step of the recipe of blank pages.
        :type step: Step
        :returns: The width and the height in pixels, or None for a step that sets no sheet.
        :rtype: tuple[int, int] | None
        """
        if (book_step := self.work.keeping.book_steps.of(step)) is None:
            return None
        if (size := book_step.page_size(step.params)) is not None:
            return size

        pages = BookContent(self.work.repos).pages
        return pages.common_sheet(pages.made_by(self.SHEET_STAGE, step.processor_key), book_step.page_size)

    def follow_sheet(self, book_record: BookRecord, through_step_id: StepId | None) -> LeafRedraw:
        """Give every leaf of the book whose size is not the sheet of the book the leaf of the sheet.

        A leaf passes every step, so a run that places the pages on another sheet leaves it at the size it was drawn
        with. The leaf of the sheet keeps the fill, the pages the paper is taken from and the resolution of the leaf it
        replaces, so only its size changes. A leaf still waiting for its job counts in place of the current one when its
        page still chooses it, and is deleted when it is of another size: the caller is the run that holds the queue of
        the book, so no job is writing it. A waiting leaf of the sheet is one to draw too, since the job that would
        have drawn it was cancelled, failed or lost. Nothing changes while the book has no sheet, or while the run went
        through no step of the sheet.

        :param book_record: The record of the book owning the leaves.
        :type book_record: BookRecord
        :param through_step_id: The last step the run went through, or None for every step of the stage.
        :type through_step_id: StepId | None
        :returns: The pages whose leaf changed or waits to be drawn, the waiting leaves deleted and whether a leaf waits
                  for the job.
        :rtype: LeafRedraw
        """
        if (sheet := self.sheet(through_step_id)) is None:
            return LeafRedraw()

        repos, blank_leaf = self.work.repos, self.work.keeping.base_versions.blank_leaf
        heads = [
            version
            for version in BookContent(repos).pages.heads(blank_leaf.stage)
            if version.processor == blank_leaf.ref
        ]
        waiting = [
            version
            for version in repos.page_versions.list_to_prepare([blank_leaf.key])
            if version.processor == blank_leaf.ref
        ]

        pages = {
            page.id: page
            for page in repos.pages.list_by_ids(list({version.page_id for version in (*heads, *waiting)}))
            if page.is_leaf
        }
        base_versions = self.work.keeping.base_versions
        chosen = [
            version
            for version in waiting
            if version.page_id in pages and base_versions.chosen_by(pages[version.page_id], version)
        ]
        latest = {version.page_id: version for version in (*heads, *chosen) if version.page_id in pages}

        outdated = {page_id: version for page_id, version in latest.items() if self._size_of(version) != sheet}
        # A leaf of the sheet still waiting was not drawn, when its job was cancelled, failed or lost with a restart
        undrawn = tuple(
            page_id
            for page_id, version in latest.items()
            if page_id not in outdated and version.state is not VersionState.READY
        )
        if not outdated and not undrawn:
            return LeafRedraw()

        dropped = tuple(version for version in chosen if version.page_id in outdated)
        repos.page_versions.delete_many([version.id for version in dropped])

        full = book_record.image_policy.full_format(ColorMode.BILEVEL)
        moment = datetime.now(UTC)
        pending = False
        for page_id, before in outdated.items():
            leaf = self._resized(pages[page_id], before, sheet, full=full, moment=moment)
            pending = self._place(leaf) or pending

        return LeafRedraw(pages=(*outdated, *undrawn), dropped=dropped, pending=pending or bool(undrawn))

    @staticmethod
    def _size_of(version: PageVersion) -> tuple[int, int] | None:
        """Read the width and the height of a leaf.

        :param version: The leaf.
        :type version: PageVersion
        :returns: The width and the height in pixels, or None for a leaf that records no size.
        :rtype: tuple[int, int] | None
        """
        size = PageSize.from_data(version.data)
        return None if size is None else (size.width_px, size.height_px)

    def _resized(
        self, page: Page, before: PageVersion, sheet: tuple[int, int], *, full: Rendition, moment: datetime
    ) -> PageVersion:
        """Build the leaf of a sheet that replaces a leaf of another size, the same leaf but for its size.

        :param page: The page of the leaf.
        :type page: Page
        :param before: The leaf it replaces, whose resolution, fill and pages of the paper it keeps.
        :type before: PageVersion
        :param sheet: The width and the height of the sheet in pixels.
        :type sheet: tuple[int, int]
        :param full: Format of the leaf's ``full`` image.
        :type full: Rendition
        :param moment: Time the version is created.
        :type moment: datetime
        :returns: The leaf, not yet stored.
        :rtype: PageVersion
        """
        known = PageSize.from_data(before.data)
        size = PageSize(width_px=sheet[0], height_px=sheet[1], dpi=None if known is None else known.dpi)
        paper = self._paper_of(page, before) if PaperFill.PAPER.value == before.params.get(BlankParam.FILL) else None
        return self.work.keeping.base_versions.blank(page=page, size=size, full=full, moment=moment, paper_from=paper)

    def _paper_of(self, page: Page, before: PageVersion) -> list[PageVersionId]:
        """Find the pages a leaf of the paper takes its colour from again: the ones it took, while they are kept.

        A collection deletes a version that stopped being current, so a leaf whose pages are gone takes the nearest
        pages again, as a leaf chosen now does.

        :param page: The page of the leaf.
        :type page: Page
        :param before: The leaf it replaces.
        :type before: PageVersion
        :returns: The identifiers of the versions the leaf takes the paper of.
        :rtype: list[PageVersionId]
        """
        named = [PageVersionId(str(version_id)) for version_id in before.params.get(BlankParam.PAPER_FROM, [])]
        if len(self.work.repos.page_versions.list_by_ids(named)) == len(named):
            return named
        return self._paper_sources(page)

    def _place(self, leaf: PageVersion) -> bool:
        """Make a leaf the leaf of its page: current at once when it was made before, else pending for the job.

        :param leaf: The leaf, not yet stored.
        :type leaf: PageVersion
        :returns: Whether the leaf waits for the ``prepare-pages`` job.
        :rtype: bool
        """
        repos, keeping = self.work.repos, self.work.keeping
        made = repos.page_versions.find(leaf.id)
        if made is not None and made.state is VersionState.READY:
            # The same leaf was made before, so it is current again without the job
            key = PageStageKey(leaf.page_id, leaf.stage)
            keeping.records.set_head(repos, key, head_version_id=made.id, recipe_id=None)
            return False

        if made is None:
            repos.page_versions.add(leaf)
        return True

    def size_for(self, new_pages: Sequence[NewPage]) -> PageSize | None:
        """Read the size of the leaves of the book once, when a blank leaf of a batch has no size of its own.

        :param new_pages: The pages of the batch.
        :type new_pages: Sequence[NewPage]
        :returns: The size, or None when every blank leaf has a size.
        :rtype: PageSize | None
        :raises ConflictError: If no page of the book has a size to take the median of, naming the first leaf without
                               one.
        """
        sizeless = (i for i, page in enumerate(new_pages) if page.origin is NewPageOrigin.BLANK and page.size is None)
        if (lacking := next(sizeless, None)) is None:
            return None
        try:
            return self.size()
        except ConflictError as error:
            raise ConflictError(PAGE_OF_BATCH.format(index=lacking, reason=error)) from error

    def added(self, page: Page, size: PageSize, book_record: BookRecord) -> PageVersion:
        """Build the pending base version of a blank leaf the user adds.

        :param page: The new page, whose creation time is the time of the version.
        :type page: Page
        :param size: Size of the leaf.
        :type size: PageSize
        :param book_record: The record of the book, which names the format of its bilevel images.
        :type book_record: BookRecord
        :returns: The version, not yet stored.
        :rtype: PageVersion
        """
        full = book_record.image_policy.full_format(ColorMode.BILEVEL)
        return self.work.keeping.base_versions.blank(page=page, size=size, full=full, moment=page.created_at)

    def stand(self, pages: Sequence[Page], book_record: BookRecord) -> bool:
        """Give pages the image their choice says, and tell whether a job must write leaves that are not made yet.

        A page that shows the scan loses the record of its page order, so its scan is current again. A page that shows
        a leaf gets the pending version of the leaf, or the version that was made already, which is current again
        without the job.

        :param pages: The pages, each with the choice to give effect to as its ``blank_fill``.
        :type pages: Sequence[Page]
        :param book_record: The record of the book owning the pages.
        :type book_record: BookRecord
        :returns: Whether a leaf waits for the ``prepare-pages`` job.
        :rtype: bool
        :raises ConflictError: If a leaf is chosen and no page of the book has a recorded size to give it.
        """
        repos, keeping = self.work.repos, self.work.keeping
        moment = datetime.now(UTC)
        leaves = any(page.blank_fill is not BlankFill.SCAN for page in pages)
        size = self.size() if leaves else None
        full = book_record.image_policy.full_format(ColorMode.BILEVEL)
        pending = False

        for page in pages:
            if size is None or page.blank_fill is BlankFill.SCAN:
                keeping.records.clear(repos, PageStageKey(page.id, Stage.PAGE_ORDER))
                continue

            sources = self._paper_sources(page) if page.blank_fill is BlankFill.PAPER else None
            leaf = keeping.base_versions.blank(page=page, size=size, full=full, moment=moment, paper_from=sources)
            pending = self._place(leaf) or pending

        return pending

    def _median_size(self) -> PageSize:
        """Return the median size of the pages of the book that are cut from a scan.

        The width and the height are the medians of those of the included pages cut from a scan, taken apart, and the
        resolution is the median of theirs, or unknown when no page has one. The median does not follow one fold-out
        map or one cropped scan.

        :returns: The median size.
        :rtype: PageSize
        :raises ConflictError: If no page of the book has a recorded size yet.
        """
        if not (sizes := self.work.repos.page_versions.base_sizes()):
            raise ConflictError(NO_BOOK_IMAGE)
        resolutions = [size.dpi for size in sizes if size.dpi is not None]
        return PageSize(
            width_px=round(statistics.median(size.width_px for size in sizes)),
            height_px=round(statistics.median(size.height_px for size in sizes)),
            dpi=round(statistics.median(resolutions), 1) if resolutions else None,
        )

    def _paper_sources(self, page: Page) -> list[PageVersionId]:
        """Find the versions of the pages nearest to a leaf whose paper the leaf takes the colour of.

        The pages looked at are those of text in a window round the leaf: pages cut from a scan and part of the book,
        which are not leaves themselves and have an image that is ready. The nearest ones are taken, and a leaf with
        none has none to take, which makes it white.

        :param page: The page that becomes a leaf.
        :type page: Page
        :returns: The identifiers of the versions the pages show.
        :rtype: list[PageVersionId]
        """
        pages = self.work.repos.pages
        position = pages.count_before(page)
        first = max(0, position - self.PAPER_RADIUS)
        window = pages.list_window(SliceRequest(offset=first, limit=position - first + self.PAPER_RADIUS + 1))
        near = sorted(
            (
                overview
                for overview in self.work.overviews.of(window.items, first, numbered=False)
                if overview.page.id != page.id
                and overview.page.included
                and not overview.page.is_leaf
                and overview.page.kind in self.PAPER_KINDS
                and overview.image_version is not None
                and overview.image_version.renditions is not None
                and overview.image_version.renditions.ready
            ),
            key=lambda overview: abs(overview.position - position),
        )
        return [overview.image_version.id for overview in near[: self.PAPER_PAGES] if overview.image_version]
