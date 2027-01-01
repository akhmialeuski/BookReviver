"""Docling Heron RT-DETRv2, with XY-cut for left-to-right pages."""

from typing import TYPE_CHECKING, Any, ClassVar, Self

import cv2
import numpy as np
from attrs import evolve, frozen
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Point, Rect, Regions, Zone, ZoneMode
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.kit.models import install_model, models_dir, onnx_session
from bookreviver.plugins.kit.picture_contours import trace_pictures
from bookreviver.plugins.kit.pictures import PictureZones

if TYPE_CHECKING:
    from collections.abc import Mapping

    from numpy.typing import NDArray

    from bookreviver.ports.processing import ProcessorSettings

# Model card, config.json and preprocessor_config.json at this revision specify the class
# order, confidence threshold and bilinear resize. The exported graph accepts unscaled RGB bytes.
REVISION = '40bde044036bb181c130ddf6c51792187268748f'
URL = f'https://huggingface.co/docling-project/docling-layout-heron-onnx/resolve/{REVISION}/model.onnx'
DIGEST = '59c81a3a2923042d85034ffc487f8f47e4854117e879aef89b2b9f728fb4922a'
MODEL_NAME: str = 'heron.onnx'
CONFIDENCE = 0.6
# The share of the union two detections may have in common before the weaker is dropped
OVERLAP: float = 0.5
# The kinds the model finds, in the order of the numbers it gives its classes
CLASSES: tuple[BlockKind, ...] = (
    BlockKind.CAPTION,
    BlockKind.FOOTNOTE,
    BlockKind.FORMULA,
    BlockKind.LIST_ITEM,
    BlockKind.PAGE_FOOTER,
    BlockKind.PAGE_HEADER,
    BlockKind.PICTURE,
    BlockKind.SECTION_HEADER,
    BlockKind.TABLE,
    BlockKind.TEXT,
    BlockKind.TITLE,
    BlockKind.DOCUMENT_INDEX,
    BlockKind.CODE,
    BlockKind.CHECKBOX_SELECTED,
    BlockKind.CHECKBOX_UNSELECTED,
    BlockKind.FORM,
    BlockKind.KEY_VALUE_REGION,
)


def install_layout_model(settings: ProcessorSettings | None) -> None:
    """Download the pinned graph, so the detection of blocks later runs with no connection.

    :param settings: Local model folder settings.
    :type settings: ProcessorSettings | None
    :raises ConflictError: When models have not been configured, or the graph cannot be downloaded or verified.
    """
    install_model(models_dir(settings) / MODEL_NAME, URL, DIGEST)


@frozen
class Block:
    """A classified image rectangle with exclusive lower and right bounds.

    :ivar kind: What the block holds.
    :ivar rect: Where the block lies on the page, in the pixels of the image the model read.
    :ivar score: How sure the model is of the kind, from 0 to 1.
    """

    SCORE_KEY: ClassVar[str] = 'score'

    kind: BlockKind
    rect: Rect
    score: float | None

    def to_data(self, scale: float) -> dict[str, object]:
        """Write the block as a version records it, under the keys of a block the user placed and its score.

        :param scale: Ratio of the pixels of the version to the pixels of the image the model read.
        :type scale: float
        :returns: The kind, the score and the frame in the pixels of the version.
        :rtype: dict[str, object]
        """
        return {
            LayoutRegion.KIND_KEY: self.kind.value,
            self.SCORE_KEY: self.score,
            LayoutRegion.RECT_KEY: self.rect.scaled(scale).to_data(),
        }

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Read a block a version recorded, which has no score when the user placed it.

        :param data: The kind, the frame and the score if there is one.
        :type data: Mapping[str, Any]
        :returns: The block in the pixels of the version.
        :rtype: Self
        """
        return cls(
            BlockKind(data[LayoutRegion.KIND_KEY]), Rect.from_data(data[LayoutRegion.RECT_KEY]), data.get(cls.SCORE_KEY)
        )

    def zone(self) -> Zone:
        """Convert exclusive detection bounds to inclusive mask pixels.

        :returns: Protection polygon.
        :rtype: Zone
        """
        x, y = self.rect.left, self.rect.top
        right, bottom = x + self.rect.width - 1, y + self.rect.height - 1
        return Zone(
            mode=ZoneMode.ADD,
            points=tuple(Point(x=a, y=b) for a, b in ((x, y), (right, y), (right, bottom), (x, bottom))),
        )


def body_mask(blocks: list[Block], size: tuple[int, int]) -> NDArray[np.bool_]:
    """Mark the pixels of the running text of a page, which lie in a body block and in no block of another kind.

    A nested footnote can survive non-maximum suppression inside a larger paragraph, so every other kind is cleared
    after all the body blocks are painted, and neither the order nor the number of overlapping blocks gives a vote.
    The measure of the type and the verification of a flattened page both read the lines of this mask.

    :param blocks: The blocks of the page, in the pixels of the image the model read.
    :type blocks: list[Block]
    :param size: Width and height of that image.
    :type size: tuple[int, int]
    :returns: A plane of the image that is true on the running text.
    :rtype: NDArray[np.bool_]
    """
    width, height = size
    mask = np.zeros((height, width), dtype=np.bool_)

    for body in (True, False):
        for block in blocks:
            if (block.kind in BlockKind.body()) is body:
                left, top, right, bottom = block.rect.pixel_bounds(width, height)
                mask[top:bottom, left:right] = body

    return mask


def projection_bands(blocks: list[Block], *, columns: bool, join_touching: bool = False) -> list[list[Block]]:
    """Find maximal overlapping intervals on a single axis of the page.

    :param blocks: Rectangles to project.
    :type blocks: list[Block]
    :param columns: Project on the horizontal axis to find columns, otherwise find rows.
    :type columns: bool
    :param join_touching: Merge adjacent intervals when measuring continuous coverage.
    :type join_touching: bool
    :returns: Connected bands in spatial order.
    :rtype: list[list[Block]]
    """
    bands: list[list[Block]] = []
    end = 0.0

    for block in sorted(blocks, key=lambda b: b.rect.left if columns else b.rect.top):
        rect = block.rect
        start, extent = (rect.left, rect.width) if columns else (rect.top, rect.height)

        # Detection rectangles are half open. Touching edges admit a cut through neither interior.
        # Such a cut separates columns for reading order but leaves no gap
        # in their union when testing coverage along an axis.
        if not bands or start > end or (not join_touching and start == end):
            bands.append([])
        bands[-1].append(block)
        end = max(end, start + extent)

    return bands


def _sections(rows: list[list[Block]]) -> list[list[Block]]:
    """Keep adjacent rows in the same section while they admit a shared vertical cut.

    :param rows: Non-overlapping horizontal bands in page order.
    :type rows: list[list[Block]]
    :returns: Sections separated by spanning regions.
    :rtype: list[list[Block]]
    """
    sections: list[list[Block]] = []
    current = rows[0]
    for row in rows[1:]:
        combined = current + row
        if len(projection_bands(combined, columns=True)) > 1:
            current = combined
        else:
            sections.append(current)
            current = row
    return [*sections, current]


def reading_order(blocks: list[Block]) -> list[Block]:
    """Apply recursive XY-cut, preserving columns between full-width headings and footnotes.

    :param blocks: Detected regions.
    :type blocks: list[Block]
    :returns: Left-to-right columns with each column read from top to bottom.
    :rtype: list[Block]
    """
    if len(blocks) <= 1:
        return blocks
    groups = projection_bands(blocks, columns=True)
    if len(groups) == 1:
        rows = projection_bands(blocks, columns=False)
        if len(rows) == 1:
            return sorted(blocks, key=lambda b: (b.rect.top, b.rect.left))
        # A spanning footer closes the vertical gutter. Taking the first horizontal
        # gap would interleave aligned paragraphs across the columns above it.
        groups = _sections(rows)
    return [block for group in groups for block in reading_order(group)]


def detect(
    page: Image.Image, settings: ProcessorSettings | None, confidence: float = CONFIDENCE, overlap: float = OVERLAP
) -> list[Block]:
    """Locate text and illustrations before destructive pixel operations.

    :param page: Page in display orientation.
    :type page: Image.Image
    :param settings: Local model folder settings.
    :type settings: ProcessorSettings | None
    :param confidence: Minimum model score.
    :type confidence: float
    :param overlap: Intersection over union above which detections compete.
    :type overlap: float
    :returns: Non-duplicate blocks.
    :rtype: list[Block]
    :raises ConflictError: When models have not been configured.
    """
    session = onnx_session(models_dir(settings) / MODEL_NAME, URL, DIGEST)
    height, width = session.get_inputs()[0].shape[-2:]
    rgb = page.convert('RGB').resize((width, height), Image.Resampling.BILINEAR)

    labels, boxes, scores = session.run(
        None,
        {
            'images': np.asarray(rgb).transpose(2, 0, 1)[None],
            'orig_target_sizes': np.array([page.size], dtype=np.int64),
        },
    )

    candidates = []
    for label, box, score in zip(np.asarray(labels)[0], np.asarray(boxes)[0], np.asarray(scores)[0], strict=True):
        if score < confidence:
            continue
        x, y, right, bottom = np.rint(np.clip(box, 0, page.size * 2)).astype(int).tolist()
        if x < right and y < bottom:
            candidates.append(
                Block(CLASSES[label], Rect(left=x, top=y, width=right - x, height=bottom - y), float(score))
            )

    # The exported graph can give the same region several labels. Class-agnostic non-maximum
    # suppression keeps its strongest interpretation, even when labels disagree.
    return distinct(candidates, overlap)


def distinct(blocks: list[Block], overlap: float) -> list[Block]:
    """Drop the weaker of two blocks that share more than a share of their union, whatever their kinds.

    Both methods of the layout follow this one rule, so the share means the same for each.

    :param blocks: The blocks.
    :type blocks: list[Block]
    :param overlap: Intersection over union above which two blocks compete.
    :type overlap: float
    :returns: The blocks that survive, the strongest first, and in the order given among blocks of one score.
    :rtype: list[Block]
    """
    indices = cv2.dnn.NMSBoxes(
        [(b.rect.left, b.rect.top, b.rect.width, b.rect.height) for b in blocks],
        [b.score or 0.0 for b in blocks],
        0.0,
        overlap,
    )

    return [blocks[i] for i in indices]


def _local_artwork(page: Image.Image, block: Block) -> list[Zone]:
    """Trace a model crop in its own coordinates.

    :param page: Original page.
    :type page: Image.Image
    :param block: Pixel-aligned detection.
    :type block: Block
    :returns: Local contours or the full frame for line drawings.
    :rtype: list[Zone]
    """
    rect = block.rect
    crop = page.crop((rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))
    shapes = PictureZones(np.asarray(crop.convert('L'), dtype=np.uint8)).find(contours=True)
    if shapes:
        return shapes
    local = Rect(left=0, top=0, width=crop.width, height=crop.height)
    return [evolve(block, rect=local).zone()]


def picture_zones(page: Image.Image, blocks: list[Block], *, trace: bool) -> list[Zone]:
    """Union independent detections before applying user edits in their own order.

    :param page: Original page.
    :type page: Image.Image
    :param blocks: Model or manual layout in reading order.
    :type blocks: list[Block]
    :param trace: Whether to inspect continuous tones inside each picture.
    :type trace: bool
    :returns: Protection independent of the order of overlapping detections.
    :rtype: list[Zone]
    """
    artwork = [block for block in blocks if block.kind in BlockKind.artwork()]
    if not trace or not artwork:
        return [block.zone() for block in artwork]

    layers = [(block.rect, _local_artwork(page, block)) for block in artwork]

    # Positive polygons commute. Only a local hole can erase a different
    # detection, so keep the direct vector path for ordinary solid plates.
    if len(layers) == 1 or all(zone.mode is ZoneMode.ADD for _, zones in layers for zone in zones):
        return [
            Zone(mode=zone.mode, points=tuple(Point(x=p.x + r.left, y=p.y + r.top) for p in zone.points))
            for r, zones in layers
            for zone in zones
        ]

    # A hole is local to its owning illustration. Set union is commutative
    # and idempotent even for mutually overlapping or duplicate detections.
    union = np.zeros((page.height, page.width), dtype=np.uint8)

    for rect, zones in layers:
        left, top, right, bottom = rect.pixel_bounds(page.width, page.height)
        target = union[top:bottom, left:right]
        target |= PictureZones.paint(target.shape, Regions(zones=tuple(zones)))

    return trace_pictures(union, page.size)
