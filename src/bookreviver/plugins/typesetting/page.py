"""Setting a page anew in type, line for line, from the text a step of Recognition read on it.

``typesetting.page`` reads the text the input version keeps, the lines of the page with their frames, and sets each
line in its frame in the typeface and the spelling the step chooses, as printed or modern, as ``spelled`` spells it:
justified when the printer justified it, else flush left or
centred, as ``PageSetter`` works out. The page keeps the size of its paper, so a book set this way keeps its pages,
its lines, its line breaks and its page numbers, and the numbering of the paper book still names its pages.

The body type is one size for the book. A page measures the size its lines fit, and the book takes the median of
what its pages measured for the step whose ``type_size`` is 0, as ``TypesetBook`` works out. Every page is set in it,
and a block of lines in a type far from it, such as notes in smaller type or a preface in larger, keeps its own size,
as ``PageSetter`` sets it.

What the page prints apart from its lines is cut from the page and shown where it was, as ``leftover_regions`` finds
it: pictures, ornaments and rules, and any word the text lacks, which so stays on the set page as printed.

The step writes the set page as an image of the size of the page it read, which the stage compares with the page, as a
PDF of one page, which a book in PDF is bound from, and as the setting itself, which a book in EPUB is built from.
"""

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Annotated, override

import cv2
import numpy as np
from attrs import evolve
from pydantic import Field

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Regions
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.text import PageText
from bookreviver.domain.typesetting import POINTS_PER_INCH, PageSetting
from bookreviver.domain.versions import VersionData, physical_dpi
from bookreviver.plugins.kit.base import ModelProcessor, Params, labelled
from bookreviver.plugins.kit.cv_image import (
    COLOR_PLANES,
    color_mode_of,
    image_data,
    read_samples,
    settle_review,
    source_size_data,
    write_png,
)
from bookreviver.plugins.typesetting.faces import DEFAULT_TYPEFACE, FACES, Typeface
from bookreviver.plugins.typesetting.lines import PageSetter
from bookreviver.plugins.typesetting.page_book import MAX_TYPE_SIZE, TYPE_SIZE, TypesetBook
from bookreviver.plugins.typesetting.pictures import cut, leftover_regions
from bookreviver.plugins.typesetting.spelling import DEFAULT_SPELLING, Spelling, spelled
from bookreviver.plugins.typesetting.typst_page import PDF_FORMAT, PNG_FORMAT, TypstPage
from bookreviver.ports.processing import FULL_SCALE, StepOutput, StepResult

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.domain.geometry import Rect
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.plugins.typesetting.lines import SetLines
    from bookreviver.ports.processing import StepInput

KEY: str = 'typesetting.page'
NO_IMAGE: str = '{key} needs the image of the page.'
NO_TEXT: str = 'The page has no text to set. Run the Recognition stage on it first.'
# The size the book leaves to the median of its pages
BOOK_TYPE_SIZE: float = 0.0
# The body type of a page without a line of a few words in a book that has not measured one either, in points
FALLBACK_BODY_SIZE: float = 10.0
# The resolution of a page that records none, which only sets the size of its paper
ASSUMED_DPI: float = 300.0
IMAGE_FILE: str = 'set.png'
DOCUMENT_FILE: str = 'set.pdf'
SETTING_FILE: str = 'setting.json'
PICTURE_FILE: str = 'picture-{index}.png'


class TypesetParams(Params):
    """The typeface, the body type and whether the page shows what it prints apart from its lines.

    :ivar typeface: The typeface the lines are set in.
    :ivar type_size: Size of the body type in points, or 0 for the size the lines of the book fit.
    :ivar spelling: The spelling the text is set in.
    :ivar pictures: Whether the set page shows what the page prints apart from its lines, as it is printed.
    """

    typeface: Annotated[Typeface, labelled(Typeface)] = Field(
        default=DEFAULT_TYPEFACE,
        title='Typeface',
        description='Old Standard follows the faces of Russian books of the 19th century. Both have the old letters.',
    )
    type_size: float = Field(
        default=BOOK_TYPE_SIZE,
        ge=BOOK_TYPE_SIZE,
        le=MAX_TYPE_SIZE,
        allow_inf_nan=False,
        title='Body type, pt',
        description='Zero takes the size the lines of the book fit. Notes and headings far from it keep their own.',
    )
    spelling: Annotated[Spelling, labelled(Spelling)] = Field(
        default=DEFAULT_SPELLING,
        title='Spelling',
        description='Modern Russian sets the text as the reform of 1918 spells it, without the letters it took out of '
        'the alphabet and without the hard sign that ends a word.',
    )
    pictures: bool = Field(
        default=True,
        title='Keep pictures',
        description='Show pictures, ornaments, rules and any word not read as they are printed on the page.',
    )


class TypesetPage(ModelProcessor):
    """Sets the text of a page anew in type, line for line."""

    params_model = TypesetParams
    book_step = TypesetBook(KEY)
    spec = ProcessorSpec(
        key=KEY,
        version='2',
        title='Set the page',
        summary='Sets the text read on the page anew in type, line for line',
        stage=Stage.TYPESETTING,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
        parameters=TypesetParams.model_json_schema(),
        book_fields=(TYPE_SIZE,),
    )

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Set the page and write it as an image, as a PDF of one page and as its setting.

        A preview writes the image alone.

        :param step_input: The page, the text it keeps and the parameters.
        :type step_input: StepInput
        :returns: One output with the set page, its document and its setting.
        :rtype: StepResult
        :raises ConflictError: If the page has no image or no text, or Typst fails.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))
        if step_input.text is None:
            raise ConflictError(NO_TEXT)
        return StepResult(outputs=[PageTypesetting(step_input, step_input.image, step_input.text).output()])

    @staticmethod
    def body(measured: float | None, given: float) -> float:
        """Choose the body type of a page from what it measured and what the step or the book gives.

        :param measured: The size the lines of the page fit, or None without a line of a few words.
        :type measured: float | None
        :param given: The size the step or the book gives, or 0 when neither has one.
        :type given: float
        :returns: The size of the body type of the page, in points.
        :rtype: float
        """
        if given <= BOOK_TYPE_SIZE:
            return measured or FALLBACK_BODY_SIZE
        return given


class PageTypesetting:
    """One page being set: the page read, its lines, its resolution and the typesetter of its typeface.

    :ivar step_input: What the step reads.
    :ivar params: The parameters of the step.
    :ivar image: The samples of the page, gray or in colour.
    :ivar gray: The page in gray samples.
    :ivar lines: The lines of the text as read, their frames in the pixels of the image read.
    :ivar dpi: Pixels of the image read in an inch of the paper.
    :ivar typst: The typesetter of the page.
    """

    def __init__(self, step_input: StepInput, image: Path, text: Path) -> None:
        """Read the page, its text and its resolution.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :param image: The image of the page.
        :type image: Path
        :param text: The text read on the page.
        :type text: Path
        """
        self.step_input = step_input
        self.params = TypesetParams.model_validate(step_input.params)
        scale = step_input.scale
        read = PageText.from_data(json.loads(text.read_text(encoding='utf-8')))
        self.lines = [evolve(line, box=line.box.scaled(scale)) for line in read.lines]

        self.image = read_samples(image)
        self.gray = (
            np.asarray(cv2.cvtColor(self.image, cv2.COLOR_BGR2GRAY), dtype=np.uint8)
            if self.image.ndim == COLOR_PLANES
            else self.image
        )

        self.dpi = (physical_dpi(step_input.input_data.get(VersionData.DPI)) or ASSUMED_DPI) * scale
        self.typst = TypstPage(step_input.workdir)

    def output(self) -> StepOutput:
        """Set the page and write its files.

        :returns: The set page as an image, with its document and its setting on a full run.
        :rtype: StepOutput
        :raises ConflictError: If Typst fails.
        """
        facts = self.step_input.input_data
        setting, set_lines, measured = self._set()

        names = [PICTURE_FILE.format(index=index) for index in range(len(setting.pictures))]
        image_path = self.step_input.workdir / IMAGE_FILE
        made = self._drawn(setting, names, image_path)
        document, setting_path = self._kept(setting, names)

        mode = color_mode_of(made, {})
        data = image_data(made, facts, mode)
        data.update(source_size_data(made, self.step_input.scale))

        data[VersionData.BODY_SIZE] = setting.body_size
        data[VersionData.MEASURED_BODY_SIZE] = measured or 0.0
        data[VersionData.SET_LINES] = len(setting.lines)
        data[VersionData.KEPT_REGIONS] = len(setting.pictures)

        review = settle_review(data, ReviewReason.LOOSE_LINES if set_lines.loose else None, facts)
        return StepOutput(
            image=image_path, color_mode=mode, data=data, review=review, setting=setting_path, document=document
        )

    def _set(self) -> tuple[PageSetting, SetLines, float | None]:
        """Set the lines of the page in the typeface and the spelling of the step and cut out its pictures.

        The size of each line is worked out from the text as printed, which filled the frames of the lines on the
        page, so the body type of the book is the same in either spelling, and the line takes its text in the spelling
        of the step once it is set, no larger than that text fits in its frame.

        :returns: The setting of the page, its lines as set and the body type the page measured.
        :rtype: tuple[PageSetting, SetLines, float | None]
        :raises ConflictError: If Typst fails.
        """
        face = FACES[self.params.typeface]
        printed = [line.text for line in self.lines]
        printed_widths = self.typst.widths(face.family, printed)
        setter = PageSetter(self.lines, widths=printed_widths, points_per_pixel=POINTS_PER_INCH / self.dpi)

        measured = setter.body_size()
        body = TypesetPage.body(measured, self.params.type_size)
        texts = [line.text for line in spelled(self.lines, self.params.spelling)]
        widths = printed_widths if texts == printed else self.typst.widths(face.family, texts)
        set_lines = setter.respelled(setter.set(body), texts, widths)

        height, width = self.gray.shape[:2]
        setting = PageSetting(
            width_px=width,
            height_px=height,
            dpi=self.dpi,
            family=face.family,
            font_file=face.file,
            body_size=body,
            lines=set_lines.lines,
            pictures=tuple(self._pictures()),
        )

        return setting, set_lines, measured

    def _kept(self, setting: PageSetting, pictures: list[str]) -> tuple[Path | None, Path | None]:
        """Write the page as a PDF of one page and its setting as JSON, which only a full run keeps.

        :param setting: The page as set.
        :type setting: PageSetting
        :param pictures: Names of the files of its pictures.
        :type pictures: list[str]
        :returns: The document and the setting, or two None for a preview.
        :rtype: tuple[Path | None, Path | None]
        :raises ConflictError: If Typst fails.
        """
        if self.step_input.scale != FULL_SCALE:
            return None, None
        document = self.step_input.workdir / DOCUMENT_FILE
        document.write_bytes(self.typst.render(setting, pictures, image_format=PDF_FORMAT, ppi=self.dpi))
        setting_path = self.step_input.workdir / SETTING_FILE
        setting_path.write_text(json.dumps(setting.to_data(), ensure_ascii=False), encoding='utf-8')
        return document, setting_path

    def _pictures(self) -> list[Rect]:
        """Cut what the page prints apart from its lines into files of the work directory, numbered in order.

        :returns: The frames of the regions cut out.
        :rtype: list[Rect]
        """
        if not self.params.pictures:
            return []

        boxes = [line.box for line in self.lines]
        stored = self.step_input.input_data.get(VersionData.PICTURE_REGIONS)
        zones = Regions.from_data(stored).scaled(self.step_input.scale) if isinstance(stored, Mapping) else None
        regions = leftover_regions(self.gray, boxes, zones)

        for index, region in enumerate(regions):
            write_png(cut(self.image, region, boxes), self.step_input.workdir / PICTURE_FILE.format(index=index))
        return regions

    def _drawn(self, setting: PageSetting, pictures: list[str], path: Path) -> Samples:
        """Draw the set page into a file at the size of the image it was set from, gray when the page was gray.

        :param setting: The page as set.
        :type setting: PageSetting
        :param pictures: Names of the files of its pictures.
        :type pictures: list[str]
        :param path: The file the image is written to.
        :type path: Path
        :returns: The samples of the set page.
        :rtype: Samples
        :raises ConflictError: If Typst fails.
        """
        path.write_bytes(self.typst.render(setting, pictures, image_format=PNG_FORMAT, ppi=setting.dpi))
        drawn = read_samples(path)

        if self.image.ndim != COLOR_PLANES and drawn.ndim == COLOR_PLANES:
            drawn = np.asarray(cv2.cvtColor(drawn, cv2.COLOR_BGR2GRAY), dtype=np.uint8)
        size = (setting.width_px, setting.height_px)
        if drawn.shape[:2] != size[::-1]:
            drawn = np.asarray(cv2.resize(drawn, size, interpolation=cv2.INTER_AREA), dtype=np.uint8)

        write_png(drawn, path, facts=self.step_input.input_data)
        return drawn
