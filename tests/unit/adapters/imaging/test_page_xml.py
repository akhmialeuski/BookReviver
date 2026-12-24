"""Tests for the table of the regions PageXmlWriter writes the kinds of blocks as."""

from bookreviver.adapters.imaging.page_xml import REGIONS
from bookreviver.domain.layout import BlockKind


def test_every_kind_has_a_region() -> None:
    """Give every kind of block a region element of PAGE, so no block of a page is left out of its export."""
    assert set(REGIONS) == set(BlockKind)
