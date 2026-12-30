"""The half of the Text size step that reads the book: the type every page of the book is brought to.

``geometry.text_size`` records on every page the height of the reference letter, the distance between the lines and the
resolution of the scan, and no step sees more than one page. ``TextSizeBook`` reads what the step recorded on the
current version of every page and works the targets of the book out of it with ``BookType``: the resolution of the
book and the medians of the letter height and of the line height at that resolution. A run of the stage lays them over
the parameters that are 0 without writing them anywhere, and the ``measure-book`` job writes them into the step of every
recipe, where the user sees them in the form. A run of some pages of a book whose other pages were brought to a type
already keeps that type, so a page run alone matches the rest. ``geometry.normalize`` reads the factor the step chose
from its input and sizes the sheet of the book after it. A measure of the book gives it the factor each page gets from
the targets the measure writes, by the rule a run follows (``TypeSample.fitted``), so the type and the sheet the
measure writes belong together.
"""

from collections import Counter
from typing import TYPE_CHECKING, override

from attrs import frozen

from bookreviver.core.plugins import BookStep
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.processors import BookMeasures
from bookreviver.domain.text_scale import (
    DEFAULT_MAX_SCALE_CHANGE,
    BookType,
    TypeParam,
    TypeSample,
    TypeSetting,
    TypeTarget,
)
from bookreviver.domain.versions import VersionData, VersionState, physical_dpi
from bookreviver.plugins.geometry.normalize import NORMALIZE_KEY
from bookreviver.plugins.geometry.normalize_book import is_earlier_placement, placed_scale

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from bookreviver.core.content import BookContent
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.stages import Stage
    from bookreviver.domain.versions import PageVersion

# The fields of the Text size step that are 0 until the book gives them a value
BOOK_FIELDS: tuple[TypeParam, ...] = (TypeParam.LINE_HEIGHT, TypeParam.BOOK_DPI, TypeParam.LETTER_HEIGHT)


def wants_the_book(params: MetadataMap) -> bool:
    """Tell whether the step leaves the height of the type or the resolution to the book, which fills it in on a run.

    The parameters may be read as a recipe stores them: a field they lack takes the default of the processor, which is
    0 for every field the book fills in. One height of the type settles the type, and the resolution of the book is
    left to it until it has a value, since the factor of a page converts its scan to that resolution. A book none of
    whose pages has a resolution is asked on every run, and gives nothing, so the versions of the first run are kept.

    :param params: The parameters of the step.
    :type params: MetadataMap
    :returns: Whether a field is left to the book.
    :rtype: bool
    """
    height = params.get(TypeParam.LETTER_HEIGHT) or params.get(TypeParam.LINE_HEIGHT)
    return not (height and params.get(TypeParam.BOOK_DPI))


def sample_of(version: PageVersion) -> TypeSample | None:
    """Read what a version of the Text size step measured of the type of its page.

    A version of Margins an earlier release made measured the type too, and recorded the line height after it scaled
    the box, so the line height is brought back to the pixels of the scan by the factor of the box.

    :param version: The version the step made, or a version of Margins an earlier release made.
    :type version: PageVersion
    :returns: The sample, or None for a page the step passed unchanged.
    :rtype: TypeSample | None
    """
    data = version.data
    if data.get(VersionData.SKIPPED) is True:
        return None

    letters, pitch = data.get(VersionData.GLYPH_HEIGHT), data.get(VersionData.LINE_HEIGHT_PX)
    scaled = placed_scale(data) if VersionData.BLOCK_SCALE in data else 1.0

    return TypeSample(
        letters=float(letters) if isinstance(letters, int | float) else 0.0,
        line_height=float(pitch) / scaled if isinstance(pitch, int | float) else 0.0,
        dpi=physical_dpi(data.get(VersionData.SCAN_DPI)),
        keep_type=bool(version.params.get(TypeParam.KEEP_TYPE)),
        match=bool(data.get(VersionData.MATCH_TYPE)),
        corrected=data.get(VersionData.DPI_CORRECTED) is True,
    )


def setting_of(version: PageVersion) -> TypeSetting:
    """Read the targets a version of the Text size step brought its page to, from the parameters it ran with.

    :param version: The version the step made.
    :type version: PageVersion
    :returns: The resolution, the letter height and the line height, each zero where the step had none.
    :rtype: TypeSetting
    """
    params = version.params
    return TypeSetting(
        dpi=float(params.get(TypeParam.BOOK_DPI, 0)),
        letters=float(params.get(TypeParam.LETTER_HEIGHT, 0)),
        line_height=float(params.get(TypeParam.LINE_HEIGHT, 0)),
    )


def retained(versions: Sequence[PageVersion]) -> TypeSetting | None:
    """Choose the targets most pages of text outside a run were brought to, which the run keeps.

    :param versions: The versions of the pages outside the run.
    :type versions: Sequence[PageVersion]
    :returns: The most common targets of the pages whose type was not kept, or the most common resolution when every
              page kept its type, or None when no page was brought to a target yet.
    :rtype: TypeSetting | None
    """
    body: Counter[TypeSetting] = Counter()
    dpis: Counter[float] = Counter()

    for version in versions:
        setting = setting_of(version)

        if setting.dpi:
            dpis[setting.dpi] += 1

        if not version.params.get(TypeParam.KEEP_TYPE) and (setting.letters or setting.line_height):
            body[setting] += 1

    if body:
        return body.most_common(1)[0][0]

    if dpis:
        return TypeSetting(dpi=dpis.most_common(1)[0][0])

    return None


@frozen
class TextSizeBook(BookStep):
    """The half of the Text size step that reads the book: the resolution and the type its pages share.

    :ivar key: Key of the processor of the step, which names the versions it made.
    """

    key: str

    @override
    def common_inputs(self, steps: Sequence[MetadataMap]) -> MetadataMap:
        """Choose the physical unit before the type is measured across page kinds.

        :param steps: Active settings of the book's page kinds.
        :type steps: Sequence[MetadataMap]
        :returns: Explicit book DPI if any participating recipe sets it.
        :rtype: MetadataMap
        :raises ConflictError: If the physical references disagree.
        """
        # A target DPI is an equality constraint. Taking a median here would
        # silently change an explicit print size. Only scan DPI is estimated.
        values = {dpi for step in steps if (dpi := physical_dpi(step.get(TypeParam.BOOK_DPI)))}
        if len(values) > 1:
            message = f'Conflicting {TypeParam.BOOK_DPI} values for {self.key} across page kinds: {sorted(values)}.'
            raise ConflictError(message)
        return {TypeParam.BOOK_DPI.value: values.pop()} if values else {}

    @override
    def leaves_to_book(self, params: MetadataMap) -> bool:
        """Tell whether the height of the type or the resolution is 0, which the book fills in when the step runs.

        :param params: Parameters of the step, as a recipe stores them or with the defaults filled in.
        :type params: MetadataMap
        :returns: Whether a field is left to the book.
        :rtype: bool
        """
        return wants_the_book(params)

    @override
    def from_book(
        self, content: BookContent, stage: Stage, params: MetadataMap, fresh: Mapping[PageId, PageVersion]
    ) -> MetadataMap:
        """Work out the targets of the type that are 0, from what the step measured on the pages of the book.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the step.
        :type stage: Stage
        :param params: Parameters of the step with the defaults filled in.
        :type params: MetadataMap
        :param fresh: The versions of the step a run has just made, by page.
        :type fresh: Mapping[PageId, PageVersion]
        :returns: The fields to lay over the parameters, none when nothing is 0.
        :rtype: MetadataMap
        """
        return self.for_run(content, stage, [params], fresh, fresh.keys())[0]

    @override
    def for_run(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        fresh: Mapping[PageId, PageVersion],
        participating: Collection[PageId],
    ) -> Sequence[MetadataMap]:
        """Work the type of the book out once for every page kind, keeping the type of the pages the run leaves.

        :param content: Book snapshot shared by all participating page kinds.
        :type content: BookContent
        :param stage: Stage being rendered.
        :type stage: Stage
        :param steps: Automatic recipes with shared constraints resolved.
        :type steps: Sequence[MetadataMap]
        :param fresh: Successful measurements from this run.
        :type fresh: Mapping[PageId, PageVersion]
        :param participating: Pages scheduled for this processor, including fully configured recipes.
        :type participating: Collection[PageId]
        :returns: Overrides in recipe order.
        :rtype: Sequence[MetadataMap]
        """
        others = self._versions(content, stage, participating)
        held = retained(others) if fresh else None
        versions = list(fresh.values()) if held is not None else [*others, *fresh.values()]
        book = BookType([sample for version in versions if (sample := sample_of(version)) is not None])
        return [self._unset(book.settings(params, held), params) if wants_the_book(params) else {} for params in steps]

    @override
    def measured(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        given: Mapping[PageId, MetadataMap],
    ) -> BookMeasures:
        """Measure the type of the pages of the book for the Text size step of each recipe of the stage.

        Each page is given the factor, the resolution and the kind of type a run brings it to by the targets the
        measure writes, by the rule the step follows, so Margins sizes the sheet of the book by the same type.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the steps.
        :type stage: Stage
        :param steps: Parameters of the Text size step in each recipe of the stage that has one.
        :type steps: Sequence[MetadataMap]
        :param given: What the measures of the steps before it give each page, which no step before Text size changes.
        :type given: Mapping[PageId, MetadataMap]
        :returns: The resolution, the letter height and the line height of the book for each of the steps, and the type
                  each measured page is brought to by them, none when the step has measured no page of the book.
        :rtype: BookMeasures
        """
        measured = [
            (version, sample) for version in self._versions(content, stage, ()) if (sample := sample_of(version))
        ]
        if not measured:
            # The step may be off, or stand only in recipes of kinds of page the book lacks, while Margins still
            # measures the sheet
            return BookMeasures(steps=[{} for _ in steps])

        # The recipe cannot tell a height an earlier measure wrote from one set by hand, so the measure works both out
        # again, while a run keeps a height set by hand. The resolution is shared, so every recipe gets the one type
        book = BookType([sample for _, sample in measured])
        written = book.settings(self.common_inputs(steps))

        pages = {version.page_id: self._brought(version, sample, written) for version, sample in measured}
        return BookMeasures(steps=[dict(written) for _ in steps], pages=pages)

    @override
    def page_size(self, params: MetadataMap) -> tuple[int, int] | None:
        """Tell that the step brings no page to a size, since it only measures the type.

        :param params: Parameters of the step as a recipe stores them.
        :type params: MetadataMap
        :returns: None, always.
        :rtype: tuple[int, int] | None
        """
        return None

    @staticmethod
    def _brought(version: PageVersion, sample: TypeSample, written: Mapping[str, float]) -> MetadataMap:
        """Bring a measured page to the targets a measure writes, as a run of the step by them records it.

        :param version: The version that measured the page, whose parameters hold its limit of the change of type.
        :type version: PageVersion
        :param sample: What the version measured of the type of the page.
        :type sample: TypeSample
        :param written: The targets the measure writes, by the name of the parameter of each.
        :type written: Mapping[str, float]
        :returns: The factor of the page, the resolution it is brought to, and whether it is a page of text.
        :rtype: MetadataMap
        """
        target = TypeTarget(
            dpi=written.get(TypeParam.BOOK_DPI, 0.0),
            letters=written.get(TypeParam.LETTER_HEIGHT, 0.0),
            pitch=written.get(TypeParam.LINE_HEIGHT, 0.0),
            limit=float(version.params.get(TypeParam.MAX_SCALE_CHANGE, DEFAULT_MAX_SCALE_CHANGE)),
        )
        fit = sample.fitted(target)
        return {VersionData.TYPE_SCALE: fit.factor, VersionData.TYPE_DPI: fit.dpi, VersionData.BODY_TYPE: fit.body}

    @staticmethod
    def _unset(settings: MetadataMap, params: MetadataMap) -> MetadataMap:
        """Keep the targets the parameters leave at 0, and only the resolution when the type is settled.

        A page that keeps its type and a step with a height of the type set by hand use no other target of the book.

        :param settings: The targets of the book.
        :type settings: MetadataMap
        :param params: The parameters of the step.
        :type params: MetadataMap
        :returns: The fields to lay over the parameters.
        :rtype: MetadataMap
        """
        settled = (
            params.get(TypeParam.KEEP_TYPE) or params.get(TypeParam.LETTER_HEIGHT) or params.get(TypeParam.LINE_HEIGHT)
        )
        names = (TypeParam.BOOK_DPI,) if settled else BOOK_FIELDS
        return {name.value: settings[name] for name in names if name in settings and not params.get(name)}

    def _versions(self, content: BookContent, stage: Stage, leaving_out: Collection[PageId]) -> list[PageVersion]:
        """Find the ready version that measured the type on the way to the current version of every page but some.

        The step measures the type of a page it ran on. A page an earlier release placed has a version of the step
        that measured nothing, and its type in the version of Margins, which measured it then.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: The stage of the step.
        :type stage: Stage
        :param leaving_out: Pages that are not read.
        :type leaving_out: Collection[PageId]
        :returns: The ready versions, one for each page that has one.
        :rtype: list[PageVersion]
        """
        made = content.pages.made_by(stage, self.key, leaving_out=leaving_out)
        ready = [each for each in made if each.state is VersionState.READY]
        typed = {each.page_id for each in ready if VersionData.TYPE_SCALE in each.data}

        placed = content.pages.made_by(stage, NORMALIZE_KEY, leaving_out=leaving_out)
        earlier = [
            each
            for each in placed
            if each.state is VersionState.READY and each.page_id not in typed and is_earlier_placement(each)
        ]

        untyped = {each.page_id for each in earlier}
        return [*(each for each in ready if each.page_id not in untyped), *earlier]
