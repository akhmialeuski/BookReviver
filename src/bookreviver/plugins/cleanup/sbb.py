"""SBB document binarization with the Berlin State Library's overlapping patch method."""

from functools import lru_cache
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

REVISION = '8dfebface695a255df030f5c6f54f8dce4b04e59'
URL = f'https://huggingface.co/nathansut1/sbb-binarization-onnx/resolve/{REVISION}/model_convtranspose.onnx'
DIGEST = '2d9a88b8210bf1fa211c96f5686635b05aa7a873fdc9d1b8007df2a17ba046d8'
# The original SBB implementation excludes 10% on each internal patch edge to avoid seams.
MARGIN_SHARE = 0.1
INK_CLASS = 1


@lru_cache
def _session(directory: Path) -> onnxruntime.InferenceSession:
    """Open the pinned SBB U-Net and Vision Transformer graph.

    :param directory: Local model folder.
    :type directory: Path
    :returns: CPU inference session.
    :rtype: onnxruntime.InferenceSession
    """
    target = directory / 'sbb.onnx'
    install_model(target, URL, DIGEST)
    return onnxruntime.InferenceSession(str(target), providers=['CPUExecutionProvider'])


def predict(image: Samples, settings: ProcessorSettings | None, threshold: float) -> NDArray[np.bool_]:
    """Classify each source pixel with surrounding context, without resizing the page.

    :param image: Original BGR or stain-separated gray scan.
    :type image: Samples
    :param settings: Local model folder.
    :type settings: ProcessorSettings | None
    :param threshold: Posterior ink probability cutoff.
    :type threshold: float
    :returns: Binary ink mask.
    :rtype: NDArray[np.bool_]
    :raises ConflictError: When no model folder was configured.
    """
    if settings is None:
        message = 'SBB requires a configured model directory.'
        raise ConflictError(message)
    model = _session(settings.models_dir)
    size = model.get_inputs()[0].shape[1]
    margin = int(size * MARGIN_SHARE)
    stride = size - 2 * margin
    height, width = image.shape[:2]
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB if image.ndim == COLOR_PLANES else cv2.COLOR_GRAY2RGB)
    # Reflect the scan only beyond physical edges so that dark ink is never padded with a black frame.
    padded = cv2.copyMakeBorder(
        rgb, margin, margin + (-height) % stride, margin, margin + (-width) % stride, cv2.BORDER_REFLECT
    )
    ink = np.empty((height, width), dtype=np.bool_)
    for y in range(0, height, stride):
        for x in range(0, width, stride):
            patch = padded[y : y + size, x : x + size].astype(np.float32) / WHITE
            scores = np.asarray(model.run(['activation_55'], {'input_1': patch[None]})[0])
            target = ink[y : y + stride, x : x + stride]
            target[:] = (
                scores[0, margin : margin + target.shape[0], margin : margin + target.shape[1], INK_CLASS] > threshold
            )
    return ink
