"""Tests for the parameters of the binarize step, as a recipe stores them."""

from bookreviver.domain.step_settings import BinarizationMethod
from bookreviver.plugins.cleanup.binarize_params import LEGACY_BATCH_PARAM, NEURAL_NOTE, BinarizeParams, NeuralParams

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


class TestBinarizeParams:
    """Tests for BinarizeParams."""

    def test_every_method_notes_what_it_does_under_its_choice(self) -> None:
        """Verify the note of each method is its own: the label of a threshold, and what the network needs."""
        schema = BinarizeParams.model_json_schema()
        options = [schema['$defs'][ref['$ref'].rsplit('/', 1)[-1]] for ref in schema['oneOf']]

        notes = {
            option['properties'][METHOD]['default']: option['properties'][METHOD]['description'] for option in options
        }

        assert notes == {
            method: NEURAL_NOTE if method is BinarizationMethod.NEURAL else method.label
            for method in BinarizationMethod
        }
