"""One format for mixed recipes with a partially specified sheet."""

from typing import TYPE_CHECKING

import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.domain.jobs import StageRun
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.pages import PageKind, RecipeKind
from bookreviver.domain.recipes import RecipeDraft, Step
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from tests.harness.builders.geometry_books import NORMALIZE, SPLIT_NONE, sheet
from tests.harness.builders.spreads import book_of, head_of, run_stage
from tests.harness.images.samples import png_bytes

if TYPE_CHECKING:
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

# Both axes are smaller than the selected paragraph and still leave printable space.
NARROW_WIDTH = 360
SHORT_HEIGHT = 480
FIRST = 0
LAST = 1
PRINT_DPI = 254
MARGIN_MM = 5
TOLERANCE_PX = 1


@pytest.mark.parametrize('fixed', [NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT])
@pytest.mark.parametrize('owner', [RecipeKind.TEXT, RecipeKind.COLOR_PICTURE])
@pytest.mark.parametrize('dpi', [0, PRINT_DPI])
async def test_one_fixed_axis_controls_the_other_for_every_recipe(
    fx_cv_kit: ProcessingKit, fixed: NormalizeParam, owner: RecipeKind, dpi: int
) -> None:
    """Verify the actual painted sheet on the first run, a repeated run and one page alone.

    :param fx_cv_kit: Real processing services with isolated files.
    :type fx_cv_kit: ProcessingKit
    :param fixed: Sheet axis specified on one recipe only.
    :type fixed: NormalizeParam
    :param owner: Recipe supplying the fixed dimension.
    :type owner: RecipeKind
    :param dpi: Physical scale or zero for a book without metadata.
    :type dpi: int
    """
    kit = fx_cv_kit
    actor, book_id = await kit.seed_book()
    requested = NARROW_WIDTH if fixed is NormalizeParam.PAGE_WIDTH else SHORT_HEIGHT
    for index, page_kind in enumerate((PageKind.TEXT, PageKind.PLATE)):
        await kit.seed_scan_page(book_id, order_key=f'a{index}', kind=page_kind, image=png_bytes(sheet(FIRST)))
    for kind in (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE):
        split = RecipeDraft(steps=[Step(processor_key=SPLIT_NONE)])
        await kit.edit_recipe(actor, book_id, Stage.PAGE_SPLIT, split, kind=kind)
        params = {
            field.value: MARGIN_MM
            for field in (
                NormalizeParam.MARGIN_TOP,
                NormalizeParam.MARGIN_BOTTOM,
                NormalizeParam.MARGIN_INNER,
                NormalizeParam.MARGIN_OUTER,
            )
        }
        if kind is owner:
            params[fixed.value] = requested
            params[NormalizeParam.BOOK_DPI.value] = dpi
        draft = RecipeDraft(steps=[Step(processor_key=NORMALIZE, params=params)])
        await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, draft, kind=kind)
    await run_stage(kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))
    pages = await book_of(book_id, databases=kit.databases)
    frames = []
    sizes = []
    for selection in (None, None, (pages[FIRST].id,), (pages[LAST].id,)):
        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=selection))
        for page in pages:
            version = await head_of(kit, book_id, page, Stage.GEOMETRY)
            assert version.params[fixed] == requested
            sizes.append((version.data[VersionData.WIDTH_PX], version.data[VersionData.HEIGHT_PX]))
            frame = Rect.from_data(version.data[VersionData.CONTENT_FRAME])
            placed = Rect.from_data(version.data[VersionData.SCAN_FRAME])
            frames.append(frame)
            assert placed.width == pytest.approx(frame.width, abs=TOLERANCE_PX)
            assert placed.height == pytest.approx(frame.height, abs=TOLERANCE_PX)
    assert len(set(sizes)) == 1
    assert all(frame == frames[FIRST] for frame in frames)


# A plate may have an unrelated setting retained from an earlier recipe.
PLATE_PITCH = 37.0
PLATE_GLYPH = 17.0
COMMON_SHEET = (1000, 1400)


@pytest.mark.parametrize('fixed_plate', [False, True])
async def test_unrelated_plate_type_cannot_change_repeated_text_placement(
    fx_cv_kit: ProcessingKit, *, fixed_plate: bool
) -> None:
    """Use the plate as a size reference only, even when it is the only untouched page.

    :param fx_cv_kit: Real OpenCV services.
    :type fx_cv_kit: ProcessingKit
    :param fixed_plate: Whether the plate skips the first pass entirely.
    :type fixed_plate: bool
    """
    kit = fx_cv_kit
    actor, book_id = await kit.seed_book()
    for index, page_kind in enumerate((PageKind.TEXT, PageKind.PLATE)):
        await kit.seed_scan_page(book_id, order_key=f'a{index}', kind=page_kind, image=png_bytes(sheet(index)))
    for kind in (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE):
        split = RecipeDraft(steps=[Step(processor_key=SPLIT_NONE)])
        await kit.edit_recipe(actor, book_id, Stage.PAGE_SPLIT, split, kind=kind)
        params: dict[str, object] = {}
        if kind is RecipeKind.COLOR_PICTURE:
            params.update(keep_type=True, line_height=PLATE_PITCH, letter_height=PLATE_GLYPH)
            if fixed_plate:
                params.update(page_width=COMMON_SHEET[0], page_height=COMMON_SHEET[1], book_dpi=PRINT_DPI)
        draft = RecipeDraft(steps=[Step(processor_key=NORMALIZE, params=params)])
        await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, draft, kind=kind)
    await run_stage(kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))
    text, plate = await book_of(book_id, databases=kit.databases)
    fields = (NormalizeParam.LINE_HEIGHT, NormalizeParam.LETTER_HEIGHT, NormalizeParam.BOOK_DPI)
    targets = []
    for selection in (None, None, (text.id, plate.id), (text.id,), (plate.id,), None):
        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=selection))
        version = await head_of(kit, book_id, text, Stage.GEOMETRY)
        other = await head_of(kit, book_id, plate, Stage.GEOMETRY)
        assert other.params[NormalizeParam.LINE_HEIGHT] == PLATE_PITCH
        frame = Rect.from_data(version.data[VersionData.CONTENT_FRAME])
        opposite = Rect.from_data(other.data[VersionData.CONTENT_FRAME])
        assert (frame.width, frame.height) == (opposite.width, opposite.height)
        assert frame.left + frame.width + opposite.left == pytest.approx(version.data[VersionData.WIDTH_PX])
        targets.append(tuple(version.params[field] for field in fields))
    assert len(set(targets)) == 1, targets
