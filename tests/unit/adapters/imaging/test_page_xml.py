"""Tests for the table of the regions PageXmlWriter writes the kinds of blocks as."""

from bookreviver.adapters.imaging.page_xml import REGIONS
from bookreviver.domain.layout import BlockKind


def test_every_kind_has_a_region() -> None:
    """Give every kind of block a region element of PAGE, so no block of a page is left out of its export."""
    assert set(REGIONS) == set(BlockKind)


def test_no_two_kinds_share_a_type() -> None:
    """Give a type to one kind alone, since a reader that finds a type does not look at the custom attribute."""
    types = [region.type for region in REGIONS.values() if region.type is not None]

    assert len(types) == len(set(types))
