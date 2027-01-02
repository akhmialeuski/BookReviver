"""A page set anew in type: its lines where the page printed them, each in a size and an alignment, and its pictures.

Typesetting sets a page line for line, so every line keeps the frame it has on the page the text was read from, in the
pixels of that image. The setting records the resolution of the image, which turns the pixels into points, and the
typeface the lines are set in, so the book is built from the settings of its pages in any output format.
"""

from typing import TYPE_CHECKING, Any, ClassVar, Self

from attrs import field, frozen, validators

from bookreviver.domain.geometry import Rect
from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

# Points in an inch, the unit type is measured in
POINTS_PER_INCH: float = 72.0


class LineAlign(LabeledStrEnum):
    """Where a set line stands in its frame."""

    JUSTIFY = 'justify', 'Justified to the width of its frame'
    LEFT = 'left', 'Flush with the left edge of its frame'
    CENTRE = 'centre', 'Centred in its frame'


@frozen(kw_only=True)
class SetLine:
    """One line of a page set in type.

    :ivar text: The line as it is set, its words one space apart.
    :ivar box: Frame of the line in the pixels of the image of the page, which the set line fills.
    :ivar size: Size of the type of the line in points.
    :ivar align: Where the line stands in its frame.
    :ivar block: Number of the block of text the line belongs to, from 0 in reading order.
    """

    TEXT_KEY: ClassVar[str] = 'text'
    BOX_KEY: ClassVar[str] = 'box'
    SIZE_KEY: ClassVar[str] = 'size'
    ALIGN_KEY: ClassVar[str] = 'align'
    BLOCK_KEY: ClassVar[str] = 'block'

    text: str = field(validator=validators.min_len(1))
    box: Rect
    size: float = field(validator=validators.gt(0))
    align: LineAlign = field(converter=LineAlign)
    block: int = field(validator=validators.ge(0))

    def to_data(self) -> dict[str, object]:
        """Return the line as JSON data.

        :returns: The text, the frame, the size, the alignment and the block by name.
        :rtype: dict[str, object]
        """
        return {
            self.TEXT_KEY: self.text,
            self.BOX_KEY: self.box.to_data(),
            self.SIZE_KEY: self.size,
            self.ALIGN_KEY: self.align.value,
            self.BLOCK_KEY: self.block,
        }

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a line from the JSON data ``to_data`` wrote.

        :param data: The text, the frame, the size, the alignment and the block by name.
        :type data: Mapping[str, Any]
        :returns: The line.
        :rtype: Self
        """
        return cls(
            text=data[cls.TEXT_KEY],
            box=Rect.from_data(data[cls.BOX_KEY]),
            size=data[cls.SIZE_KEY],
            align=data[cls.ALIGN_KEY],
            block=data[cls.BLOCK_KEY],
        )


@frozen(kw_only=True)
class PageSetting:
    """A page set anew in type, which the version of the Typesetting stage keeps in a file of its own.

    :ivar width_px: Width of the image of the page in pixels.
    :ivar height_px: Height of the image of the page in pixels.
    :ivar dpi: Pixels of the image in an inch of the paper, which turns the frames into points.
    :ivar family: Name of the family of the typeface the lines are set in.
    :ivar font_file: Name of the file of the typeface, which a book that embeds it takes it from.
    :ivar body_size: Size of the body type of the page in points, which most of its lines are set in.
    :ivar lines: The lines of the page in reading order.
    :ivar pictures: Frames of what the page prints apart from its lines, such as pictures and ornaments, which the set
                    page shows as they are on the image.
    """

    WIDTH_KEY: ClassVar[str] = 'width_px'
    HEIGHT_KEY: ClassVar[str] = 'height_px'
    DPI_KEY: ClassVar[str] = 'dpi'
    FAMILY_KEY: ClassVar[str] = 'family'
    FONT_FILE_KEY: ClassVar[str] = 'font_file'
    BODY_SIZE_KEY: ClassVar[str] = 'body_size'
    LINES_KEY: ClassVar[str] = 'lines'
    PICTURES_KEY: ClassVar[str] = 'pictures'

    width_px: int = field(validator=validators.gt(0))
    height_px: int = field(validator=validators.gt(0))
    dpi: float = field(validator=validators.gt(0))
    family: str = field(validator=validators.min_len(1))
    font_file: str = field(validator=validators.min_len(1))
    body_size: float = field(validator=validators.gt(0))
    lines: tuple[SetLine, ...] = ()
    pictures: tuple[Rect, ...] = ()

    @property
    def points_per_pixel(self) -> float:
        """Points of the paper in a pixel of the image."""
        return POINTS_PER_INCH / self.dpi

    @property
    def size_in_points(self) -> tuple[float, float]:
        """Width and height of the page in points."""
        return self.width_px * self.points_per_pixel, self.height_px * self.points_per_pixel

    def to_data(self) -> dict[str, object]:
        """Return the setting as JSON data.

        :returns: The size of the image, its resolution, the typeface, the body size, the lines and the pictures.
        :rtype: dict[str, object]
        """
        return {
            self.WIDTH_KEY: self.width_px,
            self.HEIGHT_KEY: self.height_px,
            self.DPI_KEY: self.dpi,
            self.FAMILY_KEY: self.family,
            self.FONT_FILE_KEY: self.font_file,
            self.BODY_SIZE_KEY: self.body_size,
            self.LINES_KEY: [line.to_data() for line in self.lines],
            self.PICTURES_KEY: [picture.to_data() for picture in self.pictures],
        }

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build the setting from the JSON data ``to_data`` wrote.

        :param data: The size of the image, its resolution, the typeface, the body size, the lines and the pictures.
        :type data: Mapping[str, Any]
        :returns: The setting.
        :rtype: Self
        """
        lines: Sequence[Mapping[str, Any]] = data[cls.LINES_KEY]
        pictures: Sequence[Mapping[str, Any]] = data[cls.PICTURES_KEY]
        return cls(
            width_px=data[cls.WIDTH_KEY],
            height_px=data[cls.HEIGHT_KEY],
            dpi=data[cls.DPI_KEY],
            family=data[cls.FAMILY_KEY],
            font_file=data[cls.FONT_FILE_KEY],
            body_size=data[cls.BODY_SIZE_KEY],
            lines=tuple(SetLine.from_data(line) for line in lines),
            pictures=tuple(Rect.from_data(picture) for picture in pictures),
        )
