"""Take the corrections a person made to the lines of a page, which ends every recipe of Proofreading.

The step reads the text the step before it kept, with the suggestions of a model when the recipe asks one, and the
corrections of the editor of Proofreading. A line a person corrected or confirmed takes their text and is checked, and
the rest stay as read, each with its suggestion. The step asks no model, so a correction saved by the person runs it at
once, and the version of the step that asked the model is found again in the cache.

The page waits for a person while a line not checked has a doubted word or a suggestion, and a correction no line of
the page reads as any more, after Recognition read the page again, sends the page to review so the person sees what
was lost.
"""

import json
from typing import TYPE_CHECKING, override

import numpy as np
from PIL import Image

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, TextCorrections
from bookreviver.domain.processors import OrderRule, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.text import PageText
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.base import ModelProcessor, Params
from bookreviver.plugins.kit.blocks import TEXT_FILE
from bookreviver.plugins.kit.cv_image import NO_IMAGE, color_mode_of, image_data, settle_review, source_size_data
from bookreviver.plugins.proofreading.cloud import CLOUD_KEY
from bookreviver.plugins.proofreading.local import LOCAL_KEY
from bookreviver.plugins.proofreading.suggestion import NO_TEXT
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from bookreviver.ports.processing import StepInput

LINES_KEY: str = 'proofreading.lines'
AFTER_SUGGESTIONS: str = (
    'The corrections take the suggestions of the model, so the step cannot come before the one that asks it.'
)


class CorrectionParams(Params):
    """The step of corrections takes no parameters: what it does is what the person did."""


class LineCorrections(ModelProcessor):
    """Give the lines of a page the texts a person gave them in the editor of Proofreading."""

    params_model = CorrectionParams
    spec = ProcessorSpec(
        key=LINES_KEY,
        version='1',
        title='Corrections by hand',
        summary='Check each doubtful line against the page, take a suggestion or type the line as printed',
        stage=Stage.PROOFREADING,
        outputs=frozenset({VersionOutput.TEXT}),
        parameters=CorrectionParams.model_json_schema(),
        editor=EditorKind.PROOF,
        requires_after=(
            OrderRule(processor_key=CLOUD_KEY, reason=AFTER_SUGGESTIONS),
            OrderRule(processor_key=LOCAL_KEY, reason=AFTER_SUGGESTIONS),
        ),
    )

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Put the corrections of the person into the text, passing the image on unchanged.

        :param step_input: The page, the text kept before and the edit of the person.
        :type step_input: StepInput
        :returns: One output with the image of the input, the corrected text and the counts of its lines.
        :rtype: StepResult
        :raises ConflictError: If there is no image or no text.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))
        if step_input.text is None:
            raise ConflictError(NO_TEXT.format(key=self.spec.key))

        read = PageText.from_data(json.loads(step_input.text.read_text(encoding='utf-8')))
        geometry = None if step_input.edit is None else step_input.edit.geometry
        corrected = read.corrected(geometry if isinstance(geometry, TextCorrections) else TextCorrections())
        target = step_input.workdir / TEXT_FILE
        target.write_text(json.dumps(corrected.text.to_data(), ensure_ascii=False), encoding='utf-8')

        with Image.open(step_input.image) as image:
            samples = np.asarray(image)
        mode = color_mode_of(samples, step_input.input_data)
        data = image_data(samples, step_input.input_data, mode)
        data.update(source_size_data(samples, step_input.scale))

        data[VersionData.READ_LINES] = len(corrected.text.lines)
        data[VersionData.CHECKED_LINES] = corrected.text.checked
        data[VersionData.UNCHECKED_LINES] = corrected.text.waiting
        data[VersionData.STALE_CORRECTIONS] = corrected.stale

        own = None
        if corrected.stale:
            own = ReviewReason.STALE_CORRECTIONS
        elif corrected.text.waiting:
            own = ReviewReason.UNCHECKED_LINES

        # A person who checked the lines and left none waiting has the last word on the text, so a doubt an earlier
        # stage recorded is not carried; a page no person has checked keeps it, as every step keeps an earlier reason
        judged = own is None and isinstance(geometry, TextCorrections) and bool(geometry.corrections)
        if judged:
            data.pop(VersionData.REVIEW, None)
        review = settle_review(data, own, {} if judged else step_input.input_data)

        output = StepOutput(image=step_input.image, color_mode=mode, data=data, review=review, text=target)
        return StepResult(outputs=[output])
