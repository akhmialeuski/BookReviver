"""Flattening a page that is bent, as a page of a thick book is where it curves into the gutter.

``geometry.dewarp`` finds how the lines of a page are bent, which neither a turn nor a perspective straightens, and
remaps the page so that they are straight. The method says how the bend is found, and the parameters of each method are
its own:

* ``text-lines`` finds the lines of text, fits a cubic curve through the middle of each, and makes every line straight
  at the height it has at the middle of the page. A page with fewer than ``min_lines`` lines is left as it is and
  marked for review. A page whose lines are still further from straight than ``max_residual`` after the fit is
  flattened and marked for review.
* ``page-edges`` does the same with the top and the bottom edge of the sheet, as the mode ``marginal`` of ScanTailor
  does, for pages with an illustration and too few lines of text. It needs a background that parts from the paper.
* ``uvdoc`` asks the UVDoc network, which is downloaded the first time it is used.

``DewarpMethod.DOCRES`` is declared and not offered: its network needs a graphics card, which the plugin of the optional
group ``gpu`` brings.

A page whose lines are bent by less than ``min_bend`` pixels for each thousand of its width has no bend worth
correcting, and is left as it is with the review reason ``not-applied``, so a flat page is not spoiled by a needless
resampling. The bend, the number of lines, the residual and a summary of the curves go into the data of the version. A
``mesh`` edit of the user, two curves or a grid of them, replaces the search and has the confidence 1 and no minimum
of bend.

The image is remapped by ``FlatteningField``, and the mesh file it writes is stored by the runner of steps, which gives
the version the transform ``mesh(key)``.
"""

from functools import cached_property
from typing import TYPE_CHECKING, Annotated, Literal, Self, override

from pydantic import ConfigDict, Field, RootModel, Tag

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Mesh
from bookreviver.domain.processors import OrderRule, ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.step_settings import DewarpMethod
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.column_lines import BodyColumns, ColumnLines, row_error
from bookreviver.plugins.geometry.corner_fit import MAX_GUTTER_PERCENT
from bookreviver.plugins.geometry.dewarp_methods import (
    MIN_CURVES,
    PageEdgesMethod,
    TextLinesMethod,
    UvDocMethod,
)
from bookreviver.plugins.geometry.mesh_warp import Flattening, FlatteningField, Unfound
from bookreviver.plugins.geometry.table_grid import check_grid
from bookreviver.plugins.geometry.uvdoc import UvDocModel
from bookreviver.plugins.kit.base import METHOD_TITLE, ModelProcessor, Params, method_discriminator
from bookreviver.plugins.kit.cv_image import (
    MANUAL_CONFIDENCE,
    NO_IMAGE,
    color_mode_of,
    image_data,
    read_samples,
    settle_review,
    source_size_data,
    write_png,
)
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from bookreviver.domain.images import ColorMode
    from bookreviver.plugins.geometry.text_lines import LineSample
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import ProcessorSettings, StepInput

DEWARPED_IMAGE_NAME: str = 'dewarped.png'
MESH_FILE_NAME: str = 'mesh.json'
# What the comparison of the methods chooses when none straightens the rows, and the name of the score of the source
KEPT_SOURCE: str = 'original'
# The name of the count of the table cells the check of a corrected table matched
MATCHED_CELLS: str = 'cells'
NOT_CONFIGURED: str = 'The method uvdoc needs the models directory of the settings, which this processor was not given.'


class BendParams(Params):
    """How much of a bend is worth correcting, whichever way it is found.

    :ivar min_bend: Bend below which the page is left as it is.
    """

    min_bend: float = Field(
        default=2.0,
        ge=0,
        le=100,
        title='Least bend',
        description='Bend, in pixels for each thousand of the width of the page, below which the page is left as it is',
    )


class ResidualParams(BendParams):
    """How crooked the lines may still be after the page is flattened, for the methods that follow curves.

    :ivar max_residual: Residual above which the page is marked for review.
    """

    max_residual: float = Field(
        default=3.0,
        gt=0,
        le=100,
        title='Greatest residual',
        description='How far the lines may still be from straight, in pixels for each thousand of the width of the '
        'page, before the page is marked for review',
    )


class TextLinesParams(ResidualParams):
    """The bend found by the curves of the lines of text.

    :ivar method: The lines of text.
    :ivar separate_diagonals: Whether lines that touch only at a corner are kept apart, by reading the ink in
                              four-connectivity.
    :ivar min_lines: Fewest lines the bend is taken from.
    """

    model_config = ConfigDict(title='Lines of text')

    method: Literal[DewarpMethod.TEXT_LINES] = Field(
        default=DewarpMethod.TEXT_LINES,
        title=METHOD_TITLE,
        description='A curve is fitted through the middle of each line of text, and every line is made straight',
    )
    separate_diagonals: bool = Field(
        default=False,
        title='Separate diagonally touching lines',
        description='Use four-connectivity so corner contact alone keeps tightly spaced rows separate.',
    )
    min_lines: int = Field(
        default=5,
        ge=2,
        le=100,
        title='Fewest lines',
        description='Fewest lines of text the bend is taken from, or the page is left as it is and marked for review',
    )


class PageEdgesParams(ResidualParams):
    """The bend found by the top and the bottom edge of the sheet.

    :ivar independent_gutters: Whether each of the four corners of the sheet has a curled end of its own width, over the
                               other gutter widths.
    :ivar auto_gutter: Whether the width of each curled end is measured on its edge, over the width given by hand.
    :ivar gutter_percent: Share of each end of an edge fitted on its own, zero for one curve across the sheet.
    :ivar method: The edges of the sheet.
    """

    model_config = ConfigDict(title='Top and bottom edges of the sheet')

    independent_gutters: bool = Field(
        default=False,
        title='Measure all four corners',
        description='Fit separate left and right curl widths on both edges. Overrides the other gutter widths.',
    )
    auto_gutter: bool = Field(
        default=False,
        title='Measure gutter width',
        description='Fit the top and bottom curl widths independently. Overrides the manual width.',
    )
    gutter_percent: float = Field(
        default=0,
        ge=0,
        le=MAX_GUTTER_PERCENT,
        title='Width of gutter bend (%)',
        description='Try 20 for a local curl on either side. Zero fits the whole sheet with cubic curves.',
    )

    method: Literal[DewarpMethod.PAGE_EDGES] = Field(
        default=DewarpMethod.PAGE_EDGES,
        title=METHOD_TITLE,
        description='The top and the bottom edge of the sheet are made straight, for pages with few lines of text',
    )

    @property
    def local_mesh(self) -> bool:
        """Select the piecewise mesh for edited local edge fits.

        :returns: Whether the configured fit uses local hinges.
        :rtype: bool
        """
        return self.independent_gutters or self.auto_gutter or self.gutter_percent > 0


class UvDocParams(BendParams):
    """The bend found by the UVDoc network.

    :ivar verify_table: Whether a ruled table must keep its cells and come out more rectangular.
    :ivar separate_diagonals: Whether lines that touch only at a corner are kept apart, by reading the ink in
                              four-connectivity.
    :ivar verification_columns: The columns of equal width the rows of text are measured in, each on its own, or zero
                                for the columns of the body that Heron finds.
    :ivar verification_span: Width in pixels of the light correction the rows and the grids are measured on, zero for
                             none.
    :ivar compare_methods: Whether the method that leaves the straightest rows of text is kept.
    :ivar independent_gutters: Whether each of the four corners of the sheet has a curled end of its own width, over the
                               other gutter widths.
    :ivar auto_gutter: Whether the width of each curled end is measured on its edge when the methods are compared.
    :ivar gutter_percent: Share of each end of an edge fitted on its own when the methods are compared, zero for one
                          curve across the sheet.
    :ivar verify_text: Require a measurable improvement of the rows of a text page.
    :ivar method: The UVDoc network.
    """

    model_config = ConfigDict(title='UVDoc network')

    verify_table: bool = Field(
        default=False,
        title='Verify a ruled table',
        description='For a single table with closed cells, including sideways tables. Overrides text comparison. '
        'Keep UVDoc only when cell matching succeeds and rectangularity improves.',
    )
    separate_diagonals: bool = Field(
        default=False,
        title='Separate diagonally touching lines',
        description='Use four-connectivity so corner contact alone keeps tightly spaced rows separate.',
    )
    verification_columns: int = Field(
        default=1,
        ge=0,
        title='Columns for text verification',
        description='Zero selects Heron body columns. Positive counts use equal widths. Multiple columns compare '
        'paper edges and UVDoc without fitting a single curve across unrelated lines.',
    )
    verification_span: int = Field(
        default=0,
        ge=0,
        title='Correct light for verification, px',
        description='Measure lines and grids with a window wider than ink strokes. Zero disables correction.',
    )
    compare_methods: bool = Field(
        default=False,
        title='Select the straightest text',
        description='Compare the same source lines after mapping each candidate back to the scan.',
    )
    independent_gutters: bool = Field(
        default=False,
        title='Measure all four corners',
        description='Fit separate left and right curl widths on both edges. Overrides the other gutter widths.',
    )
    auto_gutter: bool = Field(
        default=False,
        title='Measure gutter width',
        description='Fit the top and bottom curl widths independently. Overrides the manual width.',
    )
    gutter_percent: float = Field(
        default=0,
        ge=0,
        le=MAX_GUTTER_PERCENT,
        title='Local gutter width (%)',
        description='Compare local edge curves. Zero fits the whole sheet.',
    )
    verify_text: bool = Field(
        default=False,
        title='Verify text lines',
        description='Match original lines through the warp. Require a lower median deviation from horizontal '
        'without worsening any column.',
    )
    method: Literal[DewarpMethod.UVDOC] = Field(
        default=DewarpMethod.UVDOC,
        title=METHOD_TITLE,
        description='A neural network predicts how the page is bent; it is downloaded the first time it is used',
    )

    def measure(
        self, image: Samples, span: float, body: BodyColumns | None, field: FlatteningField | None = None
    ) -> ColumnLines:
        """Use the same source column assignment on both sides of the remap.

        :param image: Scan or rendered candidate.
        :type image: Samples
        :param span: Light correction window.
        :type span: float
        :param body: Optional model segmentation.
        :type body: BodyColumns | None
        :param field: Backward map of a rendered candidate.
        :type field: FlatteningField | None
        :returns: Independent line measurements.
        :rtype: ColumnLines
        """
        if body is not None:
            return body.measure(image, span, separate_diagonals=self.separate_diagonals, field=field)
        return ColumnLines.measure(image, self.verification_columns, span, separate_diagonals=self.separate_diagonals)


class PageCheck:
    """One page under the UVDoc method: its source columns, measured once, and the checks of a candidate against them.

    :ivar image: The samples of the page.
    :ivar params: The parameters of the step, which say what is checked and how the lines are measured.
    :ivar settings: What the application told the processor about the machine, where the model of the body columns is.
    :ivar data: Data of the version being made, into which the checks record what they measured.
    :ivar span: Width in pixels of the light correction the lines and the grids are measured on, at the scale of the
                image.
    """

    def __init__(
        self,
        image: Samples,
        params: UvDocParams,
        *,
        scale: float,
        settings: ProcessorSettings | None,
        data: dict[str, object],
    ) -> None:
        """Hold the page and what its checks share.

        :param image: The samples of the page.
        :type image: Samples
        :param params: The parameters of the step.
        :type params: UvDocParams
        :param scale: Size of the image the step reads over the size of the full image.
        :type scale: float
        :param settings: What the application told the processor about the machine.
        :type settings: ProcessorSettings | None
        :param data: Data of the version being made.
        :type data: dict[str, object]
        """
        self.image = image
        self.params = params
        self.settings = settings
        self.data = data
        self.span = params.verification_span * scale

    @classmethod
    def of_uvdoc(
        cls,
        image: Samples,
        params: TextLinesParams | PageEdgesParams | UvDocParams,
        *,
        scale: float,
        settings: ProcessorSettings | None,
        data: dict[str, object],
    ) -> Self | None:
        """Start the checks of a page whose step runs the UVDoc method, the one method whose candidate is checked.

        :param image: The samples of the page.
        :type image: Samples
        :param params: The parameters of the step, of whichever method it runs.
        :type params: TextLinesParams | PageEdgesParams | UvDocParams
        :param scale: Size of the image the step reads over the size of the full image.
        :type scale: float
        :param settings: What the application told the processor about the machine.
        :type settings: ProcessorSettings | None
        :param data: Data of the version being made.
        :type data: dict[str, object]
        :returns: The checks of the page, or None for another method.
        :rtype: Self | None
        """
        if not isinstance(params, UvDocParams):
            return None

        return cls(image, params, scale=scale, settings=settings, data=data)

    @cached_property
    def body(self) -> BodyColumns | None:
        """The body columns Heron finds, when the step measures the lines in them and not in columns of equal width.

        :returns: The columns, or None when the step names a number of columns of equal width.
        :rtype: BodyColumns | None
        """
        return BodyColumns.detect(self.image, self.settings) if not self.params.verification_columns else None

    @cached_property
    def source(self) -> ColumnLines:
        """The lines of the scan in each column, measured once for every candidate, with their count recorded.

        :returns: The lines of the source.
        :rtype: ColumnLines
        """
        original = self.params.measure(self.image, self.span, self.body)

        if self.body is not None:
            self.data[VersionData.DEWARP_COLUMN_LINES] = [len(column) for column in original.columns]

        return original

    def measure(self, raster: Samples, field: FlatteningField) -> ColumnLines:
        """Measure a candidate in the columns of the source, mapped back through its field.

        :param raster: The candidate, remapped flat.
        :type raster: Samples
        :param field: The backward map of the candidate.
        :type field: FlatteningField
        :returns: The lines of the candidate.
        :rtype: ColumnLines
        """
        return self.params.measure(raster, self.span, self.body, field)

    def verify(self, flat: Samples, found: Flattening) -> ReviewReason | None:
        """Check the kind of evidence the step asks for before the warp is saved.

        :param flat: The corrected candidate.
        :type flat: Samples
        :param found: The mapping of the candidate.
        :type found: Flattening
        :returns: Why the source is kept, or None when the candidate passed.
        :rtype: ReviewReason | None
        """
        if self.params.verify_table:
            return self._check_table(flat, found)

        if not self.params.verify_text or self.params.compare_methods:
            return None

        method = self.params.method.value
        score = self.source.score(self.measure(flat, found.field), found.field)
        self.data[VersionData.DEWARP_CHOICE] = KEPT_SOURCE if isinstance(score, ReviewReason) else method

        if isinstance(score, ReviewReason):
            return score

        self.data[VersionData.DEWARP_RMS] = {KEPT_SOURCE: row_error(self.source.rows), method: score}

        return None

    def _check_table(self, flat: Samples, found: Flattening) -> ReviewReason | None:
        """Keep the correction only if the cells of the ruled table match and became more rectangular.

        :param flat: The corrected candidate.
        :type flat: Samples
        :param found: The mapping of the candidate.
        :type found: Flattening
        :returns: Why the source is kept, or None when the table came out more rectangular.
        :rtype: ReviewReason | None
        """
        check = check_grid(self.image, flat, found.field, self.span)

        if check.matched is not None:
            before, after = check.matched
            self.data[VersionData.GRID_ERRORS] = {
                MATCHED_CELLS: len(before.cells),
                KEPT_SOURCE: before.error,
                self.params.method.value: after.error,
            }

        return check.reason


DewarpChoice = Annotated[
    Annotated[TextLinesParams, Tag(DewarpMethod.TEXT_LINES)]
    | Annotated[PageEdgesParams, Tag(DewarpMethod.PAGE_EDGES)]
    | Annotated[UvDocParams, Tag(DewarpMethod.UVDOC)],
    method_discriminator(DewarpMethod.TEXT_LINES),
]


class DewarpParams(RootModel[DewarpChoice]):
    """The method of the search and its parameters, the lines of text when none is named."""


class Dewarp(ModelProcessor, ModelUser):
    """Remaps a bent page so that its lines are straight."""

    params_model = DewarpParams
    spec = ProcessorSpec(
        key='geometry.dewarp',
        version='15',
        title='Dewarp',
        summary='Straightens lines bent into the gutter',
        stage=Stage.GEOMETRY,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
        parameters=DewarpParams.model_json_schema(),
        editor=Mesh.editor,
        after=(
            OrderRule(
                processor_key='geometry.perspective',
                reason=(
                    'Dewarp measures how the lines bend on an upright sheet, so it usually comes after Perspective.'
                ),
            ),
            OrderRule(
                processor_key='geometry.deskew',
                reason=(
                    'Dewarp measures the bend of the lines on a page that is turned level, '
                    'so it usually comes after Deskew.'
                ),
            ),
        ),
    )

    def __init__(self) -> None:
        """Start without the network of the method ``uvdoc``, which ``configure`` makes ready."""
        self._uvdoc: UvDocModel | None = None

    @override
    def configure(self, settings: ProcessorSettings) -> None:
        """Take the models directory, where the network of the method ``uvdoc`` is kept.

        :param settings: What the application tells the processor about the machine.
        :type settings: ProcessorSettings
        """
        super().configure(settings)
        self._uvdoc = UvDocModel(settings.models_dir)

    @override
    def install_models(self) -> None:
        """Download the files of the network of the method ``uvdoc``.

        :raises ConflictError: If the processor was not given a models directory, or a file cannot be downloaded or
            has the wrong digest.
        """
        if self._uvdoc is None:
            raise ConflictError(NOT_CONFIGURED)
        self._uvdoc.install()

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Find how the page is bent and remap it flat.

        :param step_input: The image of the page, the parameters, and the mesh edit if there is one.
        :type step_input: StepInput
        :returns: One output holding the flat page, or the page as it was when it is not bent or the bend is not found.
        :rtype: StepResult
        :raises ConflictError: If there is no image, it cannot be read, or the network is needed and cannot be loaded.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))

        params = DewarpParams.model_validate(step_input.params).root
        image = read_samples(step_input.image)
        color_mode = color_mode_of(image, step_input.input_data)
        data = image_data(image, step_input.input_data, color_mode) | source_size_data(image, step_input.scale)
        page = PageCheck.of_uvdoc(image, params, scale=step_input.scale, settings=self.settings, data=data)

        shape = None if step_input.edit is None else step_input.edit.geometry
        manual = shape.scaled(step_input.scale) if isinstance(shape, Mesh) else None

        found: Flattening | Unfound
        flat: Samples | None = None
        local = isinstance(params, PageEdgesParams) and params.local_mesh

        if manual is not None:
            found = Flattening(
                field=FlatteningField.from_mesh(manual, image.shape[1], local=local),
                mesh=manual,
                lines=len(manual.rows),
                confidence=MANUAL_CONFIDENCE,
            )
        elif page is not None and page.params.compare_methods and not page.params.verify_table:
            found, flat = self._compare(page, color_mode)
        else:
            found = self._search(params, image)

        if isinstance(found, Unfound):
            data |= {VersionData.LINES: found.lines, VersionData.CONFIDENCE: 0.0, VersionData.SKIPPED: True}
            self._record_mesh(data, found.mesh, step_input.scale)
            return self._unchanged(step_input, color_mode, data, found.reason)
        bend = found.field.bend()
        data |= {VersionData.BEND: bend, VersionData.LINES: found.lines}
        self._quality(data, found)
        self._record_mesh(data, found.mesh, step_input.scale)

        if manual is None and bend < params.min_bend:
            data[VersionData.SKIPPED] = True
            return self._unchanged(step_input, color_mode, data, ReviewReason.NOT_APPLIED)

        target = step_input.workdir / DEWARPED_IMAGE_NAME
        if flat is None:
            flat = found.field.remap(image, color_mode)
        if manual is None and page is not None and (reason := page.verify(flat, found)):
            data[VersionData.SKIPPED] = True
            return self._unchanged(step_input, color_mode, data, reason)

        write_png(flat, target, facts=data)

        mesh_file = step_input.workdir / MESH_FILE_NAME
        found.field.write(image.shape[0], mesh_file)

        data[VersionData.SKIPPED] = False

        review = settle_review(data, found.review, step_input.input_data)
        return StepResult(
            outputs=[StepOutput(image=target, color_mode=color_mode, data=data, review=review, mesh=mesh_file)]
        )

    @staticmethod
    def _quality(data: dict[str, object], found: Flattening) -> None:
        """Record the diagnostics available for the selected method.

        :param data: Page metadata.
        :type data: dict[str, object]
        :param found: Selected mapping.
        :type found: Flattening
        """
        if found.corner_widths is not None:
            data[VersionData.CORNER_WIDTHS] = [list(pair) for pair in found.corner_widths]
        if found.gutter_widths is not None:
            data[VersionData.GUTTER_WIDTHS] = list(found.gutter_widths)
        if found.residual is not None:
            data[VersionData.RESIDUAL] = found.residual
        if found.confidence is not None:
            data[VersionData.CONFIDENCE] = found.confidence

    def _compare(self, page: PageCheck, mode: ColorMode) -> tuple[Flattening | Unfound, Samples | None]:
        """Rank independent 2-D and line-based fits on the same source raster.

        :param page: The page, its parameters and its source lines.
        :type page: PageCheck
        :param mode: Interpolation mode for this raster.
        :type mode: ColorMode
        :returns: Winning field and verified raster, or a review reason and no raster.
        :rtype: tuple[Flattening | Unfound, Samples | None]
        """
        params, image, data, original = page.params, page.image, page.data, page.source
        rows = original.rows
        data[VersionData.DEWARP_CHOICE] = KEPT_SOURCE

        if len(rows) < MIN_CURVES:
            return Unfound(lines=len(rows), reason=ReviewReason.FEW_LINES), None

        # Standard deviation is the RMS distance from the least-squares horizontal line.
        # The median gives each row one vote. A tie preserves the original image.
        best = row_error(rows)
        scores = {KEPT_SOURCE: best}
        data[VersionData.DEWARP_RMS] = scores

        winner: tuple[Flattening | Unfound, Samples | None] = (
            Unfound(lines=len(rows), reason=ReviewReason.NOT_APPLIED),
            None,
        )

        edges = PageEdgesParams(
            gutter_percent=params.gutter_percent,
            auto_gutter=params.auto_gutter,
            independent_gutters=params.independent_gutters,
        )

        # The cubic text fit extrapolates each line across the whole sheet. Two
        # unrelated columns would give crossing control curves at the same height.
        choices = (TextLinesParams(), edges, params) if len(original.columns) == 1 else (edges, params)

        for choice in choices:
            # Reuse the exact samples that established the original RMS and line count.
            fit = self._search(choice, image, rows)
            if isinstance(fit, Unfound) or fit.field.bend() < params.min_bend:
                continue

            raster = fit.field.remap(image, mode)
            candidate = page.measure(raster, fit.field)
            score = original.score(candidate, fit.field, require_improvement=False)
            if not isinstance(score, ReviewReason):
                scores[choice.method.value] = score
                if score < best:
                    # Save the exact pixels that passed verification. Interpolating
                    # the winner again would repeat the full cubic remap.
                    winner, best = (fit, raster), score
                    data[VersionData.DEWARP_CHOICE] = choice.method.value

            del raster

        return winner

    def _search(
        self,
        params: TextLinesParams | PageEdgesParams | UvDocParams,
        image: Samples,
        rows: list[LineSample] | None = None,
    ) -> Flattening | Unfound:
        """Find how the page is bent by the method of the step.

        :param params: The parameters of the step, which name its method.
        :type params: TextLinesParams | PageEdgesParams | UvDocParams
        :param image: The samples of the page.
        :type image: Samples
        :param rows: Lines already measured on this image.
        :type rows: list[LineSample] | None
        :returns: What the method found, or why it found nothing.
        :rtype: Flattening | Unfound
        :raises ConflictError: If the method is ``uvdoc`` and the processor was not given a models directory.
        """
        match params:
            case TextLinesParams():
                return TextLinesMethod(image, min_lines=params.min_lines, max_residual=params.max_residual).find(
                    rows, separate_diagonals=params.separate_diagonals
                )
            case PageEdgesParams():
                return PageEdgesMethod(
                    image,
                    max_residual=params.max_residual,
                    independent=params.independent_gutters,
                    gutter_percent=None if params.auto_gutter else params.gutter_percent,
                ).find()
            case _:
                if self._uvdoc is None:
                    raise ConflictError(NOT_CONFIGURED)
                return UvDocMethod(image, self._uvdoc).find()

    @staticmethod
    def _record_mesh(data: dict[str, object], mesh: Mesh | None, scale: float) -> None:
        """Put the summary of the curves in the data, in the pixels of the full image, for the editor to start from.

        :param data: Data of the version being made, to which the summary is added.
        :type data: dict[str, object]
        :param mesh: The summary in the pixels of the image the step read, or None when there is none.
        :type mesh: Mesh | None
        :param scale: Size of the image the step read over the size of the full image.
        :type scale: float
        """
        if mesh is not None:
            data[VersionData.MESH] = mesh.scaled(1 / scale).to_data()

    @staticmethod
    def _unchanged(
        step_input: StepInput, color_mode: ColorMode, data: dict[str, object], reason: ReviewReason
    ) -> StepResult:
        """Give the result of a page that is left as it was, marked for review.

        :param step_input: The image of the page and the data of its input version.
        :type step_input: StepInput
        :param color_mode: Colour mode of the page.
        :type color_mode: ColorMode
        :param data: Data of the version being made.
        :type data: dict[str, object]
        :param reason: Why the page is left as it was.
        :type reason: ReviewReason
        :returns: One output holding the image of the input.
        :rtype: StepResult
        """
        review = settle_review(data, reason, step_input.input_data)
        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=color_mode, data=data, review=review)])
