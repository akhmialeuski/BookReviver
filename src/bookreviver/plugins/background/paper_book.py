"""One paper colour across page kinds, retaining the reference on partial runs."""

from statistics import median
from typing import TYPE_CHECKING, Final, override

from attrs import frozen

from bookreviver.core.plugins import BookStep
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.processors import BookMeasures
from bookreviver.domain.step_settings import PaperParam, PaperSurface
from bookreviver.domain.versions import VersionData, VersionState

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.core.content import BookContent
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.stages import Stage
    from bookreviver.domain.versions import PageVersion

# The surface a step has when its parameters name none, which is the default of the step
DEFAULT_SURFACE: Final[PaperSurface] = PaperSurface.BOOK
NO_PAPER_SEEN: Final[str] = 'Run Background on at least one page with visible paper before measuring.'


def book_colour(samples: list[str]) -> str:
    """Give each sampled page one vote regardless of resolution or ink area.

    :param samples: RGB values in HTML notation.
    :type samples: list[str]
    :returns: Channel-wise median in RGB.
    :rtype: str
    """
    channels = zip(*(bytes.fromhex(value[1:]) for value in samples), strict=True)
    return '#' + bytes(round(median(channel)) for channel in channels).hex()


def _surface(params: MetadataMap) -> PaperSurface:
    """Read the surface the parameters of a step name.

    :param params: Parameters of the step, as a recipe or a version stores them.
    :type params: MetadataMap
    :returns: The surface, or the default of the step when they name none.
    :rtype: PaperSurface
    """
    return PaperSurface(params.get(PaperParam.SURFACE, DEFAULT_SURFACE))


@frozen
class PaperBook(BookStep):
    """Combine per-page illumination estimates into a common paper reference.

    :ivar key: Key of the processor of the step, which names the versions it made.
    """

    key: str

    @override
    def leaves_to_book(self, params: MetadataMap) -> bool:
        """Check whether this page uses automatic book paper.

        :param params: Parameters of the step, as a recipe stores them or with the defaults filled in.
        :type params: MetadataMap
        :returns: Whether the step takes one paper for the book and no colour of it was given.
        :rtype: bool
        """
        return _surface(params) is PaperSurface.BOOK and not params.get(PaperParam.BOOK_COLOUR)

    @override
    def from_book(
        self, content: BookContent, stage: Stage, params: MetadataMap, fresh: Mapping[PageId, PageVersion]
    ) -> MetadataMap:
        """Preserve the palette of untouched pages when updating a selection.

        :param content: The book of the transaction.
        :type content: BookContent
        :param stage: The stage the step belongs to.
        :type stage: Stage
        :param params: Parameters of the step.
        :type params: MetadataMap
        :param fresh: The versions this run has just made, by page, which stand in for the current ones of their pages.
        :type fresh: Mapping[PageId, PageVersion]
        :returns: The colour of the paper of the book, or nothing when the step does not leave it to the book or no
                  page has a sample of its paper.
        :rtype: MetadataMap
        """
        if not self.leaves_to_book(params):
            return {}

        versions = content.pages.made_by(stage, self.key, leaving_out=fresh)
        current = [v for v in versions if v.state is VersionState.READY]

        fixed = [
            v.params[PaperParam.BOOK_COLOUR]
            for v in current
            if _surface(v.params) is PaperSurface.BOOK and v.params.get(PaperParam.BOOK_COLOUR)
        ]
        samples = [
            v.data[VersionData.PAPER_SAMPLE]
            for v in (*current, *fresh.values())
            if v.data.get(VersionData.PAPER_SAMPLE)
        ]

        return {PaperParam.BOOK_COLOUR: book_colour(fixed or samples)} if fixed or samples else {}

    @override
    def measured(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        given: Mapping[PageId, MetadataMap],
    ) -> BookMeasures:
        """Freeze the measured tone only in recipes that request common paper.

        :param content: The book of the transaction.
        :type content: BookContent
        :param stage: The stage the step belongs to.
        :type stage: Stage
        :param steps: Parameters of the step in each recipe that has it.
        :type steps: Sequence[MetadataMap]
        :param given: What the measures of the steps before it give each page, which the sample of the paper does not
                      depend on.
        :type given: Mapping[PageId, MetadataMap]
        :returns: The colour of the paper of the book for each recipe whose step takes one paper for the book, and
                  nothing for the others, and nothing for the pages, since no later step reads the paper.
        :rtype: BookMeasures
        :raises ConflictError: If no page of the step has a sample of its paper.
        """
        versions = content.pages.made_by(stage, self.key, leaving_out=())
        samples = [
            v.data[VersionData.PAPER_SAMPLE]
            for v in versions
            if v.state is VersionState.READY and v.data.get(VersionData.PAPER_SAMPLE)
        ]
        if not samples:
            raise ConflictError(NO_PAPER_SEEN)

        value = book_colour(samples)
        return BookMeasures(
            steps=[{PaperParam.BOOK_COLOUR: value} if _surface(step) is PaperSurface.BOOK else {} for step in steps]
        )

    @override
    def page_size(self, params: MetadataMap) -> None:
        """Leave the sheet size unchanged.

        :param params: Parameters of the step.
        :type params: MetadataMap
        """
