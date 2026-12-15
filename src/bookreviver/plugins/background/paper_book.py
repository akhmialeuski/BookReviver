"""One paper colour across page kinds, retaining the reference on partial runs."""

from statistics import median
from typing import TYPE_CHECKING, ClassVar, override

from bookreviver.core.plugins import BookStep
from bookreviver.domain.versions import VersionData, VersionState

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.core.content import BookContent
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.stages import Stage
    from bookreviver.domain.versions import PageVersion


def book_colour(samples: list[str]) -> str:
    """Give each sampled page one vote regardless of resolution or ink area.

    :param samples: RGB values in HTML notation.
    :type samples: list[str]
    :returns: Channel-wise median in RGB.
    :rtype: str
    """
    channels = zip(*(bytes.fromhex(value[1:]) for value in samples), strict=True)
    return '#' + bytes(round(median(channel)) for channel in channels).hex()


class PaperBook(BookStep):
    """Combine per-page illumination estimates into a common paper reference."""

    optional_measurement: ClassVar[bool] = True

    @override
    def leaves_to_book(self, params: MetadataMap) -> bool:
        """Check whether this page uses automatic book paper."""
        return bool(params.get('surface', 'book') == 'book' and not params.get('book_colour'))

    @override
    def from_book(
        self, content: BookContent, stage: Stage, params: MetadataMap, fresh: Mapping[PageId, PageVersion]
    ) -> MetadataMap:
        """Preserve the palette of untouched pages when updating a selection."""
        if not self.leaves_to_book(params):
            return {}
        versions = content.pages.made_by(stage, 'background.paper', leaving_out=fresh)
        current = [v for v in versions if v.state is VersionState.READY]
        fixed = [
            v.params['book_colour']
            for v in current
            if v.params.get('surface', 'book') == 'book' and v.params.get('book_colour')
        ]
        samples = [
            v.data[VersionData.PAPER_SAMPLE]
            for v in (*current, *fresh.values())
            if v.data.get(VersionData.PAPER_SAMPLE)
        ]
        return {'book_colour': book_colour(fixed or samples)} if fixed or samples else {}

    @override
    def measured(self, content: BookContent, stage: Stage, steps: Sequence[MetadataMap]) -> Sequence[MetadataMap]:
        """Freeze the measured tone only in recipes that request common paper."""
        versions = content.pages.made_by(stage, 'background.paper', leaving_out=())
        samples = [
            v.data[VersionData.PAPER_SAMPLE]
            for v in versions
            if v.state is VersionState.READY and v.data.get(VersionData.PAPER_SAMPLE)
        ]
        if not samples:
            # Book measurement also runs before Cleanup. An unprocessed optional colour
            # layer has no observation and must leave the existing palette unchanged.
            return [{} for _ in steps]
        value = book_colour(samples)
        return [{'book_colour': value} if step.get('surface') == 'book' else {} for step in steps]

    @override
    def page_size(self, params: MetadataMap) -> None:
        """Leave the sheet size unchanged."""
