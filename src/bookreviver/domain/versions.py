"""Page versions, the results of steps on pages: their inputs, state and data, and the user's mark."""

import hashlib
import json
import math
import re
from typing import TYPE_CHECKING, Any, Self

from attrs import field, frozen, validators

from bookreviver.domain.geometry import Transform
from bookreviver.domain.ids import PageVersionId
from bookreviver.domain.images import Renditions
from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

    from bookreviver.domain.ids import PageId, StepId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.sides import PageSide
    from bookreviver.domain.stages import ReviewReason, Stage


class VersionData(LabeledStrEnum):
    """Keys of the data of a version: the size of its image, what its step found, and why it failed."""

    WIDTH_PX = 'width_px', 'Width of the image in pixels'
    HEIGHT_PX = 'height_px', 'Height of the image in pixels'
    DPI = 'dpi', 'Resolution of the image in dots per inch'
    ERROR = 'error', 'Why the version could not be made'
    ANGLE = 'angle', 'Angle a page was turned by, in degrees'
    CONFIDENCE = 'confidence', 'How sure the step is of what it found, from 0 to 1'
    SKIPPED = 'skipped', 'Whether the step left the image as it was'
    # The value is the key that versions stored while a step had a condition, which a leaf is skipped by now
    SKIPPED_LEAF = (
        'skipped_by_condition',
        'Whether the page is a leaf the program drew, which the step passed unchanged',
    )
    OVERLAP_PX = 'overlap_px', 'Width in pixels a half of a spread reaches over the cut'
    CUT_X = 'cut_x', 'Place of the cut in the scan, as the distance in pixels from its left edge'
    CUT_TOP_X = 'cut_top_x', 'Place of the cut at the top row of the scan, in pixels from its left edge'
    CUT_BOTTOM_X = 'cut_bottom_x', 'Place of the cut at the bottom row of the scan, in pixels from its left edge'
    PAGES = 'pages', 'Number of pages the scan was split into, one or two'
    SOURCE_WIDTH_PX = 'source_width_px', 'Width in pixels of the full image the edit of the step is drawn on'
    SOURCE_HEIGHT_PX = (
        'source_height_px',
        'Height in pixels of the full image the edit of the step is drawn on',
    )
    LINE_HEIGHT_PX = 'line_height_px', 'Median distance between the lines of text, in the pixels of the full image'
    QUAD = 'quad', 'Corners of the sheet the step found in its input, in the pixels of the full image'
    FRAME = 'frame', 'Frame of the content the step found in its input, in the pixels of the full image'
    CUT_EDGES = 'cut_edges', 'Sides of the sheet that lie on the edge of the scan, where the paper was cut'
    REVIEW = 'review', 'Reason an earlier step of the recipe marked the page for a second look'
    LINES = 'lines', 'Number of lines of text or edges of the sheet a dewarping followed'
    DEWARP_CHOICE = 'dewarp_choice', 'Method with the smallest verified horizontal line error'
    GRID_ERRORS = 'grid_errors', 'Matched table cells and mean rectangularity errors before and after UVDoc'
    DEWARP_COLUMN_LINES = 'dewarp_column_lines', 'Source line counts by detected body column'
    DEWARP_RMS = 'dewarp_rms', 'Median row RMS for the same matched source lines across candidates'
    CORNER_WIDTHS = 'corner_widths', 'Curl widths in percent, left and right for top then bottom'
    GUTTER_WIDTHS = 'gutter_widths', 'Fitted curl widths in percent of the paper, top then bottom'
    BEND = 'bend', 'How far the lines of the page were bent, in pixels for each thousand of its width'
    RESIDUAL = 'residual', 'How far the lines still deviate from straight after dewarping, in pixels per thousand'
    MESH = 'mesh', 'The nodes of the curves a dewarping followed, in the pixels of the full image, for its editor'
    SCAN_FRAME = 'scan_frame', 'Raster occupied by source pixels after placement, excluding generated padding'
    CONTENT_FRAME = 'content_frame', 'Frame of the content in the pixels of the image of this version'
    METHOD = 'method', 'Method that parted the ink from the paper'
    MODE = 'mode', 'What the page was made into'
    SMOOTHING_CHECK = 'smoothing_check', 'Tesseract evidence before and after edge smoothing'
    INK_RECONSTRUCTION = 'ink_reconstruction', 'Dark marker threshold and excluded components before print recovery'
    RECOVERED_BLOCKS = 'recovered_blocks', 'Layout indices restored after suppression erased all their ink'
    THRESHOLD = 'threshold', 'Threshold of the page when the method has one for the whole page'
    BLOCKS = 'layout_blocks', 'Typed page blocks in reading order, in full page coordinates'
    NUMBER_READS = 'page_number_reads', 'Numbers read at the head and the foot of a page, in full page coordinates'
    PAPER_SAMPLE = 'paper_sample', 'Median paper colour of a page in RGB'
    PICTURE_GRID = 'picture_grid', 'Sampling grid for picture masks enlarged after selection'
    PICTURE_REGIONS = 'picture_regions', 'Ordered picture polygons in full output pixels, including manual edits'
    ZONES = 'zones', 'Picture zones of the page in the pixels of the full image the step read'
    SPECKS = 'specks', 'Number of specks the step removed'
    CONTENT_TYPE = 'content_type', 'What the page shows: text, a colour picture or a black-and-white one'
    PICTURE_SHARE = 'picture_share', 'Share of the page that pictures cover, from 0 to 1'
    NOTE_MIN_SCALE = 'note_min_scale', 'Minimum retained scale of a page with separated peripheral print'
    BODY_HEIGHT_PX = (
        'body_height_px',
        'Book sizing height in full input pixels without detached notes and running heads',
    )
    CONTENT_BOX = 'content_box', 'Content box the step placed on the page, in the pixels of the full image it read'
    DPI_CORRECTED = 'dpi_corrected', 'Scan resolution calibrated manually before type matching'
    SCAN_DPI = 'scan_dpi', 'Input DPI before placement, zero if unknown'
    REFERENCE_HEIGHT = 'reference_height', 'Median height of the reference character'
    REFERENCE_COUNT = 'reference_count', 'Occurrences of the reference characters'
    REFERENCE_LINES = 'reference_lines', 'Distinct OCR lines containing accepted reference symbols'
    REFERENCE_GLYPHS = 'reference_glyphs', 'Median height and count by accepted character'
    MATCH_TYPE = 'match_type', 'Use the reference character even for an inconsistent scan resolution'
    GLYPH_HEIGHT = 'glyph_height', 'Median body glyph height in input pixels'
    BLOCK_SCALE = 'block_scale', 'Factor the step scaled the content box by when it placed it on the page'
    TYPE_SCALE = 'type_scale', 'Factor Text size chose for the type of the page, which Margins applies'
    TYPE_DPI = 'type_dpi', 'Resolution of the page once its type is scaled by the factor of Text size, zero if unknown'
    BODY_TYPE = 'body_type', 'Whether Text size brought the type of the page to the body type of the book'
    MARGIN_BOX = 'margin_box', 'Content box grown by the margins of the page, in the pixels of the full image read'
    SHEET_BOX = (
        'sheet_box',
        'Page of the book as the step made it, round the content box, in the pixels of the full image read',
    )
    SHEET_ANCHORS = (
        'sheet_anchors',
        'Where the alignment laid the content box in the room the margins leave, across then down: start, center, end',
    )
    MARGIN_PARAMS = (
        'margin_params',
        'Names of the parameters that hold the margin of each side of the page, which the side of the book decides',
    )
    MARGIN_PIXELS_PER_MM = (
        'margin_pixels_per_mm',
        'Pixels of the full image the step read in a millimetre of the margins of the page',
    )
    READ_LINES = 'read_lines', 'Number of lines of the text the version keeps, which Recognition read'
    DOUBTFUL_WORDS = 'doubtful_words', 'Number of words of the page the step of Recognition read with doubt'
    LIKELY_WRONG_WORDS = 'likely_wrong_words', 'Number of words of the page the step of Recognition likely misread'
    LEFT_OUT_WORDS = 'left_out_words', 'Number of words Tesseract found on the page that the model of the step left out'
    MODEL_TOKENS = 'model_tokens', 'Tokens the model of the step read and wrote for the page, which its provider bills'
    SUGGESTED_LINES = 'suggested_lines', 'Number of lines of the page a model of Proofreading suggests another text for'
    MODERNISED_WORDS = (
        'modernised_words',
        'Number of words a model of Proofreading wrote in the modern spelling, which its suggestions left as read',
    )
    UNLIKE_ANSWERS = 'unlike_answers', 'Number of lines a model of Proofreading answered with a text too unlike them'
    CHECKED_LINES = 'checked_lines', 'Number of lines of the page a person corrected or confirmed in Proofreading'
    UNCHECKED_LINES = 'unchecked_lines', 'Number of lines a person has still to check, doubted or with a suggestion'
    STALE_CORRECTIONS = 'stale_corrections', 'Number of corrections by hand that no line of the page reads as any more'
    BODY_SIZE = 'body_size', 'Size of the body type the page is set in, in points'
    MEASURED_BODY_SIZE = (
        'measured_body_size',
        'Size of the body type the lines of the page fit, in points, zero for a page without a line of a few words',
    )
    SET_LINES = 'set_lines', 'Number of lines a step of Typesetting set in type, whose setting the version keeps'
    KEPT_REGIONS = 'kept_regions', 'Number of regions the set page shows as they are printed, such as pictures'


class VersionState(LabeledStrEnum):
    """Lifecycle of a page version, from its creation to its result."""

    PENDING = 'pending', 'Pending'
    RUNNING = 'running', 'Running'
    READY = 'ready', 'Ready'
    FAILED = 'failed', 'Failed'


class VersionScale(LabeledStrEnum):
    """The size of the image a step ran on, which tells a full run from a preview of its parameters."""

    FULL = 'full', 'Full image'
    PREVIEW = 'preview', 'Preview image'


class ResultMark(LabeledStrEnum):
    """What the user judged of a result, a page version, which a result without a judgement does not have."""

    GOOD = 'good', 'Good'
    BAD = 'bad', 'Bad'


class VersionOrigin(LabeledStrEnum):
    """How a result, a page version, came about, which a version tells from the inputs it was made from."""

    AUTO = 'auto', 'Made by the step'
    HAND = 'hand', 'Set by hand'


@frozen(kw_only=True)
class ProcessorRef:
    """The processor that made a page version, by key and version.

    :ivar key: Key of the processor, such as ``geometry.deskew``, which also names its storage directory.
    :ivar version: Version of the processor, such as ``1.2``; a new version computes new page versions.
    """

    key: str = field(validator=validators.min_len(1))
    version: str = field(validator=validators.min_len(1))


def physical_dpi(value: object) -> float | None:
    """Read a usable resolution without treating a boolean flag as one dot per inch.

    :param value: Untrusted scan metadata.
    :type value: object
    :returns: Positive finite resolution or None if the scale is unknown.
    :rtype: float | None
    """
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    return float(value) if math.isfinite(value) else None


@frozen(kw_only=True)
class PageSize:
    """The size of a page image in pixels and the resolution it was made at, as a base version records them.

    The median of these over the pages of a book gives the size of a generated blank leaf, so the leaf stands level
    with its neighbours in a spread.

    :ivar width_px: Width of the image in pixels.
    :ivar height_px: Height of the image in pixels.
    :ivar dpi: Resolution in dots per inch, or None when the page has none recorded.
    """

    width_px: int = field(validator=validators.gt(0))
    height_px: int = field(validator=validators.gt(0))
    dpi: float | None = field(default=None, validator=validators.optional(validators.gt(0)))

    @classmethod
    def from_data(cls, data: MetadataMap) -> Self | None:
        """Read the size a base version recorded in its data.

        :param data: Data of a page version.
        :type data: MetadataMap
        :returns: The size, or None when the data holds no usable width and height.
        :rtype: Self | None
        """
        width, height, dpi = (data.get(key) for key in (VersionData.WIDTH_PX, VersionData.HEIGHT_PX, VersionData.DPI))
        if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
            return None
        return cls(width_px=width, height_px=height, dpi=physical_dpi(dpi))

    def as_data(self) -> dict[str, Any]:
        """Return the size as the data of a base version, which leaves out an unknown resolution.

        :returns: The width and height, and the resolution when it is known.
        :rtype: dict[str, Any]
        """
        data: dict[str, Any] = {VersionData.WIDTH_PX: self.width_px, VersionData.HEIGHT_PX: self.height_px}
        if self.dpi is not None:
            data[VersionData.DPI] = self.dpi
        return data


@frozen(kw_only=True)
class VersionFilter:
    """Which versions of a page a listing returns.

    :ivar stage: Stage whose versions are listed, or None for every stage.
    :ivar scale: Scale of the runs listed, or None for both full runs and previews.
    :ivar step_id: Step of a recipe of the stage whose versions are listed, or None for the versions of every step. A
                   step belongs to a stage, so it comes with one.
    :ivar mark: Mark the versions carry, or None for every version, whether marked or not.
    :ivar processor_key: Processor of the present type of the step, or None for the versions of every processor. A step
                         keeps its identifier when its type is replaced, so the results of its earlier types are told
                         apart by their processor.
    """

    stage: Stage | None = None
    scale: VersionScale | None = None
    step_id: StepId | None = None
    mark: ResultMark | None = None
    processor_key: str | None = None


@frozen(kw_only=True)
class ResultNote:
    """What the user notes on a result: a mark and a comment, which are set and replaced together.

    :ivar mark: Good or bad, or None for a result without a mark.
    :ivar comment: The comment, one line or several, or empty for none.
    """

    mark: ResultMark | None = None
    comment: str = ''


@frozen(kw_only=True)
class CollectionReport:
    """What a collection would delete from a book if it ran now, which the book's owner reads before starting it.

    :ivar versions: Number of versions the collection would delete, with their rows and the log of their marks.
    :ivar size_bytes: Size of the files of those versions, which the collection would free.
    """

    versions: int = field(validator=validators.ge(0))
    size_bytes: int = field(validator=validators.ge(0))


# The length of a page version identifier: a hash cut to 16 hexadecimal digits
VERSION_ID_LENGTH: int = 16
VERSION_ID_PATTERN: str = rf'[0-9a-f]{{{VERSION_ID_LENGTH}}}'


@frozen(kw_only=True)
class VersionInputs:
    """Everything the result of one step on one page depends on, which the identifier of the version hashes.

    Equal inputs give equal results, so a repeated step finds the files of its earlier result, and an input that changes
    the image must change the identifier or the cache would return another result. What does not change the image, such
    as the time of the run or the recipe a step came from, is not an input, so one step with the same parameters in two
    recipes is one version.

    :ivar page_id: Page the step runs on. It is hashed because a base version has no input version, and two blank
                   leaves of one size would share an identifier without it.
    :ivar processor: Key and version of the processor running the step.
    :ivar params: Parameters of the step after validation, which must be JSON-compatible.
    :ivar input_id: Version the step reads, or None for a base version.
    :ivar edit_hash: Hash of the manual edit the step reads, or empty for none.
    :ivar scale: Whether the step runs on the full image or on the preview.
    :ivar side: Side of the book the page lies on, for a step that reads it, or None for a step that does not.
    :ivar skipped: Whether the page is a leaf the program drew and passes the step unchanged. Such a version
                   holds the image of its input whatever the parameters and the edit of the step are, so it has none.
    """

    page_id: PageId
    processor: ProcessorRef
    params: MetadataMap = field(factory=dict)
    input_id: PageVersionId | None = None
    edit_hash: str = ''
    scale: VersionScale = VersionScale.FULL
    side: PageSide | None = None
    skipped: bool = False

    def identify(self) -> PageVersionId:
        """Return the identifier of the version these inputs produce, a hash of all of them.

        The edit, the scale, the side and the skip join the hash only when they are not the empty edit, the full scale,
        no side and a page that is processed, so a full run without an edit hashes what it hashed before they existed,
        and the identifiers already stored stay the ones a repeated run finds.

        :returns: The SHA-256 of the inputs in canonical JSON, cut to 16 lower-case hexadecimal digits.
        :rtype: PageVersionId
        """
        produced_by = [str(self.page_id), self.processor.key, self.processor.version, self.params, self.input_id]

        if self.edit_hash:
            produced_by.append({'edit': self.edit_hash})
        if self.scale is not VersionScale.FULL:
            produced_by.append({'scale': self.scale.value})
        if self.side is not None:
            produced_by.append({'side': self.side.value})
        if self.skipped:
            produced_by.append({'skipped': True})

        digest = hashlib.sha256(json.dumps(produced_by, sort_keys=True, separators=(',', ':')).encode())
        return PageVersionId(digest.hexdigest()[:VERSION_ID_LENGTH])

    def made_but_for(self, version: PageVersion, fields: Collection[str]) -> bool:
        """Tell whether a version is the work of these inputs with other values of some fields of the parameters.

        A version records no side, so the inputs of a step that reads the side, and of a page that passes the step,
        match none.

        :param version: A version of the page.
        :type version: PageVersion
        :param fields: Names of the fields of the parameters that may differ.
        :type fields: Collection[str]
        :returns: Whether the version read the same input, edit and scale with the same processor and the same other
                  parameters.
        :rtype: bool
        """
        if self.side is not None or self.skipped:
            return False

        def rest(params: MetadataMap) -> dict[str, object]:
            """Leave out the fields that may differ.

            :param params: Parameters of a step.
            :type params: MetadataMap
            :returns: The other parameters.
            :rtype: dict[str, object]
            """
            return {name: value for name, value in params.items() if name not in fields}

        return (
            version.page_id == self.page_id
            and version.processor == self.processor
            and version.input_id == self.input_id
            and version.edit_hash == self.edit_hash
            and version.scale is self.scale
            and rest(version.params) == rest(self.params)
        )


@frozen(kw_only=True)
class PageVersion:
    """The result of one processing step on one page of the book, never changed once ready.

    A version is identified by the hash of its ``VersionInputs``, so equal work gets the same identifier and its cached
    result. The first version of a page, its base version,
    has no input version: its input is a scan or, for a blank leaf, nothing.

    :ivar id: Identifier of the version, the hash of what produced it.
    :ivar page_id: Page of the book the version belongs to.
    :ivar stage: Stage of the step.
    :ivar processor: Key and version of the processor that ran the step.
    :ivar step_id: Step of a recipe whose run last made the version or found it made, or None for a base version, which
                   no step makes, and for a version made before the step was kept. Like the mark, it is no input of
                   the step and does not change the identifier, so equal work of two steps is one version, which
                   belongs to the step that made or found it last.
    :ivar input_id: Version the step read, or None for a base version.
    :ivar params: Parameters of the step, following the processor's JSON Schema.
    :ivar transform: Transform of coordinates from the input to this version.
    :ivar data: Data the step found, such as an angle, a frame or a confidence.
    :ivar review: Why the page is to be looked at again though the step finished, as the processor reported it, or None
                  when the step was sure of its result.
    :ivar renditions: State of the version's image files, or None for a step without an image.
    :ivar state: Where the version is in its lifecycle.
    :ivar scale: Whether the step ran on the full image or on the preview, which only the preview of a parameter shows.
    :ivar edit_hash: Hash of the manual edit the step read, or empty for a step without one.
    :ivar tiles_ready: Whether the IIIF tile pyramid of the version is cut, which is done for the current version of a
                       stage and for any other version on request.
    :ivar created_at: When the version was created.
    :ivar mark: What the user judged of the result, or None while it is not judged. The mark and the comment are the
                user's notes on the result, not an input of the step, so neither changes the identifier.
    :ivar comment: What the user wrote about the result, or empty.
    :ivar book: The fields of the parameters the book gave a step that reads it, when a run last made the version or
                found it made, by name with their values, and none when the book gave it nothing. A field of ``params``
                that is not among them was given by the recipe, the page or a part of the book. Like the mark, it is
                no input of the step and does not change the identifier: a size the recipe gives in full and the same
                size given by the book make one version. None for a version of a step that does not read the book, for
                one made before the book was asked, and for one made before this was kept.
    """

    id: PageVersionId
    page_id: PageId
    stage: Stage
    processor: ProcessorRef
    step_id: StepId | None = None
    input_id: PageVersionId | None = None
    params: MetadataMap = field(factory=dict)
    transform: Transform = field(factory=Transform)
    data: MetadataMap = field(factory=dict)
    review: ReviewReason | None = None
    renditions: Renditions | None = field(factory=Renditions)
    state: VersionState = VersionState.PENDING
    scale: VersionScale = VersionScale.FULL
    edit_hash: str = ''
    tiles_ready: bool = False
    created_at: datetime
    mark: ResultMark | None = None
    comment: str = ''
    book: MetadataMap | None = None

    @property
    def origin(self) -> VersionOrigin:
        """How the result came about: set by hand when the step read a manual edit, else made by the step itself."""
        return VersionOrigin.HAND if self.edit_hash else VersionOrigin.AUTO

    @property
    def open_review(self) -> ReviewReason | None:
        """Why the page still asks for a look: the review of the step, unless the user marked the result good."""
        return None if self.mark is ResultMark.GOOD else self.review

    @property
    def has_image(self) -> bool:
        """Whether the version has an image and its files are ready, which makes it something a stage can read."""
        return self.renditions is not None and self.renditions.ready

    def __attrs_post_init__(self) -> None:
        """Check the identifier and the renditions, which place the version's files in storage.

        :raises ValueError: If the identifier is not 16 lower-case hexadecimal digits, or the renditions are past their
                            first version, since a version is written once into the directory of its identifier.
        """
        if not re.fullmatch(VERSION_ID_PATTERN, self.id):
            err_msg = f'A page version id is 16 lower-case hexadecimal digits, not {self.id!r}.'
            raise ValueError(err_msg)
        if self.renditions is not None and self.renditions.version != Renditions.FIRST_VERSION:
            err_msg = 'The renditions of a page version are written once and stay at their first version.'
            raise ValueError(err_msg)
