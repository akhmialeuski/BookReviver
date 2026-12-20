"""Tests for the parameters of the binarize step, as a recipe stores them."""

from bookreviver.domain.step_settings import BinarizationMethod
from bookreviver.plugins.cleanup.binarize_params import LEGACY_BATCH_PARAM, BinarizeParams, NeuralParams

METHOD: str = 'method'
# The batch every SBB step saved before it became a setting of the machine
SAVED_BATCH: int = 1


class TestNeuralParams:
    """Tests for NeuralParams."""

    def test_a_recipe_saved_with_the_patch_batch_still_validates(self) -> None:
        """Verify the batch an older recipe stored is left out rather than refused as an unknown field."""
        stored = {METHOD: BinarizationMethod.NEURAL, LEGACY_BATCH_PARAM: SAVED_BATCH}

        params = BinarizeParams.model_validate(stored).root

        assert isinstance(params, NeuralParams)
        assert LEGACY_BATCH_PARAM not in params.model_dump()
