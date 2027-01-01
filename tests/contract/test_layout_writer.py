"""Contract of the LayoutWriter port, run against the adapter of every format a layout is exported in."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, NamedTuple

import pytest
from defusedxml.ElementTree import fromstring

from bookreviver.adapters.imaging import PageXmlWriter
from bookreviver.adapters.imaging.page_xml import PAGE_NAMESPACE
from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.page_layout import LayoutFormat, PageLayout

if TYPE_CHECKING:
    from collections.abc import Callable

    from bookreviver.ports.imaging import LayoutWriter

pytestmark = pytest.mark.anyio

# A page of a heading, two paragraphs and a footnote, read in that order
LAYOUT = PageLayout(
    image_name='page-0003.png',
    width=1000,
    height=1500,
    blocks=tuple(
        LayoutRegion(kind=kind, rect=Rect(left=50, top=50 + index * 300, width=900, height=200))
        for index, kind in enumerate((BlockKind.SECTION_HEADER, BlockKind.TEXT, BlockKind.TEXT, BlockKind.FOOTNOTE))
    ),
    created=datetime(2026, 12, 24, 12, tzinfo=UTC),
)


def _page_xml_order(document: bytes) -> list[str]:
    """Read the types of the regions of a PAGE XML document in its reading order.

    :param document: The document.
    :type document: bytes
    :returns: The type of every region the reading order names, in that order.
    :rtype: list[str]
    """
    root = fromstring(document)
    types = {region.get('id'): region.get('type', '') for region in root.iter() if region.get('id')}
    return [types[ref.get('regionRef')] for ref in root.iter(f'{{{PAGE_NAMESPACE}}}RegionRefIndexed')]


class FormatAdapter(NamedTuple):
    """An adapter of the port and the means to read its documents back.

    :ivar make: Builds the adapter.
    :ivar order: Reads the kinds of the regions of a document in reading order, as the format names them.
    :ivar kinds: The names the format gives the blocks of the page of the contract, in their order.
    """

    make: Callable[[], LayoutWriter]
    order: Callable[[bytes], list[str]]
    kinds: list[str]


# The adapter of each format a layout is exported in
FORMAT_ADAPTERS: dict[LayoutFormat, FormatAdapter] = {
    LayoutFormat.PAGE_XML: FormatAdapter(
        PageXmlWriter, _page_xml_order, ['heading', 'paragraph', 'paragraph', 'footnote']
    )
}


@pytest.fixture(params=list(FORMAT_ADAPTERS), ids=str)
def fx_format(request: pytest.FixtureRequest) -> FormatAdapter:
    """Return the adapter of each format a layout is exported in, in turn.

    :param request: Request of the parametrized fixture, whose ``param`` is the format.
    :type request: pytest.FixtureRequest
    :returns: The adapter under test, with the means to read it.
    :rtype: FormatAdapter
    """
    return FORMAT_ADAPTERS[request.param]


def test_every_format_has_an_adapter() -> None:
    """Run the contract on every format a layout is exported in."""
    assert set(FORMAT_ADAPTERS) == set(LayoutFormat)


class TestWrite:
    """Contract of LayoutWriter.write()."""

    async def test_every_block_is_written_once_in_reading_order(self, fx_format: FormatAdapter) -> None:
        """Write one region for every block, read in the order of the blocks.

        :param fx_format: The adapter under test.
        :type fx_format: FormatAdapter
        """
        order = fx_format.order(await fx_format.make().write(LAYOUT))

        assert order == fx_format.kinds

    async def test_the_same_layout_gives_the_same_document(self, fx_format: FormatAdapter) -> None:
        """Write the same bytes for the same layout, so an export changes only when the layout does.

        :param fx_format: The adapter under test.
        :type fx_format: FormatAdapter
        """
        writer = fx_format.make()

        assert await writer.write(LAYOUT) == await writer.write(LAYOUT)
