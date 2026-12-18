"""Docling Heron RT-DETRv2, with XY-cut for left-to-right pages."""

from functools import lru_cache
from typing import TYPE_CHECKING

import cv2
import numpy as np
import onnxruntime
from attrs import evolve, frozen
from PIL import Image

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Point, Rect, Regions, Zone, ZoneMode
from bookreviver.plugins.kit.models import install_model
from bookreviver.plugins.kit.picture_contours import trace_pictures
from bookreviver.plugins.kit.pictures import PictureZones

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.ports.processing import ProcessorSettings

# Model card, config.json and preprocessor_config.json at this revision specify the class
# order, confidence threshold and bilinear resize. The exported graph accepts unscaled RGB bytes.
MODEL_NAME = 'heron.onnx'
REVISION = '40bde044036bb181c130ddf6c51792187268748f'
URL = f'https://huggingface.co/docling-project/docling-layout-heron-onnx/resolve/{REVISION}/model.onnx'
DIGEST = '59c81a3a2923042d85034ffc487f8f47e4854117e879aef89b2b9f728fb4922a'
MODEL_NAME: str = 'heron.onnx'
NOT_CONFIGURED: str = 'Heron needs a configured model directory.'
CONFIDENCE = 0.6
BODY_KINDS = frozenset({'text', 'list_item'})
ARTWORK_KINDS = frozenset({'picture', 'ornament'})
LABELS = (
    'caption',
    'footnote',
    'formula',
    'list_item',
    'page_footer',
    'page_header',
    'picture',
    'section_header',
    'table',
    'text',
    'title',
    'document_index',
    'code',
    'checkbox_selected',
    'checkbox_unselected',
    'form',
    'key_value_region',
)


@lru_cache
def _session(directory: Path) -> onnxruntime.InferenceSession:
    """Verify and load the graph once per installation.

    :param directory: Local model folder.
    :type directory: Path
    :returns: CPU inference session.
    :rtype: onnxruntime.InferenceSession
    """
    target = directory / MODEL_NAME
    install_model(target, URL, DIGEST)
    return onnxruntime.InferenceSession(str(target), providers=['CPUExecutionProvider'])


def install_layout_model(settings: ProcessorSettings | None) -> None:
    """Download the pinned graph, so the detection of blocks later runs with no connection.

    :param settings: Local model folder settings.
    :type settings: ProcessorSettings | None
    :raises ConflictError: When models have not been configured, or the graph cannot be downloaded or verified.
    """
    install_model(_directory(settings) / MODEL_NAME, URL, DIGEST)


def _directory(settings: ProcessorSettings | None) -> Path:
    """Find the models directory of the settings.

    :param settings: Local model folder settings.
    :type settings: ProcessorSettings | None
    :returns: The models directory.
    :rtype: Path
    :raises ConflictError: When models have not been configured.
    """
    if settings is None:
        raise ConflictError(NOT_CONFIGURED)
    return settings.models_dir


@frozen
class Block:
    """A classified image rectangle with exclusive lower and right bounds."""

    kind: str
    rect: Rect
    score: float | None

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
    page: Image.Image, settings: ProcessorSettings | None, confidence: float = CONFIDENCE, overlap: float = 0.5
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
    session = _session(_directory(settings))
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
                Block(LABELS[label], Rect(left=x, top=y, width=right - x, height=bottom - y), float(score))
            )
    # The exported graph can give the same region several labels. Class-agnostic non-maximum
    # suppression keeps its strongest interpretation, even when labels disagree.
    indices = cv2.dnn.NMSBoxes(
        [(b.rect.left, b.rect.top, b.rect.width, b.rect.height) for b in candidates],
        [b.score or 0.0 for b in candidates],
        0.0,
        overlap,
    )
    return [candidates[i] for i in indices]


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
    artwork = [block for block in blocks if block.kind in ARTWORK_KINDS]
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
