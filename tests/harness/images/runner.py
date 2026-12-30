"""Running one step of a geometry processor on an image, for the tests that check what the step made of it."""

from typing import TYPE_CHECKING, NotRequired, TypedDict, Unpack
from uuid import uuid4

from bookreviver.domain.ids import PageId
from bookreviver.domain.provider_keys import ProviderKeys
from bookreviver.ports.processing import StepInput
from tests.harness.builders.domain import make_geometry_edit

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.core.plugins import Processor
    from bookreviver.domain.geometry import EditGeometry
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.sides import PageSide
    from bookreviver.ports.processing import StepOutput


class StepExtras(TypedDict):
    """What a test may give a step besides its image and its parameters.

    :ivar edit: The shape of the manual edit of the page.
    :ivar facts: Data of the input version, such as the sides the scanner cut.
    :ivar keys: The keys of the cloud providers of the account that asked for the step.
    :ivar scale: Ratio of the image to the full image, 1 for a full run.
    :ivar side: Side of the book the page lies on, for a step that reads it.
    :ivar measured: Data of a version the step made of the same input with other fields of the book.
    """

    edit: NotRequired[EditGeometry]
    facts: NotRequired[MetadataMap]
    keys: NotRequired[ProviderKeys]
    scale: NotRequired[float]
    side: NotRequired[PageSide]
    measured: NotRequired[MetadataMap]


def run_on(
    processor: Processor, image: Path, workdir: Path, params: MetadataMap | None = None, **extras: Unpack[StepExtras]
) -> StepOutput:
    """Run the step on an image and return its one output.

    :param processor: The processor under test.
    :type processor: Processor
    :param image: Image to read.
    :type image: Path
    :param workdir: Directory the step writes into.
    :type workdir: Path
    :param params: Parameters of the step, the defaults where none are given.
    :type params: MetadataMap | None
    :param extras: The edit, the facts of the input, the keys of the providers, the scale of the image, the side of the
                   page and an earlier measure of the page, each when the test gives it.
    :type extras: Unpack[StepExtras]
    :returns: The output.
    :rtype: StepOutput
    """
    shape = extras.get('edit')
    edit = None if shape is None else make_geometry_edit(page_id=PageId(uuid4()), geometry=shape)

    step_input = StepInput(
        image=image,
        params=processor.validate_params(params or {}),
        edit=edit,
        scale=extras.get('scale', 1.0),
        input_data=extras.get('facts', {}),
        keys=extras.get('keys', ProviderKeys()),
        side=extras.get('side'),
        measured=extras.get('measured'),
        workdir=workdir,
    )

    [output] = processor.run(step_input).outputs
    return output
