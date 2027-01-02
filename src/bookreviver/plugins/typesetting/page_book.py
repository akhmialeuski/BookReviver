"""The half of the step that sets a page which reads the book: the one body type the pages of the book are set in.

``typesetting.page`` records on every page the size its lines fit. ``TypesetBook`` takes the median of what the pages
recorded as the body type of the book, which a run lays over a ``type_size`` of 0 and the ``measure-book`` job writes
into the step of every recipe, where the user sees it in the form.
"""

from statistics import median
from typing import TYPE_CHECKING, override

from attrs import frozen

from bookreviver.core.plugins import BookStep
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.processors import BookMeasures
from bookreviver.domain.versions import VersionData, VersionState

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from bookreviver.core.content import BookContent
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.stages import Stage
    from bookreviver.domain.versions import PageVersion

# The parameter of the body type, which the book fills in while it is 0
TYPE_SIZE: str = 'type_size'
# The body type of the book is kept to a hundredth of a point, which the form shows as it is
SIZE_DIGITS: int = 2
# The largest size of the body type a step may be given, which also bounds what the book gives it
MAX_TYPE_SIZE: float = 72.0
NOTHING_TO_MEASURE: str = (
    'Typesetting has not measured the type of any page of the book yet. Run the Typesetting stage first.'
)


def measured_size(version: PageVersion) -> float | None:
    """Read the size of the body type a version of the step measured on its page.

    :param version: A version the step made.
    :type version: PageVersion
    :returns: The size in points, or None for a page without a line of a few words.
    :rtype: float | None
    """
    size = version.data.get(VersionData.MEASURED_BODY_SIZE)
    return float(size) if isinstance(size, int | float) and size > 0 else None


@frozen
class TypesetBook(BookStep):
    """The half of the step that sets a page which reads the book: the body type of the book.

    :ivar key: Key of the processor of the step, which names the versions it made.
    """

    key: str

    @override
    def leaves_to_book(self, params: MetadataMap) -> bool:
        """Tell whether the body type is 0, which the book fills in when the step runs.

        :param params: Parameters of the step, as a recipe stores them or with the defaults filled in.
        :type params: MetadataMap
        :returns: Whether the body type is left to the book.
        :rtype: bool
        """
        return not params.get(TYPE_SIZE)

    @override
    def from_book(
        self, content: BookContent, stage: Stage, params: MetadataMap, fresh: Mapping[PageId, PageVersion]
    ) -> MetadataMap:
        """Work out the body type of the book from the pages a run has just set and the other pages of the book.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the step.
        :type stage: Stage
        :param params: Parameters of the step with the defaults filled in.
        :type params: MetadataMap
        :param fresh: The versions of the step a run has just made, by page.
        :type fresh: Mapping[PageId, PageVersion]
        :returns: The body type, none when it is not 0 or no page has measured one.
        :rtype: MetadataMap
        """
        return self.for_run(content, stage, [params], fresh, fresh.keys())[0]

    @override
    def for_run(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        fresh: Mapping[PageId, PageVersion],
        participating: Collection[PageId],
    ) -> Sequence[MetadataMap]:
        """Work the body type of the book out once for every page kind, from the pages of the run and the others.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the step.
        :type stage: Stage
        :param steps: The parameters of the step in each recipe that leaves the body type to the book.
        :type steps: Sequence[MetadataMap]
        :param fresh: The versions of the step a run has just made, by page.
        :type fresh: Mapping[PageId, PageVersion]
        :param participating: The pages of the run, whose versions in the book the fresh ones stand in for.
        :type participating: Collection[PageId]
        :returns: The body type for each of the steps, in their order.
        :rtype: Sequence[MetadataMap]
        """
        size = self._median([*self._versions(content, stage, participating), *fresh.values()])
        return [{TYPE_SIZE: size} if size is not None and self.leaves_to_book(params) else {} for params in steps]

    @override
    def measured(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        given: Mapping[PageId, MetadataMap],
    ) -> BookMeasures:
        """Measure the body type of the book for the step of each recipe of the stage.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the steps.
        :type stage: Stage
        :param steps: Parameters of the step in each recipe of the stage that has one.
        :type steps: Sequence[MetadataMap]
        :param given: What the measures of the steps before it give each page, which the type the pages were set in
                      does not depend on.
        :type given: Mapping[PageId, MetadataMap]
        :returns: The body type for each of the steps, and nothing for the pages, since no later step reads it.
        :rtype: BookMeasures
        :raises ConflictError: If no page of the book has measured its type yet.
        """
        size = self._median(self._versions(content, stage, ()))
        if size is None:
            raise ConflictError(NOTHING_TO_MEASURE)
        return BookMeasures(steps=[{TYPE_SIZE: size} for _ in steps])

    @override
    def page_size(self, params: MetadataMap) -> tuple[int, int] | None:
        """Tell that the step brings no page to a size, since a page keeps the size of its paper.

        :param params: Parameters of the step as a recipe stores them.
        :type params: MetadataMap
        :returns: None, always.
        :rtype: tuple[int, int] | None
        """
        return None

    @staticmethod
    def _median(versions: Sequence[PageVersion]) -> float | None:
        """Take the median of the body types the versions measured.

        :param versions: Versions of the step.
        :type versions: Sequence[PageVersion]
        :returns: The median in points rounded to ``SIZE_DIGITS`` and at most ``MAX_TYPE_SIZE``, which a scan that
                  states a resolution far below the one it was made at exceeds, or None when none of them measured one.
        :rtype: float | None
        """
        sizes = [size for version in versions if (size := measured_size(version)) is not None]
        return min(round(median(sizes), SIZE_DIGITS), MAX_TYPE_SIZE) if sizes else None

    def _versions(self, content: BookContent, stage: Stage, leaving_out: Collection[PageId]) -> list[PageVersion]:
        """Find the ready version the step made on the way to the current version of every page but some.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: The stage of the step.
        :type stage: Stage
        :param leaving_out: Pages that are not read.
        :type leaving_out: Collection[PageId]
        :returns: The ready versions, one for each page that has one.
        :rtype: list[PageVersion]
        """
        made = content.pages.made_by(stage, self.key, leaving_out=leaving_out)
        return [version for version in made if version.state is VersionState.READY]
