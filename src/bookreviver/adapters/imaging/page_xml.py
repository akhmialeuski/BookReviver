"""The layout of a page as a PAGE XML document of the 2019-07-15 schema, which eScriptorium, Kraken and libraries read.

A region of the document is a rectangle on the image of the page, named by its kind, and the reading order lists the
regions in the order of the blocks. Text regions carry the type PAGE gives running text, headings, captions, footnotes,
running heads and page numbers. Pictures, ornaments, rules, tables and formulas each have a region element of their own.
Every region also names the kind of its block in its custom attribute. A kind that PAGE has no type of its own for is
written without one, since Kraken and eScriptorium read the custom attribute only of a region without a type, so Kraken
loses no kind. eScriptorium imports text regions alone, so pictures, ornaments, rules, tables and formulas do not reach
it. The root names where the schema lies, by which eScriptorium checks a document it imports.
"""

from io import BytesIO
from typing import TYPE_CHECKING, override
from xml.etree import ElementTree as ET

from attrs import frozen

from bookreviver.domain.layout import BlockKind
from bookreviver.ports.imaging import LayoutWriter

if TYPE_CHECKING:
    from datetime import datetime

    from bookreviver.domain.geometry import LayoutRegion
    from bookreviver.domain.page_layout import PageLayout

PAGE_NAMESPACE: str = 'http://schema.primaresearch.org/PAGE/gts/pagecontent/2019-07-15'
XSI_NAMESPACE: str = 'http://www.w3.org/2001/XMLSchema-instance'
# Where a reader finds the schema of the document, by which eScriptorium checks an import
SCHEMA_LOCATION: str = f'{PAGE_NAMESPACE} {PAGE_NAMESPACE}/pagecontent.xsd'
CREATOR: str = 'BookReviver'
# A region is named by an XML identifier, which cannot begin with a digit
REGION_ID: str = 'r{number}'
ENCODING: str = 'utf-8'
# The kind of a block as Kraken and eScriptorium read a region, since PAGE gives several kinds one type
STRUCTURE: str = 'structure {{type:{kind};}}'


@frozen
class RegionKind:
    """The element a block is written as, and the type PAGE gives it.

    :ivar element: The local name of the region element.
    :ivar type: The value of its type attribute, or None for an element that has none here.
    """

    element: str
    type: str | None = None


TEXT_REGION: str = 'TextRegion'

# The region each kind of block is written as. A kind PAGE has no type of its own for has none here, since Kraken and
# eScriptorium read the kind in the custom attribute only of a region without a type
REGIONS: dict[BlockKind, RegionKind] = {
    BlockKind.CAPTION: RegionKind(TEXT_REGION, 'caption'),
    BlockKind.FOOTNOTE: RegionKind(TEXT_REGION, 'footnote'),
    BlockKind.FORMULA: RegionKind('MathsRegion'),
    BlockKind.LIST_ITEM: RegionKind(TEXT_REGION),
    BlockKind.PAGE_FOOTER: RegionKind(TEXT_REGION, 'footer'),
    BlockKind.PAGE_HEADER: RegionKind(TEXT_REGION, 'header'),
    BlockKind.PICTURE: RegionKind('ImageRegion'),
    BlockKind.SECTION_HEADER: RegionKind(TEXT_REGION, 'heading'),
    BlockKind.TABLE: RegionKind('TableRegion'),
    BlockKind.TEXT: RegionKind(TEXT_REGION, 'paragraph'),
    BlockKind.TITLE: RegionKind(TEXT_REGION),
    BlockKind.DOCUMENT_INDEX: RegionKind(TEXT_REGION, 'TOC-entry'),
    BlockKind.CODE: RegionKind(TEXT_REGION),
    BlockKind.CHECKBOX_SELECTED: RegionKind(TEXT_REGION),
    BlockKind.CHECKBOX_UNSELECTED: RegionKind(TEXT_REGION),
    BlockKind.FORM: RegionKind(TEXT_REGION),
    BlockKind.KEY_VALUE_REGION: RegionKind(TEXT_REGION),
    BlockKind.PAGE_NUMBER: RegionKind(TEXT_REGION, 'page-number'),
    BlockKind.RULE: RegionKind('SeparatorRegion'),
    BlockKind.ORNAMENT: RegionKind('GraphicRegion', 'decoration'),
}


class PageXmlWriter(LayoutWriter):
    """Writes the layout of a page as a PAGE XML document."""

    @override
    async def write(self, layout: PageLayout) -> bytes:
        """Write the regions of the page and their reading order.

        A block is clipped to the image, and one that keeps no pixel of it is left out, since PAGE allows no point
        outside the image. A page without a block has no reading order, which PAGE cannot hold empty.

        :param layout: The blocks of the page on the image they were found on.
        :type layout: PageLayout
        :returns: The document, encoded in UTF-8 with its declaration.
        :rtype: bytes
        """
        root = ET.Element(
            'PcGts',
            {'xmlns': PAGE_NAMESPACE, 'xmlns:xsi': XSI_NAMESPACE, 'xsi:schemaLocation': SCHEMA_LOCATION},
        )
        self._metadata(root, layout.created)
        page = ET.SubElement(
            root,
            'Page',
            imageFilename=layout.image_name,
            imageWidth=str(layout.width),
            imageHeight=str(layout.height),
        )

        kept = [(block, corners) for block in layout.blocks if (corners := _points(block, layout.width, layout.height))]
        regions = [(REGION_ID.format(number=number), block, corners) for number, (block, corners) in enumerate(kept, 1)]

        if regions:
            group = ET.SubElement(ET.SubElement(page, 'ReadingOrder'), 'OrderedGroup', id='order')
            for index, (region_id, _block, _corners) in enumerate(regions):
                ET.SubElement(group, 'RegionRefIndexed', index=str(index), regionRef=region_id)

        for region_id, block, corners in regions:
            kind = REGIONS[block.kind]
            attributes = {'id': region_id, 'custom': STRUCTURE.format(kind=block.kind.value)}
            if kind.type is not None:
                attributes['type'] = kind.type
            region = ET.SubElement(page, kind.element, attributes)
            ET.SubElement(region, 'Coords', points=corners)

        document = BytesIO()
        ET.ElementTree(root).write(document, encoding=ENCODING, xml_declaration=True)
        return document.getvalue()

    @staticmethod
    def _metadata(root: ET.Element, created: datetime) -> None:
        """Write who made the document and when the layout was made.

        :param root: The root of the document.
        :type root: ET.Element
        :param created: When the layout was made, which is also when it last changed.
        :type created: datetime
        """
        metadata = ET.SubElement(root, 'Metadata')
        ET.SubElement(metadata, 'Creator').text = CREATOR
        stamp = created.isoformat()
        ET.SubElement(metadata, 'Created').text = stamp
        ET.SubElement(metadata, 'LastChange').text = stamp


def _points(block: LayoutRegion, width: int, height: int) -> str:
    """Write the corners of a block clipped to the image, in whole pixels, as PAGE lists them.

    :param block: The block.
    :type block: LayoutRegion
    :param width: The width of the image.
    :type width: int
    :param height: The height of the image.
    :type height: int
    :returns: The four corners clockwise from the top left, or an empty string when nothing of the block is left.
    :rtype: str
    """
    left, top, right, bottom = block.rect.pixel_bounds(width, height)

    if left >= right or top >= bottom:
        return ''

    left, last_x = _span(left, right, width)
    top, last_y = _span(top, bottom, height)
    return ' '.join(f'{x},{y}' for x, y in ((left, top), (last_x, top), (last_x, last_y), (left, last_y)))


def _span(start: int, end: int, size: int) -> tuple[int, int]:
    """Give the first and the last pixel of a side of a block, two pixels across at least so its polygon has an area.

    A block one pixel thin, such as a rule, would give a polygon of no area, which readers of PAGE refuse, so it
    takes the next pixel of the image, or the one before it at the edge of the image.

    :param start: The first pixel of the side.
    :type start: int
    :param end: The pixel after the last one, after ``start``.
    :type end: int
    :param size: The length of the image along the side.
    :type size: int
    :returns: The first and the last pixel.
    :rtype: tuple[int, int]
    """
    if end - start > 1:
        return start, end - 1

    if end < size:
        return start, end

    return max(start - 1, 0), start
