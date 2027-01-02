"""Tests for the rules of the pages of a book that need no transaction."""

from attrs import evolve

from bookreviver.core.pages import BookPages
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.versions import VersionData, VersionState
from bookreviver.plugins.geometry.normalize_book import sheet_of
from tests.harness.builders.domain import make_page, make_page_version

BODY_SHEET_PX: tuple[int, int] = (300, 420)
OTHER_SHEET_PX: tuple[int, int] = (280, 400)
# The resolutions a book scanned in two sessions has, which the sheet it is placed on does not depend on
RESOLUTIONS: tuple[float, ...] = (300.0, 254.0)


class TestBookPagesCommonSheet:
    """Tests for BookPages.common_sheet."""

    def test_the_sheet_most_pages_were_placed_on_is_chosen_whatever_their_resolution(self) -> None:
        """Verify four pages on one sheet at two resolutions outweigh three on another, and a book on none has none."""
        version = evolve(make_page_version(page_id=make_page().id), state=VersionState.READY)

        placed = [
            evolve(
                version,
                params={NormalizeParam.PAGE_WIDTH: width, NormalizeParam.PAGE_HEIGHT: height},
                data={VersionData.DPI: dpi},
            )
            for (width, height), dpi in (
                *((BODY_SHEET_PX, RESOLUTIONS[index % 2]) for index in range(4)),
                *((OTHER_SHEET_PX, RESOLUTIONS[0]) for _ in range(3)),
            )
        ]

        assert BookPages.common_sheet([version, *placed], sheet_of) == BODY_SHEET_PX
        assert BookPages.common_sheet([version], sheet_of) is None

    def test_a_version_that_is_not_ready_is_not_counted(self) -> None:
        """Verify a page still waiting for its version does not choose the sheet."""
        version = evolve(make_page_version(page_id=make_page().id), state=VersionState.READY)
        params: dict[str, object] = {
            NormalizeParam.PAGE_WIDTH: BODY_SHEET_PX[0],
            NormalizeParam.PAGE_HEIGHT: BODY_SHEET_PX[1],
        }

        assert BookPages.common_sheet([evolve(version, params=params, state=VersionState.PENDING)], sheet_of) is None
