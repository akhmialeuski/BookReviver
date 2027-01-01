"""Tests for the processors that need a model and were never told where the models are, which download nothing."""

from typing import TYPE_CHECKING

import pytest

from bookreviver.domain.errors import ConflictError
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.despeckle import Despeckle
from bookreviver.plugins.geometry.crop import Crop
from bookreviver.plugins.geometry.dewarp import Dewarp
from bookreviver.plugins.geometry.text_size import TextSize
from bookreviver.plugins.layout.blocks import Layout

if TYPE_CHECKING:
    from bookreviver.core.plugins import ModelUser


@pytest.mark.parametrize(
    'processor',
    [Binarize(), Crop(), Despeckle(), Dewarp(), Layout(), TextSize()],
    ids=['binarize', 'crop', 'despeckle', 'dewarp', 'layout', 'text_size'],
)
def test_a_processor_given_no_settings_refuses_to_download(processor: ModelUser) -> None:
    """Verify a processor that was not told where the models are refuses to download them with a message.

    :param processor: A processor that needs a model and was never configured.
    :type processor: ModelUser
    """
    with pytest.raises(ConflictError, match='model'):
        processor.install_models()
