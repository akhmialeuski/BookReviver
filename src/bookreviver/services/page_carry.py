"""Carrying the shape a page has set by hand for a step over to other pages.

The user sets the shape of a step by hand on one page, and the pages after it, the pages the user selected or every
page the step processes should have the same. A carry-over takes the manual edit of the source page, the whole shape and
not a part of it, and writes it as the manual edit of each target page, which touches the settings of the page not at
all. A page that has a shape of its own set by hand is skipped and counted, unless the user asked to write over it,
since that shape was set for that page on purpose. A page that has the shape already is left as it is and is not
counted as skipped. An edit that is a mask, such as the strokes of an eraser, and regions that hold the strokes of the
paper tools belong to the picture of one page and are not carried, since a stroke over a stain on one page would erase
the text that lies there on another.

The pages of the same kind are those of the kind of the page the shape is taken from, which are processed by the same
recipe. A page that shows a leaf the program drew passes every step unchanged, so a shape there would do nothing. The
pages the user selected are written as they are chosen.

All the changes are one batch of the history, from a carry-over, so one undo takes the shape back from every page. The
carry-over leaves the stage of each page that changed stale and processes nothing, like any change of an edit.
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from bookreviver.core.content import BookContent
from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.geometry import Regions, TextCorrections
from bookreviver.domain.history import CarryOver, ChangeSource
from bookreviver.domain.page_steps import CarryScope, PageStepState, StepLayer
from bookreviver.domain.pages import PageOrigin
from bookreviver.services.page_batches import PageBatch
from bookreviver.services.recipes import find_step

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.core.book import Book
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.page_steps import CarryRequest, PageStepKey
    from bookreviver.domain.pages import Page
    from bookreviver.ports.persistence import BookRepositories

SELECTED_NEEDS_PAGES: str = 'A carry-over to the selected pages names at least one page.'
MASK_NOT_CARRIED: str = 'The edit of this step is a mask painted on one page, which no other page can take.'
PICTURE_NOT_CARRIED: str = 'The paper strokes of this step belong to one page, which no other page can take.'
LINES_NOT_CARRIED: str = 'The corrections of this step belong to the lines of one page, which no other page prints.'


class CarryOverService:
    """Carries the shape a page has set by hand over to the following, the selected or the same kind pages."""

    async def carry(self, book: Book, request: CarryRequest) -> CarryOver:
        """Write the shape a page has set by hand for a step to other pages, as one batch.

        :param book: The open book.
        :type book: Book
        :param request: The source page and the step, and the pages the shape goes to.
        :type request: CarryRequest
        :returns: The batch, the changes written and the pages skipped for a shape of their own.
        :rtype: CarryOver
        :raises NotFoundError: If the book has no such page or step, no recipe of the stage of the step holds it, or the
                               source page has no shape set by hand.
        :raises InvalidParametersError: If the scope is the selected pages and none is named, or the edit cannot be
                                        carried.
        """

        def work(repos: BookRepositories, _book_record: BookRecord) -> CarryOver:
            """Write the shape to every target page as one batch, which leaves their stages stale.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it, which the work does not need.
            :type _book_record: BookRecord
            :returns: The batch, the changes written and the pages skipped.
            :rtype: CarryOver
            :raises NotFoundError: If the book has no such page or step, no recipe of the stage of the step holds it, or
                                   the source page has no shape set by hand.
            :raises InvalidParametersError: If the scope is the selected pages and none is named, or the edit cannot be
                                            carried.
            """
            source = repos.pages.get(request.step.page_id)
            key = BookContent(repos).page_step(request.step)
            shape = self._hand_shape(repos, key)
            targets = self._targets(repos, request, source)

            stored = {
                state.page_id: state
                for state in repos.page_step_states.list_for_step([page.id for page in targets], key.stage, key.step_id)
            }
            moment = datetime.now(UTC)
            carried: list[PageStepState] = []
            skipped: list[PageId] = []

            for page in targets:
                state = stored.get(page.id) or PageStepState(
                    page_id=page.id, stage=key.stage, step_id=key.step_id, updated_at=moment
                )
                if state.layer(StepLayer.HAND) == shape:
                    continue
                if state.edit is not None and not request.overwrite:
                    skipped.append(page.id)
                    continue
                carried.append(state)

            batch = PageBatch(repos=repos, source=ChangeSource.CARRY_OVER, moment=moment)
            for state in carried:
                batch.write(state, StepLayer.HAND, shape)
            changes = batch.flush()
            return CarryOver(batch_id=batch.batch_id, changes=tuple(changes), skipped=tuple(skipped))

        return await book.change(work)

    @staticmethod
    def _hand_shape(repos: BookRepositories, key: PageStepKey) -> dict[str, Any] | None:
        """Return the shape the source page has set by hand for the step, which a carry-over writes to other pages.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param key: The source page, the stage and the step.
        :type key: PageStepKey
        :returns: The hand layer of the step on the source page.
        :rtype: dict[str, Any] | None
        :raises NotFoundError: If no recipe of the stage has the step, or the source page has no shape set by hand.
        :raises InvalidParametersError: If the edit is a mask, holds paper strokes or corrects the lines of the text,
                                        which are never carried.
        """
        find_step(repos.recipes, key)
        stored = repos.page_step_states.find(key)

        if stored is None or stored.edit is None:
            raise NotFoundError(key)
        if stored.edit.mask_key is not None:
            raise InvalidParametersError(MASK_NOT_CARRIED)
        if isinstance(stored.edit.geometry, Regions) and stored.edit.geometry.marks_the_picture:
            raise InvalidParametersError(PICTURE_NOT_CARRIED)
        if isinstance(stored.edit.geometry, TextCorrections):
            raise InvalidParametersError(LINES_NOT_CARRIED)

        return stored.layer(StepLayer.HAND)

    @staticmethod
    def _targets(repos: BookRepositories, request: CarryRequest, source: Page) -> Sequence[Page]:
        """Choose the pages a carry-over goes to, which are never the source page and never a placeholder.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param request: The carry-over, whose source page is left out and whose scope says which pages are chosen.
        :type request: CarryRequest
        :param source: The page the shape is taken from, whose kind says which pages the step processes for it.
        :type source: Page
        :returns: The pages in book order for the following pages and the pages of the kind, and as read for the
                  selected ones.
        :rtype: Sequence[Page]
        :raises NotFoundError: If a selected page is not one of the book.
        :raises InvalidParametersError: If the scope is the selected pages and none is named.
        """
        source_id = request.step.page_id
        if request.scope is CarryScope.SELECTED:
            if not request.page_ids:
                raise InvalidParametersError(SELECTED_NEEDS_PAGES)
            candidates = repos.pages.list_by_ids(request.page_ids)
        else:
            book = repos.pages.list_all()
            if request.scope is CarryScope.FOLLOWING:
                book = book[next((index for index, page in enumerate(book) if page.id == source_id), -1) + 1 :]
            candidates = [page for page in book if not page.is_leaf and page.recipe_kind is source.recipe_kind]
        return [page for page in candidates if page.id != source_id and page.origin is not PageOrigin.PLACEHOLDER]
