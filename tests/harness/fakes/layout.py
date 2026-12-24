"""A fake of the LayoutWriter port, which writes the kinds of the blocks of a page in reading order as JSON."""

import json
from typing import TYPE_CHECKING, override

from bookreviver.ports.imaging import LayoutWriter

if TYPE_CHECKING:
    from bookreviver.domain.page_layout import PageLayout

IMAGE_KEY: str = 'image'
KINDS_KEY: str = 'kinds'


class FakeLayoutWriter(LayoutWriter):
    """Writes the name of the image of a page and the kinds of its blocks, which a test reads back with ``json``."""

    @override
    async def write(self, layout: PageLayout) -> bytes:
        """Write the name of the image and the kind of every block, in reading order.

        :param layout: The blocks of the page on the image they were found on.
        :type layout: PageLayout
        :returns: The document as JSON.
        :rtype: bytes
        """
        document = {IMAGE_KEY: layout.image_name, KINDS_KEY: [block.kind.value for block in layout.blocks]}
        return json.dumps(document).encode()
