"""Books whose geometry ran with the fake processor or with the real Margins step, for the tests of several modules.

The fake processor runs on pages of the fake kit: a page of its own, a recipe of two steps of it, or a book of text
pages with the step a value of a part of the book is given for. The sheets are scans with a block of text of another
size on each, as the pages of a book without Select content are, which the real Text size and Margins steps size by the
book.
"""

from typing import TYPE_CHECKING

from PIL import Image

from bookreviver.domain.jobs import StageRun
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.recipes import RecipeDraft, Step
from bookreviver.domain.stages import Stage
from bookreviver.domain.step_values import ValueField, ValueTarget
from bookreviver.domain.text_scale import TypeMethod, TypeParam
from tests.harness.builders.processing import open_book
from tests.harness.builders.spreads import book_of, run_stage, stage_of, use_recipe
from tests.harness.fakes.processors import STRENGTH_PARAMETER, FakeProcessor
from tests.harness.images.samples import PAPER, png_bytes, text_page

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId, StepId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import Page, PageKind
    from bookreviver.domain.step_values import ValueScope
    from bookreviver.domain.versions import PageVersion
    from tests.harness.builders.processing import ProcessingKit

GEOMETRY_RUN: StageRun = StageRun(stage=Stage.GEOMETRY)
NORMALIZE: str = 'geometry.normalize'
TEXT_SIZE: str = 'geometry.text_size'
# Text size measures the type by the ink of the block, so the books of the tests need no model of recognition
BY_THE_LINES: MetadataMap = {TypeParam.METHOD: TypeMethod.LINES}
SPLIT_NONE: str = 'split.none'
SHEET_SIZE_PX: tuple[int, int] = (900, 1_200)
# The size of the text page each block is cut from, and where the block lies on its sheet, for the three pages
BLOCKS: tuple[tuple[tuple[int, int], tuple[int, int]], ...] = (
    ((500, 700), (120, 150)),
    ((700, 900), (100, 100)),
    ((560, 760), (200, 180)),
)


async def ran_geometry(kit: ProcessingKit) -> tuple[Actor, BookId, Page, PageVersion]:
    """Seed a page and run the geometry stage on it once.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :returns: The actor, the book, the page and the version the run made.
    :rtype: tuple[Actor, BookRecord, Page, PageVersion]
    """
    actor, book_id = await kit.seed_book()
    page, _ = await kit.seed_scan_page(book_id)
    await kit.seed_base_version(book_id, page)

    await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

    record = await stage_of(book_id, page, Stage.GEOMETRY, databases=kit.databases)
    assert record.head_version_id is not None

    return actor, book_id, page, await kit.stored_version(book_id, record.head_version_id)


async def ran_steps(
    kit: ProcessingKit, *, first_on: bool = True, count: int = 2
) -> tuple[Actor, BookId, Page, list[StepId], list[PageVersion]]:
    """Seed a page, save a geometry recipe of steps of one processor, and run it.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param first_on: Whether the first step is switched on.
    :type first_on: bool
    :param count: How many steps the recipe has.
    :type count: int
    :returns: The actor, the book, the page, the identifiers of the steps, and the versions the run made in the order
              of their steps.
    :rtype: tuple[Actor, BookRecord, Page, list[StepId], list[PageVersion]]
    """
    actor, book_id = await kit.seed_book()
    page, _ = await kit.seed_scan_page(book_id)
    await kit.seed_base_version(book_id, page)

    steps = [
        Step(processor_key=FakeProcessor.spec.key, enabled=first_on),
        *(Step(processor_key=FakeProcessor.spec.key) for _ in range(count - 1)),
    ]
    recipe = await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps))
    await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

    found = await kit.databases.open(book_id).read(lambda repos: repos.page_versions.list_for_page(page.id))
    in_stage = [version for version in found if version.stage is Stage.GEOMETRY]

    # The order is the one of the chain, not of the creation times: each step reads the version of the step before
    # it, and the first reads the image of an earlier stage
    read = {version.input_id: version for version in in_stage}
    made: list[PageVersion] = []
    next_version = next((version for version in in_stage if version.input_id not in {v.id for v in in_stage}), None)

    while next_version is not None:
        made.append(next_version)
        next_version = read.get(next_version.id)

    return actor, book_id, page, [step.step_id for step in recipe.steps], made


async def step_of(kit: ProcessingKit, book_id: BookId) -> Step:
    """Read the step of the active geometry recipe of the book, which runs the fake processor.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: The book.
    :type book_id: BookId
    :returns: The first step of the recipe.
    :rtype: Step
    """
    return (await kit.recipes.of_kind(await open_book(kit, book_id), Stage.GEOMETRY, RecipeKind.TEXT)).steps[0]


async def ran_book(kit: ProcessingKit, *, count: int = 4) -> tuple[Actor, BookId, list[Page], StepId]:
    """Seed a book of text pages in order, run the geometry stage on all of them, and find its step.

    The pages are at the places 1 to ``count`` of the book, so the first is an odd page and the second an even one.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param count: How many pages to seed.
    :type count: int
    :returns: The actor, the book, the pages and the identifier of the step of the geometry recipe.
    :rtype: tuple[Actor, BookRecord, list[Page], StepId]
    """
    actor, book_id = await kit.seed_book()
    pages = [(await kit.seed_scan_page(book_id, order_key=f'a{number}'))[0] for number in range(count)]
    for page in pages:
        await kit.seed_base_version(book_id, page)
    await run_stage(kit, actor, book_id, GEOMETRY_RUN)
    return actor, book_id, pages, (await step_of(kit, book_id)).step_id


def strength_field(step_id: StepId, target: ValueTarget) -> ValueField:
    """Name the strength of the step together with the pages a value of it is for.

    :param step_id: The step of the geometry recipe.
    :type step_id: StepId
    :param target: The pages.
    :type target: ValueTarget
    :returns: The field.
    :rtype: ValueField
    """
    return ValueField(step_id=step_id, name=STRENGTH_PARAMETER, target=target)


def on(scope: ValueScope, *pages: Page, label: str = '') -> ValueTarget:
    """Name the pages a value is for.

    :param scope: The kind of part of the pages.
    :type scope: ValueScope
    :param pages: The pages, for the scope of pages.
    :type pages: Page
    :param label: Label of the group, for the scope of a group.
    :type label: str
    :returns: The target.
    :rtype: ValueTarget
    """
    return ValueTarget(scope=scope, page_ids=tuple(page.id for page in pages), group_label=label)


def sheet(index: int) -> Image.Image:
    """Draw the sheet of a page: paper with a block of text on it, whose size and place are those of the page.

    :param index: Number of the page in the book.
    :type index: int
    :returns: The gray sheet.
    :rtype: Image.Image
    """
    size, place = BLOCKS[index]
    page = text_page(*size)

    ink = Image.eval(page, lambda value: PAPER - value)
    block = page.crop(ink.getbbox())

    sheet_of_paper = Image.new('L', SHEET_SIZE_PX, PAPER)
    sheet_of_paper.paste(block, place)
    return sheet_of_paper


async def seed_sheet_book(kit: ProcessingKit) -> tuple[Actor, BookId, list[Page]]:
    """Seed a book of the sheets, shown whole by the page split, with Margins as the one step of the Geometry recipe.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :returns: The actor, the book and the pages in book order.
    :rtype: tuple[Actor, BookRecord, list[Page]]
    """
    actor, book_id = await kit.seed_book()
    for index in range(len(BLOCKS)):
        await kit.seed_scan_page(book_id, order_key=f'a{index}', image=png_bytes(sheet(index)))
    await use_recipe(kit, actor, book_id, Stage.PAGE_SPLIT, SPLIT_NONE)
    await run_stage(kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))
    await use_recipe(kit, actor, book_id, Stage.GEOMETRY, NORMALIZE)
    return actor, book_id, await book_of(book_id, databases=kit.databases)


async def seed_kinds_book(
    kit: ProcessingKit,
    *,
    pages: Sequence[tuple[PageKind, Image.Image]],
    params: Mapping[RecipeKind, MetadataMap],
    types: Mapping[RecipeKind, MetadataMap] | None = None,
) -> tuple[Actor, BookId, list[Page]]:
    """Seed a book of pages of some kinds, split whole, with Text size and Margins as the Geometry steps of every kind.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param pages: The kind and the scan of each page, in book order.
    :type pages: Sequence[tuple[PageKind, Image.Image]]
    :param params: The parameters of Margins in the recipe of a kind, which is left empty for a kind not given.
    :type params: Mapping[RecipeKind, MetadataMap]
    :param types: The parameters of Text size in the recipe of a kind beside its measure by the lines, none unless
                  given.
    :type types: Mapping[RecipeKind, MetadataMap] | None
    :returns: The actor, the book and the pages in book order.
    :rtype: tuple[Actor, BookId, list[Page]]
    """
    actor, book_id = await kit.seed_book()
    for index, (kind, image) in enumerate(pages):
        await kit.seed_scan_page(book_id, order_key=f'a{index}', kind=kind, image=png_bytes(image))

    for recipe in RecipeKind:
        split = RecipeDraft(steps=[Step(processor_key=SPLIT_NONE)])
        await kit.edit_recipe(actor, book_id, Stage.PAGE_SPLIT, split, kind=recipe)

        typed = {**BY_THE_LINES, **(types or {}).get(recipe, {})}
        steps = [
            Step(processor_key=TEXT_SIZE, params=typed),
            Step(processor_key=NORMALIZE, params=dict(params.get(recipe, {}))),
        ]
        await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps), kind=recipe)

    await run_stage(kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))

    return actor, book_id, await book_of(book_id, databases=kit.databases)
