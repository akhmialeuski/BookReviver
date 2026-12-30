"""Where a book prints its page numbers, which the Layout step learns from the numbers it read on the pages.

A number read at the head or the foot of a page is evidence of the place only when it is the number the page prints,
as the sections of the book and the labels written by hand give it, so a date or a chapter number is not taken for it.
The reads of the pages are grouped by the side of the book the page lies on and by where they stand, the head or the
foot and the left, the middle or the right of the page, and every group of enough pages gives one place, the median of
its frames rounded so that a rerun of one page leaves it where it was. A run over some of the pages keeps the places
the book gave most of the other pages, so the pages of one book keep one set of places even where a failed run left a
page with older ones, and a run over every page the step went over finds them again.
"""

import json
from collections import Counter
from functools import cached_property
from statistics import median
from typing import TYPE_CHECKING, Final, override

from attrs import frozen

from bookreviver.core.plugins import BookStep
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.processors import BookMeasures
from bookreviver.domain.sides import PageSide
from bookreviver.domain.step_measures import MIN_READINGS
from bookreviver.domain.step_settings import LayoutParam
from bookreviver.domain.versions import VersionData, VersionState
from bookreviver.plugins.layout.page_numbers import DEFAULT_BOOK_PAGE_NUMBERS, NumberPlace, PageNumbers, same_number

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

    from bookreviver.core.content import BookContent
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.stages import Stage
    from bookreviver.domain.versions import PageVersion

NO_NUMBERS_SEEN: Final[str] = (
    'No page prints the number its label gives where Layout read it. Number the pages in Order and run Layout with '
    'page numbers by the book first.'
)
# The places of a page a number stands in: the head or the foot, and one of three columns across the page
COLUMNS: Final[int] = 3
HALF: Final[float] = 0.5
# The digits of a share of the page a place keeps, a tenth of a pixel on a page of a hundred pixels
PLACE_DIGITS: Final[int] = 3

PlaceKey = tuple[PageSide, bool, int]
PLACES: Final[str] = LayoutParam.PAGE_NUMBER_PLACES


def _key(place: NumberPlace) -> PlaceKey:
    """Give the part of the page a place lies in.

    :param place: The place.
    :type place: NumberPlace
    :returns: The side of its pages, whether it lies in the lower half, and the column it lies in.
    :rtype: PlaceKey
    """
    middle_x, middle_y = place.left + place.width / 2, place.top + place.height / 2
    return place.side, middle_y >= HALF, min(int(middle_x * COLUMNS), COLUMNS - 1)


def _printed(version: PageVersion, label: str, side: PageSide) -> Iterable[NumberPlace]:
    """Give the places of the numbers a version read that are the number its page prints.

    :param version: A version of the Layout step.
    :type version: PageVersion
    :param label: The number the page prints.
    :type label: str
    :param side: The side of the book the page lies on.
    :type side: PageSide
    :returns: The place of every read of that number.
    :rtype: Iterable[NumberPlace]
    """
    width, height = version.data.get(VersionData.SOURCE_WIDTH_PX), version.data.get(VersionData.SOURCE_HEIGHT_PX)
    if not width or not height:
        return

    for read in version.data.get(VersionData.NUMBER_READS) or ():
        if same_number(str(read[PageNumbers.READ_KEY]), label):
            yield NumberPlace.of(side, Rect.from_data(read[PageNumbers.RECT_KEY]), (width, height))


@frozen
class BookNumbers:
    """The numbers the pages of a book print and the side of the book each page lies on.

    :ivar labels: The number every page that prints one prints, by page.
    :ivar sides: The side of the book every page lies on, by page.
    """

    labels: Mapping[PageId, str]
    sides: Mapping[PageId, PageSide]

    @classmethod
    def of(cls, content: BookContent) -> BookNumbers:
        """Read the printed numbers and the sides of the pages of a book.

        :param content: The book of the transaction.
        :type content: BookContent
        :returns: The numbers and the sides.
        :rtype: BookNumbers
        """
        pages = content.pages.all()
        sides = {page.id: PageSide.of_position(position) for position, page in enumerate(pages, 1)}
        return cls(labels=content.pages.printed_labels(), sides=sides)

    def places(self, versions: Iterable[PageVersion]) -> list[dict[str, object]]:
        """Find where the book prints its numbers, from the numbers its pages read that are the numbers they print.

        :param versions: Ready versions of the Layout step, one for each page.
        :type versions: Iterable[PageVersion]
        :returns: The place of every part of a page of one side that enough pages print their number in, as the
                  parameters keep it.
        :rtype: list[dict[str, object]]
        """
        groups: dict[PlaceKey, list[NumberPlace]] = {}
        for version in versions:
            label, side = self.labels.get(version.page_id), self.sides.get(version.page_id)
            if label and side is not None:
                for place in _printed(version, label, side):
                    groups.setdefault(_key(place), []).append(place)

        return [
            NumberPlace(
                side=key[0],
                left=round(median(p.left for p in group), PLACE_DIGITS),
                top=round(median(p.top for p in group), PLACE_DIGITS),
                width=round(median(p.width for p in group), PLACE_DIGITS),
                height=round(median(p.height for p in group), PLACE_DIGITS),
            ).model_dump(mode='json')
            for key, group in sorted(groups.items())
            if len(group) >= MIN_READINGS
        ]


class BookPlaces:
    """The places of the page numbers of one run of the Layout step, read once from the versions of the book.

    It reads through the content of the transaction its caller runs in, so it is made inside the work of
    ``Book.read`` or ``Book.change``.
    """

    def __init__(self, content: BookContent, key: str, stage: Stage, fresh: Mapping[PageId, PageVersion]) -> None:
        """Read the versions of the Layout step through the content of a book.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param key: Key of the processor of the step, which names the versions it made.
        :type key: str
        :param stage: The stage the step belongs to.
        :type stage: Stage
        :param fresh: The versions the run has just made, by page, which stand in for the current ones of their pages.
        :type fresh: Mapping[PageId, PageVersion]
        """
        self._content = content
        self._key = key
        self._stage = stage
        self._fresh = fresh

    @cached_property
    def _current(self) -> list[PageVersion]:
        """Give the ready versions of the step on the pages the run has made none on.

        :returns: The versions.
        :rtype: list[PageVersion]
        """
        versions = self._content.pages.made_by(self._stage, self._key, leaving_out=self._fresh)
        return [v for v in versions if v.state is VersionState.READY]

    def went_over(self) -> set[PageId]:
        """Give the pages the step went over on the way to the current version of the stage.

        :returns: The pages.
        :rtype: set[PageId]
        """
        return {version.page_id for version in self._content.pages.made_by(self._stage, self._key)}

    def kept(self) -> MetadataMap:
        """Give the places the book gave most of the other pages when they ran, as ``retained`` of Text size does.

        A page whose run failed keeps a version of older places, which the other pages outvote.

        :returns: The places, or nothing when the book gave none.
        :rtype: MetadataMap
        """
        given = Counter(
            json.dumps(v.book[PLACES], sort_keys=True) for v in self._current if v.book and v.book.get(PLACES)
        )
        return {PLACES: json.loads(given.most_common(1)[0][0])} if given else {}

    @cached_property
    def found(self) -> MetadataMap:
        """Find the places from the numbers the current and the fresh versions read, once for the run.

        :returns: The places, or nothing when too few pages print a number where they read one.
        :rtype: MetadataMap
        """
        places = BookNumbers.of(self._content).places([*self._current, *self._fresh.values()])
        return {PLACES: places} if places else {}


def _by_the_book(params: MetadataMap) -> bool:
    """Tell whether a step names page numbers by the book.

    :param params: Parameters of the step, as a recipe or a version stores them.
    :type params: MetadataMap
    :returns: Whether it does, the default of the step when the parameters do not say.
    :rtype: bool
    """
    return bool(params.get(LayoutParam.BOOK_PAGE_NUMBERS, DEFAULT_BOOK_PAGE_NUMBERS))


@frozen
class LayoutBook(BookStep):
    """Gives the Layout step the places the book prints its page numbers in.

    :ivar key: Key of the processor of the step, which names the versions it made.
    """

    key: str

    @override
    def leaves_to_book(self, params: MetadataMap) -> bool:
        """Tell whether the step names page numbers by the book and was given no place of them.

        :param params: Parameters of the step, as a recipe stores them or with the defaults filled in.
        :type params: MetadataMap
        :returns: Whether the places are left to the book.
        :rtype: bool
        """
        return _by_the_book(params) and not params.get(PLACES)

    @override
    def from_book(
        self, content: BookContent, stage: Stage, params: MetadataMap, fresh: Mapping[PageId, PageVersion]
    ) -> MetadataMap:
        """Give the places the book gave the other pages, or find them from what the pages read.

        :param content: The book of the transaction.
        :type content: BookContent
        :param stage: The stage the step belongs to.
        :type stage: Stage
        :param params: Parameters of the step.
        :type params: MetadataMap
        :param fresh: The versions this run has just made, by page, which stand in for the current ones of their pages.
        :type fresh: Mapping[PageId, PageVersion]
        :returns: The places, or nothing when the step does not leave them to the book or too few pages print a
                  number where they read one.
        :rtype: MetadataMap
        """
        if not self.leaves_to_book(params):
            return {}

        places = BookPlaces(content, self.key, stage, fresh)
        return places.kept() or places.found

    @override
    def for_run(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        fresh: Mapping[PageId, PageVersion],
        participating: Collection[PageId],
        /,
    ) -> Sequence[MetadataMap]:
        """Find the places again when the run goes over every page the step went over, and keep them otherwise.

        :param content: The book of the transaction.
        :type content: BookContent
        :param stage: The stage the step belongs to.
        :type stage: Stage
        :param steps: Parameters of the step in each recipe of the run that leaves the places to the book.
        :type steps: Sequence[MetadataMap]
        :param fresh: The versions this run has just made, by page.
        :type fresh: Mapping[PageId, PageVersion]
        :param participating: The pages of the recipes of the run that have the step.
        :type participating: Collection[PageId]
        :returns: What the book gives each step, in the order of the steps.
        :rtype: Sequence[MetadataMap]
        """
        places = BookPlaces(content, self.key, stage, fresh)
        keep = not places.went_over() <= set(participating)
        return [((keep and places.kept()) or places.found) if self.leaves_to_book(params) else {} for params in steps]

    @override
    def measured(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        given: Mapping[PageId, MetadataMap],
    ) -> BookMeasures:
        """Write the places the pages read into the steps that name page numbers by the book.

        :param content: The book of the transaction.
        :type content: BookContent
        :param stage: The stage the step belongs to.
        :type stage: Stage
        :param steps: Parameters of the step in each recipe that has it.
        :type steps: Sequence[MetadataMap]
        :param given: What the measures of the steps before it give each page, which the places of the numbers do not
                      depend on.
        :type given: Mapping[PageId, MetadataMap]
        :returns: The places for each step that names page numbers by the book, and nothing for the others, and nothing
                  for the pages, since no later step reads the places.
        :rtype: BookMeasures
        :raises ConflictError: If a step names page numbers by the book and too few pages print a number where they
                               read one.
        """
        if not any(_by_the_book(step) for step in steps):
            return BookMeasures(steps=[{} for _ in steps])

        places = BookPlaces(content, self.key, stage, {}).found
        if not places:
            raise ConflictError(NO_NUMBERS_SEEN)

        return BookMeasures(steps=[places if _by_the_book(step) else {} for step in steps])

    @override
    def page_size(self, params: MetadataMap) -> None:
        """Leave the size of the page as it is.

        :param params: Parameters of the step.
        :type params: MetadataMap
        """
