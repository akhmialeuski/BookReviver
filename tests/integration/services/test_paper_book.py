"""A partial paper run must retain the colour on untouched leaves."""

from typing import TYPE_CHECKING

import pytest
from PIL import Image

from bookreviver.domain.geometry import PaperAction, PaperMark, Point, Regions
from bookreviver.domain.jobs import StageRun
from bookreviver.domain.page_steps import NewPageEdit
from bookreviver.domain.stages import Stage
from bookreviver.domain.step_settings import PaperParam, PaperSurface
from bookreviver.domain.step_values import ValueField, ValueScope, ValueTarget
from bookreviver.domain.versions import VersionData
from tests.harness.builders.domain import open_for
from tests.harness.builders.page_steps import address_of
from tests.harness.builders.spreads import book_of, head_of, run_stage, use_recipe
from tests.harness.images.samples import png_bytes

if TYPE_CHECKING:
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit


MANUAL, AUTOMATIC = '#b09070', '#f0d0b0'
POINT = Point(x=40, y=60)
RADIUS = 10
PAPER_EDIT = Regions(
    paper_marks=(
        PaperMark(mode=PaperAction.PROTECT, points=(POINT,), radius=RADIUS),
        PaperMark(mode=PaperAction.CLEAN, points=(Point(x=150, y=100),), radius=RADIUS),
    ),
)
# The setting the pipette of the paper tools writes the picked colour to.
COLOUR_FIELD = 'colour'


@pytest.mark.anyio
async def test_background_uses_one_colour_for_a_batch_and_a_single_page(fx_cv_kit: ProcessingKit) -> None:
    """Measure three different scans as a book and repeat only the darkest leaf.

    :param fx_cv_kit: The services over the real processors.
    :type fx_cv_kit: ProcessingKit
    """
    actor, book_id = await fx_cv_kit.seed_book()

    for index, colour in enumerate(('#b09070', '#d0b090', '#f0d0b0')):
        image = Image.new('RGB', (320, 480), colour)
        await fx_cv_kit.seed_scan_page(book_id, order_key=f'a{index}', image=png_bytes(image))

    for stage, key in ((Stage.PAGE_SPLIT, 'split.none'), (Stage.BACKGROUND, 'background.paper')):
        await use_recipe(fx_cv_kit, actor, book_id, stage, key)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=stage))

    pages = await book_of(book_id, databases=fx_cv_kit.databases)

    for page in pages:
        version = await head_of(fx_cv_kit, book_id, page, Stage.BACKGROUND)
        assert version.params['book_colour'] == '#d0b090'

    await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.BACKGROUND, page_ids=(pages[0].id,)))
    repeated = await head_of(fx_cv_kit, book_id, pages[0], Stage.BACKGROUND)

    assert repeated.params['book_colour'] == '#d0b090'


@pytest.mark.anyio
async def test_paper_edit_survives_batch(fx_cv_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
    """Only automatic pages contribute to the common tone after a page edit.

    :param fx_cv_kit: Processing services with the real Background step.
    :type fx_cv_kit: ProcessingKit
    :param fx_open_book: Open a book for edits.
    :type fx_open_book: BookOpener
    """
    actor, book_id = await fx_cv_kit.seed_book()
    for index, colour in enumerate((MANUAL, AUTOMATIC)):
        image = Image.new('RGB', (320, 480), colour)
        await fx_cv_kit.seed_scan_page(book_id, order_key=f'a{index}', image=png_bytes(image))
    await use_recipe(fx_cv_kit, actor, book_id, Stage.PAGE_SPLIT, 'split.none')
    await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))

    stage = Stage.BACKGROUND
    processor = 'background.paper'
    await use_recipe(fx_cv_kit, actor, book_id, stage, processor)
    recipe = await fx_cv_kit.recipe_of(actor, book_id, stage)
    pages = await book_of(book_id, databases=fx_cv_kit.databases)
    selected, other = pages

    key = await fx_cv_kit.edit_key(book_id, selected, stage, processor)
    await fx_cv_kit.edits().save(
        fx_open_book(actor, book_id), address_of(key), NewPageEdit(kind=Regions.editor, geometry=PAPER_EDIT), None
    )
    picked = ValueTarget(scope=ValueScope.PAGES, page_ids=(selected.id,))
    for name, value in ((PaperParam.SURFACE.value, PaperSurface.SAMPLE.value), (COLOUR_FIELD, MANUAL)):
        field = ValueField(step_id=recipe.steps[0].step_id, name=name, target=picked)
        await fx_cv_kit.page_settings().change(open_for(actor, book_id), field, value)

    for selection in ((selected.id,), (selected.id, other.id)):
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=stage, page_ids=selection))
        result = await head_of(fx_cv_kit, book_id, selected, stage)
        assert result.params[COLOUR_FIELD] == MANUAL
        assert VersionData.PAPER_SAMPLE not in result.data
        assert Regions.from_data(result.data[VersionData.PICTURE_REGIONS]).zones

    untouched = await head_of(fx_cv_kit, book_id, other, stage)
    assert untouched.params['book_colour'] == AUTOMATIC
    assert not Regions.from_data(untouched.data[VersionData.PICTURE_REGIONS]).zones
