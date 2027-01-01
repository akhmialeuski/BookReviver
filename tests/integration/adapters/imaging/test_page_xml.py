"""Tests for PageXmlWriter, whose documents are checked against the PAGE XML schema of 2019-07-15.

The schema is ``pagecontent.xsd`` of the PRImA Research Lab, under the Apache License 2.0 whose text lies beside it, as
the package ``ocrd_validators`` 2.67.1 ships it as ``page.xsd``. It is read from the repository, so the test needs no
network.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
import xmlschema
from defusedxml.ElementTree import fromstring

from bookreviver.adapters.imaging.page_xml import PAGE_NAMESPACE, SCHEMA_LOCATION, XSI_NAMESPACE, PageXmlWriter
from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.page_layout import PageLayout

pytestmark = pytest.mark.anyio

SCHEMA_FILE: Path = Path(__file__).parents[3] / 'harness' / 'data' / 'page' / '2019-07-15' / 'pagecontent.xsd'
IMAGE_NAME: str = 'page-0002.jpg'
WIDTH, HEIGHT = 1200, 1800
CREATED: datetime = datetime(2026, 12, 24, 22, 30, tzinfo=UTC)
NAMESPACES: dict[str, str] = {'pc': PAGE_NAMESPACE}
# A block of every kind, one under another, all inside the image
BLOCK_HEIGHT: int = 60
EVERY_KIND: tuple[LayoutRegion, ...] = tuple(
    LayoutRegion(kind=kind, rect=Rect(left=40.5, top=40 + index * 80, width=600.25, height=BLOCK_HEIGHT))
    for index, kind in enumerate(BlockKind)
)
OVERHANG: LayoutRegion = LayoutRegion(kind=BlockKind.PICTURE, rect=Rect(left=1000, top=1700, width=400, height=300))
OUTSIDE: LayoutRegion = LayoutRegion(kind=BlockKind.RULE, rect=Rect(left=1300, top=100, width=50, height=2))
# Rules one pixel thin, one inside the image and one on its last row
THIN_RULE: LayoutRegion = LayoutRegion(kind=BlockKind.RULE, rect=Rect(left=100, top=500, width=300, height=1))
BOTTOM_RULE: LayoutRegion = LayoutRegion(kind=BlockKind.RULE, rect=Rect(left=100, top=HEIGHT - 1, width=300, height=1))


@pytest.fixture(scope='module')
def fx_schema() -> xmlschema.XMLSchema:
    """Read the PAGE XML schema of 2019-07-15 from the repository.

    :returns: The schema.
    :rtype: xmlschema.XMLSchema
    """
    return xmlschema.XMLSchema(SCHEMA_FILE)


async def written(*blocks: LayoutRegion) -> bytes:
    """Write a page of the image of the tests with the blocks given.

    :param blocks: The blocks in reading order.
    :type blocks: LayoutRegion
    :returns: The document.
    :rtype: bytes
    """
    layout = PageLayout(image_name=IMAGE_NAME, width=WIDTH, height=HEIGHT, blocks=blocks, created=CREATED)
    return await PageXmlWriter().write(layout)


class TestPageXmlWriter:
    """Tests for PageXmlWriter.write."""

    async def test_a_block_of_every_kind_is_valid_page_xml(self, fx_schema: xmlschema.XMLSchema) -> None:
        """Validate a page with a block of every kind against the schema, with one region and reference for each.

        :param fx_schema: The PAGE XML schema of 2019-07-15.
        :type fx_schema: xmlschema.XMLSchema
        """
        document = await written(*EVERY_KIND)

        fx_schema.validate(document.decode())

        root = fromstring(document)
        assert root.get(f'{{{XSI_NAMESPACE}}}schemaLocation') == SCHEMA_LOCATION

        page = root.find('pc:Page', NAMESPACES)
        assert page is not None
        assert (page.get('imageFilename'), page.get('imageWidth')) == (IMAGE_NAME, str(WIDTH))

        references = [ref.get('regionRef') for ref in page.iterfind('.//pc:RegionRefIndexed', NAMESPACES)]
        regions = [region.get('id') for region in page if region.find('pc:Coords', NAMESPACES) is not None]
        assert references == regions
        assert len(regions) == len(BlockKind)

    async def test_a_page_without_blocks_is_valid_and_has_no_reading_order(
        self, fx_schema: xmlschema.XMLSchema
    ) -> None:
        """Validate a page with no block, which leaves out the reading order the schema cannot hold empty.

        :param fx_schema: The PAGE XML schema of 2019-07-15.
        :type fx_schema: xmlschema.XMLSchema
        """
        document = await written()

        fx_schema.validate(document.decode())

        assert fromstring(document).find('.//pc:ReadingOrder', NAMESPACES) is None

    async def test_blocks_are_clipped_to_the_image(self, fx_schema: xmlschema.XMLSchema) -> None:
        """Clip a block that runs past the image to its last pixel, and leave out one that misses the image.

        :param fx_schema: The PAGE XML schema of 2019-07-15.
        :type fx_schema: xmlschema.XMLSchema
        """
        document = await written(OVERHANG, OUTSIDE)

        fx_schema.validate(document.decode())

        coords = [item.get('points') for item in fromstring(document).iterfind('.//pc:Coords', NAMESPACES)]
        last_x, last_y = WIDTH - 1, HEIGHT - 1
        assert coords == [f'1000,1700 {last_x},1700 {last_x},{last_y} 1000,{last_y}']

    async def test_a_thin_rule_keeps_an_area(self, fx_schema: xmlschema.XMLSchema) -> None:
        """Give a rule one pixel thin a polygon two pixels high, below it or above it at the edge of the image.

        :param fx_schema: The PAGE XML schema of 2019-07-15.
        :type fx_schema: xmlschema.XMLSchema
        """
        document = await written(THIN_RULE, BOTTOM_RULE)

        fx_schema.validate(document.decode())

        coords = [item.get('points') for item in fromstring(document).iterfind('.//pc:Coords', NAMESPACES)]
        last_y = HEIGHT - 1
        assert coords == [
            '100,500 399,500 399,501 100,501',
            f'100,{last_y - 1} 399,{last_y - 1} 399,{last_y} 100,{last_y}',
        ]

    async def test_every_region_names_the_kind_of_its_block(self) -> None:
        """Name the kind of every block in the custom attribute of its region, as Kraken reads it."""
        document = await written(*EVERY_KIND)

        page = fromstring(document).find('pc:Page', NAMESPACES)
        assert page is not None
        customs = [region.get('custom') for region in page if region.find('pc:Coords', NAMESPACES) is not None]
        assert customs == [f'structure {{type:{kind.value};}}' for kind in BlockKind]

    async def test_the_document_changes_only_with_the_layout(self) -> None:
        """Write the same document twice for one layout, dated by when the layout was made."""
        first, second = await written(*EVERY_KIND), await written(*EVERY_KIND)

        assert first == second
        assert CREATED.isoformat().encode() in first
