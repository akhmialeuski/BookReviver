"""Setting a page with Typst, which measures the lines in the typeface and makes the page as a PDF and as an image.

Typst lays out text with the shaping, the kerning and the justification of a typesetting system, and embeds the subset
of the font a page uses. One template, ``page.typ``, sets every page from the setting the plugin worked out, given as
JSON, and also measures the width of each line in the typeface, which the plugin needs to choose the sizes. Only the
fonts of the plugin are read, never those of the machine, so a page sets the same wherever it runs.
"""

import json
from importlib.resources import files
from typing import TYPE_CHECKING, Final, Literal

import typst

from bookreviver.domain.errors import ConflictError
from bookreviver.plugins.typesetting.faces import FONTS_DIR

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from bookreviver.domain.typesetting import PageSetting

type PageFormat = Literal['pdf', 'png']

TEMPLATE: Final = files(__package__).joinpath('page.typ').read_bytes()
# Typst reads the files of a page from the directory of its template, so the template is written beside the pictures
TEMPLATE_FILE: str = 'page.typ'
# The inputs of the template: the setting, and the flag that asks for the widths of the lines instead of the page
SETTING_INPUT: str = 'setting'
MEASURE_INPUT: str = 'measure'
# The label of the widths the template measures
WIDTH_LABEL: str = '<width>'
# Lines are measured at this size and the width scaled down to one point, which keeps the rounding of the layout small
MEASURE_SIZE: float = 100.0
PDF_FORMAT: PageFormat = 'pdf'
PNG_FORMAT: PageFormat = 'png'
UNSET: str = 'Typst could not set the page: {error}'


class TypstPage:
    """Sets one page of a book with Typst.

    :ivar workdir: Directory the pictures of the page are cut into, which is the root of the files the page reads.
    :ivar template: The template of the page in that directory.
    """

    def __init__(self, workdir: Path) -> None:
        """Write the template into the directory of the page, whose pictures it reads.

        :param workdir: Directory holding the pictures of the page.
        :type workdir: Path
        """
        self.workdir = workdir
        self.template = workdir / TEMPLATE_FILE
        self.template.write_bytes(TEMPLATE)

    def widths(self, family: str, texts: Sequence[str]) -> list[float]:
        """Measure the width of each line set in a typeface at one point.

        :param family: Name of the family of the typeface.
        :type family: str
        :param texts: The lines.
        :type texts: Sequence[str]
        :returns: The width of each line in points, in the order of the lines.
        :rtype: list[float]
        :raises ConflictError: If Typst fails.
        """
        if not texts:
            return []

        setting = {
            'family': family,
            'width': MEASURE_SIZE,
            'height': MEASURE_SIZE,
            'measure_size': MEASURE_SIZE,
            'lines': [{'text': text} for text in texts],
        }

        try:
            measured = typst.query(
                self.template,
                WIDTH_LABEL,
                field='value',
                root=self.workdir,
                font_paths=[FONTS_DIR],
                ignore_system_fonts=True,
                sys_inputs={SETTING_INPUT: json.dumps(setting, ensure_ascii=False), MEASURE_INPUT: MEASURE_INPUT},
            )
        except (RuntimeError, typst.TypstError) as error:
            raise ConflictError(UNSET.format(error=error)) from error

        return [float(width) / MEASURE_SIZE for width in json.loads(measured)]

    def render(self, setting: PageSetting, pictures: Sequence[str], *, image_format: PageFormat, ppi: float) -> bytes:
        """Set the page in a format.

        :param setting: The page as set.
        :type setting: PageSetting
        :param pictures: Name of the file in ``workdir`` each picture of the setting is cut into, in the same order.
        :type pictures: Sequence[str]
        :param image_format: ``PDF_FORMAT`` or ``PNG_FORMAT``.
        :type image_format: PageFormat
        :param ppi: Pixels in an inch of an image, which a PDF ignores.
        :type ppi: float
        :returns: The document, or the image of the page.
        :rtype: bytes
        :raises ConflictError: If Typst fails.
        """
        points = setting.points_per_pixel
        width, height = setting.size_in_points

        document = {
            'family': setting.family,
            'width': width,
            'height': height,
            'pictures': [
                {'file': name, **box.scaled(points).to_data()}
                for name, box in zip(pictures, setting.pictures, strict=True)
            ],
            'lines': [
                {'text': line.text, 'size': line.size, 'align': line.align.value, **line.box.scaled(points).to_data()}
                for line in setting.lines
            ],
        }

        try:
            made = typst.compile(
                self.template,
                root=self.workdir,
                font_paths=[FONTS_DIR],
                ignore_system_fonts=True,
                format=image_format,
                ppi=ppi,
                sys_inputs={SETTING_INPUT: json.dumps(document, ensure_ascii=False)},
            )
        except (RuntimeError, typst.TypstError) as error:
            raise ConflictError(UNSET.format(error=error)) from error

        return made
