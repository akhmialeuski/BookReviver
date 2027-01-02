"""Tests for TypesetPage with Typst: a page set from the text read on it, as an image, a PDF and its setting."""

import json
from typing import TYPE_CHECKING

import cv2
import numpy as np
import pymupdf
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Point, Rect, Regions, Zone, ZoneMode
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.text import PageText, ReadLine, ReadWord, WordDoubt
from bookreviver.domain.typesetting import PageSetting
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.cv_image import read_samples
from bookreviver.plugins.typesetting.faces import Typeface
from bookreviver.plugins.typesetting.page import TypesetPage
from bookreviver.plugins.typesetting.spelling import Spelling
from bookreviver.ports.processing import StepInput

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from bookreviver.ports.processing import StepOutput

WIDTH, HEIGHT = 600, 900
DPI: float = 150.0
PAPER: int = 255
LEFT_EDGE: int = 60
RIGHT_EDGE: int = 540
LINE_HEIGHT: int = 24
# Words of the old spelling, with letters a font of today may lack
TEXT: tuple[str, ...] = (
    'Въ лѣто отъ сотворенія міра семь тысячъ двѣсти восьмое',
    'ѳеатръ и сѵнодъ стояли надъ рѣкою, и за ними тянулся',
    'городъ.',
)
PICTURE: Rect = Rect(left=150, top=400, width=300, height=200)
# A heading alone in its block, whose old i the modern spelling writes with a letter about twice as wide
HEADING: tuple[str, str] = ('Исторія', 'Россіи')
HEADING_BOX: Rect = Rect(left=200, top=30, width=200, height=40)
MODERN_HEADING: tuple[str, str] = ('История', 'России')
# The zone Layout recorded round the picture, which reaches up over the light part the ink of the page leaves out
PICTURE_ZONE: Rect = Rect(left=150, top=300, width=300, height=300)


def _page(directory: Path, extra: Sequence[ReadLine] = ()) -> tuple[Path, Path]:
    """Write a page with a picture under three lines, and the text read on it.

    :param directory: Directory the files are written into.
    :type directory: Path
    :param extra: Lines read on the page besides the three, which the image leaves blank.
    :type extra: Sequence[ReadLine]
    :returns: The image and the text.
    :rtype: tuple[Path, Path]
    """
    image = np.full((HEIGHT, WIDTH), PAPER, dtype=np.uint8)
    lines = []

    for index, line in enumerate(TEXT):
        top = 100 + index * 40
        right = RIGHT_EDGE if index < len(TEXT) - 1 else 200
        box = Rect(left=LEFT_EDGE, top=top, width=right - LEFT_EDGE, height=LINE_HEIGHT)
        words = [ReadWord(text=word, confidence=1.0, doubt=WordDoubt.SURE) for word in line.split()]
        lines.append(ReadLine(block=0, box=box, words=words))
        image[top + 4 : top + LINE_HEIGHT - 4, LEFT_EDGE:right] = 0

    image[400:600, 150:450] = 0
    image_path = directory / 'page.png'
    cv2.imwrite(str(image_path), image)

    text_path = directory / 'text.json'
    text_path.write_text(json.dumps(PageText(lines=[*extra, *lines]).to_data()), encoding='utf-8')

    return image_path, text_path


def _run(
    directory: Path,
    *,
    scale: float = 1.0,
    extra: Sequence[ReadLine] = (),
    zones: Regions | None = None,
    **params: object,
) -> StepOutput:
    """Set the page of ``_page`` with the step.

    :param directory: Directory of the test.
    :type directory: Path
    :param scale: Ratio of the image read to the full image.
    :type scale: float
    :param extra: Lines read on the page besides the three.
    :type extra: Sequence[ReadLine]
    :param zones: The picture zones Layout recorded on the page in its full pixels, or None.
    :type zones: Regions | None
    :param params: Parameters of the step that differ from the defaults.
    :type params: object
    :returns: The output of the step.
    :rtype: StepOutput
    """
    image, text = _page(directory, extra)
    workdir = directory / 'work'
    workdir.mkdir()

    facts: dict[str, object] = {VersionData.DPI: DPI}
    if zones is not None:
        facts[VersionData.PICTURE_REGIONS] = zones.to_data()

    step = TypesetPage()
    step_input = StepInput(
        image=image,
        scale=scale,
        params=step.validate_params(params),
        input_data=facts,
        text=text,
        workdir=workdir,
    )

    return step.run(step_input).outputs[0]


class TestTypesetPage:
    """Tests for TypesetPage.run."""

    def test_a_page_is_set_as_an_image_a_pdf_and_its_setting(self, tmp_path: Path) -> None:
        """Set the page in the size of its paper, the text in a PDF of one page and the picture kept where it was.

        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        output = _run(tmp_path)

        assert output.image is not None
        assert output.document is not None
        assert output.setting is not None
        assert read_samples(output.image).shape[:2] == (HEIGHT, WIDTH)

        with pymupdf.open(output.document) as document:
            assert document.page_count == 1
            page = document[0]
            assert (page.rect.width, page.rect.height) == pytest.approx((WIDTH * 72 / DPI, HEIGHT * 72 / DPI))
            text = page.get_text()
        assert all(word in text for line in TEXT for word in line.split())

        setting = PageSetting.from_data(json.loads(output.setting.read_text(encoding='utf-8')))
        assert [line.text for line in setting.lines] == list(TEXT)
        assert setting.pictures == (PICTURE,)

        assert output.data[VersionData.SET_LINES] == len(TEXT)
        assert output.data[VersionData.KEPT_REGIONS] == 1

    def test_the_set_page_draws_the_picture_where_the_page_printed_it(self, tmp_path: Path) -> None:
        """Draw the picture cut from the page into its frame on the set page.

        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        output = _run(tmp_path)

        assert output.image is not None
        image = read_samples(output.image)
        assert float(image[420:580, 170:430].mean()) < 32
        assert float(image[700:, :].mean()) > 250

    def test_a_preview_sets_only_the_image(self, tmp_path: Path) -> None:
        """Write no document and no setting for a preview, which shows the image alone.

        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        output = _run(tmp_path, scale=0.5)

        assert output.document is None
        assert output.setting is None
        assert output.data[VersionData.SOURCE_WIDTH_PX] == WIDTH * 2

    def test_a_given_type_size_and_typeface_are_used(self, tmp_path: Path) -> None:
        """Set the lines in the typeface asked for, at the size given, when the page fits about that size.

        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        (tmp_path / 'first').mkdir()
        (tmp_path / 'second').mkdir()
        measured = _run(tmp_path / 'first')
        size = float(measured.data[VersionData.MEASURED_BODY_SIZE])

        output = _run(tmp_path / 'second', typeface=Typeface.PT_SERIF, type_size=round(size, 1))

        assert output.setting is not None
        setting = PageSetting.from_data(json.loads(output.setting.read_text(encoding='utf-8')))
        assert setting.family == 'PT Serif'
        assert setting.body_size == round(size, 1)

    def test_the_modern_spelling_is_set_and_bound(self, tmp_path: Path) -> None:
        """Set the text in the modern spelling, in the setting and in the text of the PDF of the page.

        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        output = _run(tmp_path, spelling=Spelling.MODERN)

        assert output.setting is not None
        assert output.document is not None

        setting = PageSetting.from_data(json.loads(output.setting.read_text(encoding='utf-8')))
        with pymupdf.open(output.document) as document:
            text = document[0].get_text()

        expect(setting.lines[0].text.endswith(' лето от сотворения мира семь тысяч двести восьмое'))
        expect(setting.lines[2].text == 'город.')
        expect('лето от сотворения' in text)
        assert_expectations()

    def test_a_heading_wider_in_the_modern_spelling_stays_on_one_line(self, tmp_path: Path) -> None:
        """Set a heading that fills its frame as printed smaller in the modern spelling, its words on one baseline.

        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        words = [ReadWord(text=word, confidence=1.0, doubt=WordDoubt.SURE) for word in HEADING]
        heading = ReadLine(block=1, box=HEADING_BOX, words=words)

        output = _run(tmp_path, spelling=Spelling.MODERN, extra=[heading])

        assert output.document is not None
        with pymupdf.open(output.document) as document:
            baselines = {word[4]: word[3] for word in document[0].get_text('words') if word[4] in MODERN_HEADING}
        assert set(baselines) == set(MODERN_HEADING)
        assert baselines[MODERN_HEADING[0]] == pytest.approx(baselines[MODERN_HEADING[1]])

    def test_a_picture_is_kept_as_far_as_the_zone_layout_recorded_round_it(self, tmp_path: Path) -> None:
        """Keep the whole zone of a picture that Layout recorded, the part the ink of the page leaves out too.

        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        left, top = PICTURE_ZONE.left, PICTURE_ZONE.top
        right, bottom = left + PICTURE_ZONE.width, top + PICTURE_ZONE.height
        corners = ((left, top), (right, top), (right, bottom), (left, bottom))
        zones = Regions(zones=(Zone(mode=ZoneMode.ADD, points=tuple(Point(x=x, y=y) for x, y in corners)),))

        output = _run(tmp_path, zones=zones)

        assert output.setting is not None
        setting = PageSetting.from_data(json.loads(output.setting.read_text(encoding='utf-8')))
        [picture] = setting.pictures
        assert (picture.left, picture.top) == (left, top)
        assert picture.top + picture.height >= bottom

    def test_a_page_without_text_is_refused(self, tmp_path: Path) -> None:
        """Refuse a page that keeps no text, which the Recognition stage has not read.

        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        image, _ = _page(tmp_path)
        step = TypesetPage()

        with pytest.raises(ConflictError, match='Recognition'):
            step.run(StepInput(image=image, params=step.validate_params({}), workdir=tmp_path))

    def test_lines_far_too_short_for_their_frames_mark_the_page(self, tmp_path: Path) -> None:
        """Mark the page for review when a justified line lacks so many words that its gaps would gape.

        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        image, text = _page(tmp_path)
        read = PageText.from_data(json.loads(text.read_text(encoding='utf-8')))
        lines = list(read.lines)
        lines[1] = ReadLine(block=0, box=lines[1].box, words=lines[1].words[:1] + lines[1].words[-1:])
        text.write_text(json.dumps(PageText(lines=lines).to_data()), encoding='utf-8')

        workdir = tmp_path / 'work'
        workdir.mkdir()
        step = TypesetPage()

        output = step.run(
            StepInput(
                image=image,
                params=step.validate_params({}),
                input_data={VersionData.DPI: DPI},
                text=text,
                workdir=workdir,
            )
        ).outputs[0]

        assert output.review is ReviewReason.LOOSE_LINES
