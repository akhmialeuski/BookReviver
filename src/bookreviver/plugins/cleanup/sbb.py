"""SBB document binarization with the Berlin State Library's overlapping patch method."""

from functools import lru_cache
from itertools import batched, product
from math import ceil
from typing import TYPE_CHECKING

import cv2
import numpy as np
import onnxruntime

from bookreviver.domain.errors import ConflictError
from bookreviver.plugins.kit.cv_image import COLOR_PLANES, WHITE
from bookreviver.plugins.kit.models import install_model

if TYPE_CHECKING:
    from pathlib import Path

    from numpy.typing import NDArray

    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import ProcessorSettings

MODEL_NAME = 'sbb.onnx'
REVISION = '8dfebface695a255df030f5c6f54f8dce4b04e59'
URL = f'https://huggingface.co/nathansut1/sbb-binarization-onnx/resolve/{REVISION}/model_convtranspose.onnx'
DIGEST = '2d9a88b8210bf1fa211c96f5686635b05aa7a873fdc9d1b8007df2a17ba046d8'
MODEL_NAME: str = 'sbb.onnx'
NOT_CONFIGURED: str = 'SBB requires a configured model directory.'
# The original SBB implementation excludes 10% on each internal patch edge to avoid seams.
MARGIN_SHARE = 0.1
INK_CLASS = 1


def install_binarization_model(settings: ProcessorSettings | None) -> None:
    """Download the pinned graph, so the binarization later runs with no connection.

    :param settings: Local model folder settings.
    :type settings: ProcessorSettings | None
    :raises ConflictError: When no model folder was configured, or the graph cannot be downloaded or verified.
    """
    install_model(_directory(settings) / MODEL_NAME, URL, DIGEST)


def _directory(settings: ProcessorSettings | None) -> Path:
    """Find the models directory of the settings.

    :param settings: Local model folder settings.
    :type settings: ProcessorSettings | None
    :returns: The models directory.
    :rtype: Path
    :raises ConflictError: When no model folder was configured.
    """
    if settings is None:
        raise ConflictError(NOT_CONFIGURED)
    return settings.models_dir


@lru_cache
def _session(directory: Path) -> onnxruntime.InferenceSession:
    """Open the pinned SBB U-Net and Vision Transformer graph.

    :param directory: Local model folder.
    :type directory: Path
    :returns: CPU inference session.
    :rtype: onnxruntime.InferenceSession
    """
    target = directory / MODEL_NAME
    install_model(target, URL, DIGEST)
    return onnxruntime.InferenceSession(str(target), providers=['CPUExecutionProvider'])


def tile_origins(length: int, core: int, *, blend: bool) -> tuple[int, ...]:
    """Locate the reliable cores of model tiles along one axis.

    :param length: Scan width or height.
    :type length: int
    :param core: Tile side after removing unreliable borders.
    :type core: int
    :param blend: Redistribute the unused end of the final tile across internal seams.
    :type blend: bool
    :returns: Increasing origins with no uncovered samples.
    :rtype: tuple[int, ...]
    """
    if not blend or length <= core:
        return tuple(range(0, length, core))
    # Retain the same number of inferences. The last reliable pixel lands
    # exactly on the scan edge, with overlap shared among all predecessors.
    return tuple(round(x) for x in np.linspace(0, length - core, ceil(length / core)))


def tile_weights(length: int, core: int, origins: tuple[int, ...]) -> dict[int, NDArray[np.float32]]:
    """Build a partition of unity from distances to reliable tile edges.

    :param length: Scan extent.
    :type length: int
    :param core: Reliable core size.
    :type core: int
    :param origins: Positions of the cores.
    :type origins: tuple[int, ...]
    :returns: Per-core weights summing to one at every source position.
    :rtype: dict[int, NDArray[np.float32]]
    """
    # Evaluate the triangular window at pixel centres, so an exposed
    # edge always has positive weight, even for a one-pixel scan.
    centre = np.arange(core, dtype=np.float32) + 0.5
    tent = np.minimum(centre, core - centre)
    denominator = np.zeros(length, dtype=np.float32)
    for start in origins:
        region = denominator[start : start + core]
        region += tent[: len(region)]
    return {
        start: np.asarray(tent[: min(core, length - start)] / denominator[start : start + core], dtype=np.float32)
        for start in origins
    }


def predict(
    image: Samples, settings: ProcessorSettings | None, threshold: float, *, batch_size: int = 1, blend: bool = False
) -> NDArray[np.bool_]:
    """Classify each pixel using the dynamic batch dimension of the pinned model.

    :param image: BGR or stain-separated scan.
    :type image: Samples
    :param settings: Local model folder.
    :type settings: ProcessorSettings | None
    :param threshold: Posterior ink probability cutoff.
    :type threshold: float
    :param batch_size: Maximum patches per ONNX call.
    :type batch_size: int
    :param blend: Combine overlapping reliable cores before thresholding.
    :type blend: bool
    :returns: Binary ink mask.
    :rtype: NDArray[np.bool_]
    :raises ConflictError: When no model folder was configured.
    """
    model = _session(_directory(settings))
    size = int(model.get_inputs()[0].shape[1])
    margin = int(size * MARGIN_SHARE)
    core = size - 2 * margin
    height, width = image.shape[:2]
    ys = tile_origins(height, core, blend=blend)
    xs = tile_origins(width, core, blend=blend)
    # Reflect only missing context. The original SBB exclusion margin stays
    # intact even when reliable cores overlap at the final partial tile.
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB if image.ndim == COLOR_PLANES else cv2.COLOR_GRAY2RGB)
    padded = cv2.copyMakeBorder(
        rgb, margin, margin + ys[-1] + core - height, margin, margin + xs[-1] + core - width, cv2.BORDER_REFLECT
    )
    result = TileOutput((height, width), core, threshold)
    if blend:
        result.enable_blending(ys, xs)
    for group in batched(product(ys, xs), min(batch_size, len(ys) * len(xs)), strict=False):
        patches = np.empty((len(group), size, size, COLOR_PLANES), dtype=np.float32)
        for patch, (y, x) in zip(patches, group, strict=True):
            patch[:] = padded[y : y + size, x : x + size]
        patches /= WHITE
        scores = np.asarray(model.run(['activation_55'], {'input_1': patches})[0])
        for score, (y, x) in zip(scores, group, strict=True):
            result.add(y, x, score[margin : margin + core, margin : margin + core, INK_CLASS])
    return result.mask()


class TileOutput:
    """Combine reliable predictions, keeping only a binary raster in non-overlapping mode."""

    def __init__(self, shape: tuple[int, int], core: int, threshold: float) -> None:
        """Prepare a page-sized result.

        :param shape: Source height and width.
        :type shape: tuple[int, int]
        :param core: Reliable tile extent.
        :type core: int
        :param threshold: Ink cutoff.
        :type threshold: float
        """
        self.ink = np.empty(shape, dtype=np.bool_)
        self.core = core
        self.threshold = threshold
        self.evidence: NDArray[np.float32] | None = None

    def enable_blending(self, ys: tuple[int, ...], xs: tuple[int, ...]) -> None:
        """Prepare separable weights when cores overlap.

        :param ys: Vertical origins.
        :type ys: tuple[int, ...]
        :param xs: Horizontal origins.
        :type xs: tuple[int, ...]
        """
        height, width = self.ink.shape
        self.vertical = tile_weights(height, self.core, ys)
        self.horizontal = tile_weights(width, self.core, xs)
        self.evidence = np.zeros(self.ink.shape, dtype=np.float32)

    def add(self, y: int, x: int, probability: NDArray[np.float32]) -> None:
        """Record one core in input coordinates.

        :param y: First row.
        :type y: int
        :param x: First column.
        :type x: int
        :param probability: Foreground probability on the reliable tile interior.
        :type probability: NDArray[np.float32]
        """
        area = np.s_[y : y + self.core, x : x + self.core]
        height, width = self.ink[area].shape
        values = probability[:height, :width]
        if self.evidence is None:
            self.ink[area] = values > self.threshold
        else:
            self.evidence[area] += (values - self.threshold) * self.vertical[y][:, None] * self.horizontal[x][None, :]

    def mask(self) -> NDArray[np.bool_]:
        """Threshold once after all predictions.

        :returns: Text pixels in source coordinates.
        :rtype: NDArray[np.bool_]
        """
        if self.evidence is not None:
            np.greater(self.evidence, 0, out=self.ink)
        return self.ink
