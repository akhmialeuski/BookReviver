"""A partial paper run must retain the colour on untouched leaves."""

from typing import TYPE_CHECKING

import pytest
from PIL import Image

from bookreviver.domain.jobs import StageRun
from bookreviver.domain.stages import Stage
from tests.harness.builders.spreads import book_of, head_of, run_stage, use_recipe
from tests.harness.images.samples import png_bytes

if TYPE_CHECKING:
    from tests.harness.builders.processing import ProcessingKit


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
