"""Schemas of the order a book puts its image stages in, and of the steps of its recipes it puts off their place."""

from typing import TYPE_CHECKING, Self

from pydantic import Field, model_validator

from bookreviver.api.schemas.base import RequestModel, ResponseModel
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import OrderRuleKind
from bookreviver.domain.stages import Stage, StageOrder

if TYPE_CHECKING:
    from bookreviver.domain.processors import OrderedStages


class StageOrderForm(RequestModel):
    """Another order of the image stages of a book.

    :ivar image: Layout, Background and Cleanup, each once, in the order the book is to put them in after Geometry.
    """

    image: list[Stage] = Field(
        description='Layout, Background and Cleanup, each once, in the order the book puts them in after Geometry.'
    )

    @model_validator(mode='after')
    def _names_the_movable_stages(self) -> Self:
        """Refuse an order that is not the movable stages each once.

        :returns: The form.
        :rtype: Self
        :raises ValueError: If a movable stage is left out or named twice, or a stage that cannot move is named.
        """
        self.to_order()
        return self

    def to_order(self) -> StageOrder:
        """Build the order the form gives.

        :returns: The order.
        :rtype: StageOrder
        :raises ValueError: If the stages are not the movable stages, each once.
        """
        return StageOrder(tuple(self.image))


class StageOrderIssueSchema(ResponseModel):
    """A step of a recipe that reads a stage the order puts after its own.

    :ivar stage: The stage of the step.
    :ivar processor_key: Key of the processor of the step.
    :ivar kind: ``usual`` for an order the book may keep, ``required`` for one the step cannot work in.
    :ivar other_stage: The stage the step reads, which the order puts later.
    :ivar reason: What the step reads of that stage.
    :ivar kinds: The kinds of page whose recipes have a step that breaks the rule.
    """

    stage: Stage
    processor_key: str
    kind: OrderRuleKind
    other_stage: Stage
    reason: str
    kinds: list[RecipeKind]


class StageOrderSchema(ResponseModel):
    """The order of the stages of a book, with the steps of its recipes that it puts off their place.

    :ivar image: Layout, Background and Cleanup in the order the book puts them in after Geometry.
    :ivar stages: Every stage in the order of the book.
    :ivar issues: The rules of the steps that the order breaks.
    """

    image: list[Stage]
    stages: list[Stage]
    issues: list[StageOrderIssueSchema]

    @classmethod
    def of(cls, ordered: OrderedStages) -> Self:
        """Build the schema of an order and its issues.

        :param ordered: The order and its issues.
        :type ordered: OrderedStages
        :returns: The schema.
        :rtype: Self
        """
        return cls(
            image=list(ordered.order.image),
            stages=list(ordered.order.stages),
            issues=[StageOrderIssueSchema.model_validate(issue) for issue in ordered.issues],
        )
