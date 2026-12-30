"""How Text size reads the steps of a profile file written while Margins still held the type of the page.

The revision of the books that gave the type to Text size moves it in the recipes and the profiles a book stores, and
this does the same for a file, which no revision sees: the fields of the type leave Margins for the Text size step right
before it, and a file with no Text size step gets one that measures by the lines.
"""

from typing import TYPE_CHECKING

from attrs import evolve

from bookreviver.domain.recipes import ProfileFileVersion, Step
from bookreviver.domain.text_scale import TypeMethod, TypeParam
from bookreviver.plugins.geometry.normalize import NORMALIZE_KEY

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.metadata import MetadataMap

# The format in which Text size holds the type of the page, and every earlier file is read by moving it there
TYPE_IN_TEXT_SIZE: ProfileFileVersion = ProfileFileVersion.V3
# The targets of the type, which Margins held before Text size took them over
TYPE_FIELDS: frozenset[str] = frozenset(TypeParam) - {TypeParam.METHOD}
# Settings a Text size step that was off kept from its earlier releases, which a step turned on does not measure by
DORMANT_FIELDS: frozenset[str] = frozenset({'source_dpi', 'max_note_reduction'})


def _without(params: MetadataMap, names: frozenset[str]) -> dict[str, object]:
    """Leave the named fields out of the parameters of a step.

    :param params: Parameters of the step.
    :type params: MetadataMap
    :param names: Fields to leave out.
    :type names: frozenset[str]
    :returns: The other fields.
    :rtype: dict[str, object]
    """
    return {name: value for name, value in params.items() if name not in names}


def steps_of_file(text_size_key: str, steps: Sequence[Step], version: ProfileFileVersion) -> Sequence[Step]:
    """Move the type of the page from the Margins step of an earlier file into the Text size step right before it.

    :param text_size_key: Key of the Text size processor.
    :type text_size_key: str
    :param steps: The steps of the file, in their order.
    :type steps: Sequence[Step]
    :param version: Version of the format the file was written in.
    :type version: ProfileFileVersion
    :returns: The steps as the current format states them, which are the steps as they came for a file of that format
              or one without Margins.
    :rtype: Sequence[Step]
    """
    keys = [step.processor_key for step in steps]
    if version >= TYPE_IN_TEXT_SIZE or NORMALIZE_KEY not in keys:
        return steps

    margins = steps[keys.index(NORMALIZE_KEY)]
    moved = {name: value for name, value in margins.params.items() if name in TYPE_FIELDS}
    kept = evolve(margins, params=_without(margins.params, TYPE_FIELDS))

    if text_size_key in keys:
        text = steps[keys.index(text_size_key)]
        params = {**text.params, **moved}

        # A step that was off measured the page another way, and takes over what Margins did, running where Margins ran
        if not text.enabled:
            params = {**_without(params, DORMANT_FIELDS), TypeParam.METHOD: TypeMethod.LINES}

        measure = evolve(text, params=params, enabled=text.enabled or margins.enabled)
    else:
        measure = Step(
            processor_key=text_size_key,
            params={TypeParam.METHOD: TypeMethod.LINES, **moved},
            enabled=margins.enabled,
        )

    others = [kept if step is margins else step for step in steps if step.step_id != measure.step_id]
    place = others.index(kept)
    return [*others[:place], measure, *others[place:]]
