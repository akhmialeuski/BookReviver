"""Recipes and recipe profiles: the ordered steps a stage runs on one kind of page."""

import enum
from typing import TYPE_CHECKING, Any, Self
from uuid import UUID, uuid4

from attrs import evolve, field, frozen, validators

from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.ids import StepId
from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from bookreviver.domain.ids import RecipeId, RecipeProfileId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import RecipeKind
    from bookreviver.domain.stages import Stage


class OrderMode(LabeledStrEnum):
    """How strictly the order of the steps of a recipe is kept when the recipe is saved.

    The usual order refuses a step that stands where it cannot work and steps without a switched-on step every recipe of
    the stage keeps, and the free order saves both, with a warning. A step that stands off its usual place is never
    refused, whatever the mode.
    """

    USUAL = 'usual', 'Usual order'
    FREE = 'free', 'Free order'


class ProfileFileVersion(enum.IntEnum):
    """The versions of the format a recipe profile is written to a file in, so a later format can read an older file.

    The second version has no condition on a step, which the first wrote as ``applies_to``. In the third the type of
    the page belongs to the step that measures it, which the first two left to the step that lays out the margins.
    """

    V1 = 1
    V2 = 2
    V3 = 3


class StepField(LabeledStrEnum):
    """Keys of a step of a recipe in the JSON it is stored as, in a recipe row and in the parameters of a job."""

    PROCESSOR_KEY = 'processor_key', 'Key of the processor that runs the step'
    PARAMS = 'params', 'Parameters the processor runs with'
    ENABLED = 'enabled', 'Whether a run and a preview run the step'
    STEP_ID = 'step_id', 'Identifier of the step, which stays as the step moves and is saved'


@frozen(kw_only=True)
class Step:
    """One step of a recipe: a processor and the parameters it runs with.

    The processor key is not unique in a recipe, since a processor may be added twice with other parameters, so the step
    has an identifier of its own. A manual edit belongs to it, and it stays as the step is moved, saved or kept in a
    profile.

    :ivar processor_key: Key of the processor, such as ``geometry.deskew``.
    :ivar params: Parameters of the step, following the processor's JSON Schema.
    :ivar enabled: Whether a run and a preview run the step. A step that is off stays in the recipe with its parameters,
                   so switching it on again loses nothing.
    :ivar step_id: Identifier of the step, made when the step is added, unique in the book.
    :ivar origin_step_id: The step of a profile this step was made from, or None. It tells where the step came from
                          and is no part of what the step does, so two steps that differ only in it are equal. A recipe
                          stores it when the step is first added and keeps it as the step moves and changes.
    """

    processor_key: str = field(validator=validators.min_len(1))
    params: MetadataMap = field(factory=dict)
    enabled: bool = True
    step_id: StepId = field(factory=lambda: StepId(uuid4()))
    origin_step_id: StepId | None = field(default=None, eq=False)

    def to_map(self) -> dict[str, Any]:
        """Return the step as the JSON object a recipe and the parameters of a job store.

        :returns: The processor key, the parameters, whether the step is on and its identifier.
        :rtype: dict[str, Any]
        """
        return {
            StepField.PROCESSOR_KEY: self.processor_key,
            StepField.PARAMS: dict(self.params),
            StepField.ENABLED: self.enabled,
            StepField.STEP_ID: str(self.step_id),
        }

    @classmethod
    def from_map(cls, stored: MetadataMap) -> Self:
        """Read the step from the JSON object ``to_map`` wrote.

        A step stored before the switch existed has no ``enabled`` key and is on, as every step was. One stored before
        the identifier existed has no ``step_id`` and gets a new one. The migration of the recipes gives the stored
        steps their identifiers, so only the parameters of a job queued before it can lack one.

        :param stored: The stored object.
        :type stored: MetadataMap
        :returns: The step.
        :rtype: Self
        :raises KeyError: If the object has no processor key or no parameters.
        :raises ValueError: If the identifier is not valid.
        """
        step_id = stored.get(StepField.STEP_ID)
        return cls(
            processor_key=stored[StepField.PROCESSOR_KEY],
            params=stored[StepField.PARAMS],
            enabled=stored.get(StepField.ENABLED, True),
            step_id=StepId(uuid4() if step_id is None else UUID(step_id)),
        )


def _steps_tuple(steps: list[Step] | tuple[Step, ...]) -> tuple[Step, ...]:
    """Keep the steps of a draft as a tuple, whatever sequence they were given in.

    attrs reads the signature of a converter when it builds the class, so the annotation names only types that exist
    at runtime.

    :param steps: The steps.
    :type steps: list[Step] | tuple[Step, ...]
    :returns: The steps as a tuple.
    :rtype: tuple[Step, ...]
    """
    return tuple(steps)


@frozen(kw_only=True)
class RecipeDraft:
    """The steps of a recipe as a user gives them, with the order they are to be kept in.

    :ivar steps: The steps in the order they run, not yet checked against their processors.
    :ivar order: Whether a step that stands where it cannot work, or the lack of a step every recipe keeps, is refused
                 or only warned of.
    :ivar profile_id: The profile the steps come from, which a recipe made from the draft is linked to. A recipe that
                      is rewritten keeps the link it has, and a profile ignores it.
    """

    steps: tuple[Step, ...] = field(converter=_steps_tuple)
    order: OrderMode = OrderMode.USUAL
    profile_id: RecipeProfileId | None = None


@frozen(kw_only=True)
class ProfileDraft(RecipeDraft):
    """The name and the steps of a recipe profile as a user gives them.

    :ivar name: Name the user sees.
    """

    name: str = field(validator=validators.min_len(1))


@frozen(kw_only=True)
class StepTypeChange:
    """The replacement of the type of a step, which every recipe of its stage that holds the step takes.

    :ivar step_id: The step, which keeps its identifier and its place in each recipe.
    :ivar processor_key: Key of the processor that becomes the type of the step.
    :ivar params: The parameters the step runs with under the new type in each recipe that holds it, by recipe.
    :ivar moment: When the type is replaced, which the recipes take as the time they last changed.
    """

    step_id: StepId
    processor_key: str = field(validator=validators.min_len(1))
    params: Mapping[RecipeId, MetadataMap]
    moment: datetime


@frozen
class RecipeStepKey:
    """The address of a step in a recipe: the stage, the recipe and the step, which a use case takes as one value.

    :ivar stage: The stage of the recipe and of the step.
    :ivar recipe_id: Identifier of the recipe.
    :ivar step_id: Identifier of the step.
    """

    stage: Stage
    recipe_id: RecipeId
    step_id: StepId


@frozen
class RecipeKey:
    """The address of a recipe: the stage it belongs to and its identifier, which a use case takes as one value.

    :ivar stage: The stage of the recipe.
    :ivar recipe_id: Identifier of the recipe.
    """

    stage: Stage
    recipe_id: RecipeId


@frozen(kw_only=True)
class Recipe:
    """The ordered steps of one stage for one kind of page, saved in a book.

    A stage that has recipes has exactly one for each ``RecipeKind``, and a page is processed by the recipe of its kind.
    The name of a recipe is the label of its kind.

    :ivar id: Identifier of the recipe.
    :ivar stage: Stage the recipe processes.
    :ivar kind: Kind of the pages the recipe processes, which is unique among the recipes of the stage.
    :ivar steps: The steps in the order they run, each a processor with its parameters.
    :ivar profile_id: The profile of the book the recipe was made from, or None for a recipe that was not. The steps
                      may have changed since, and the link survives that, so the book can tell how it differs from
                      the profile. Deleting the profile clears it.
    :ivar created_at: When the recipe was created.
    :ivar updated_at: When the recipe was last changed.
    """

    id: RecipeId
    stage: Stage
    kind: RecipeKind
    steps: tuple[Step, ...]
    profile_id: RecipeProfileId | None = None
    created_at: datetime
    updated_at: datetime

    @property
    def enabled_steps(self) -> tuple[Step, ...]:
        """The steps a run and a preview run, in order, which leaves out the ones switched off."""
        return tuple(step for step in self.steps if step.enabled)

    def place_of(self, step_id: StepId) -> int | None:
        """Give the place of a step among the steps that are on, which is where its version stands in a chain.

        Every step that is on stores one version that reads the one before it, so the place of a step in the chain of a
        page is the number of steps that are on before it.

        :param step_id: The step.
        :type step_id: StepId
        :returns: The place, from zero, or None when the recipe has no such step or has it switched off.
        :rtype: int | None
        """
        return next((place for place, step in enumerate(self.enabled_steps) if step.step_id == step_id), None)

    def index_of(self, step_id: StepId) -> int | None:
        """Give the index of a step in the recipe, which is computed in passing and never stored.

        :param step_id: The step.
        :type step_id: StepId
        :returns: The index, from zero, or None when the recipe has no such step.
        :rtype: int | None
        """
        return next((index for index, step in enumerate(self.steps) if step.step_id == step_id), None)

    def checked(self, check: Callable[[Step], Step]) -> Self:
        """Give the recipe with every step as a check gives it, and a step the check refuses as stored.

        A run and the freshness of a stage read a stored recipe by this one rule, so they work out the same identifier
        of a version. A processor that gains a parameter after a recipe was saved leaves the stored step without it,
        which the check fills in, and a step whose processor is gone or refuses its parameters stays as stored, for the
        run to report.

        :param check: What gives a step with its parameters as its processor writes them now.
        :type check: Callable[[Step], Step]
        :returns: The recipe with the checked steps.
        :rtype: Self
        """
        steps: list[Step] = []
        for step in self.steps:
            try:
                steps.append(check(step))
            except NotFoundError, InvalidParametersError:
                steps.append(step)

        return evolve(self, steps=tuple(steps))

    def indexed_steps_through(self, through_step_id: StepId | None) -> tuple[tuple[int, Step], ...]:
        """Give the steps that are on up to one of them, each with its index in the recipe.

        A run of a stage names its last step once for the pages of every kind, so a recipe that does not hold the step
        runs every step that is on, as a run that names no step does.

        :param through_step_id: The last step to take, or None to take every step that is on.
        :type through_step_id: StepId | None
        :returns: The pairs of index and step in the order they run. Empty when every step up to the one named is off.
        :rtype: tuple[tuple[int, Step], ...]
        """
        last = None if through_step_id is None else self.index_of(through_step_id)
        if last is None:
            last = len(self.steps)
        return tuple((index, step) for index, step in enumerate(self.steps) if step.enabled and index <= last)

    def holds(self, step_id: StepId) -> bool:
        """Tell whether the recipe holds a step.

        :param step_id: The step.
        :type step_id: StepId
        :returns: Whether one of the steps of the recipe is the step.
        :rtype: bool
        """
        return self.index_of(step_id) is not None

    def stopped_at(self, through_step_id: StepId | None) -> StepId | None:
        """Tell where a run through one step stops when that is short of the last step that is on.

        :param through_step_id: The last step to run, or None for every step that is on, as for a step the recipe does
                                not hold.
        :type through_step_id: StepId | None
        :returns: The last step that run makes, or None when it makes the last step that is on, or none.
        :rtype: StepId | None
        """
        reached = self.indexed_steps_through(through_step_id)
        every = self.indexed_steps_through(None)
        if not reached or reached[-1] == every[-1]:
            return None
        return reached[-1][1].step_id


@frozen(kw_only=True)
class RecipeProfile:
    """The steps of a recipe of one stage that are saved in a book, to apply to its recipes.

    A profile belongs to one book, like the recipes made from it, so a book that is set up once can be set up again by
    applying the profile to another recipe of it. A profile reaches another book only as a file. The steps keep their
    order, their parameters and their ``enabled`` switch.

    :ivar id: Identifier of the profile.
    :ivar stage: Stage whose recipes the profile can be applied to.
    :ivar name: Name the user sees, such as ``Photographed book``.
    :ivar steps: The steps in the order they run, each a processor with its parameters.
    :ivar order: Whether the steps were saved in the usual order, which refuses a step where it cannot work and steps
                 without a step every recipe keeps, or in the free order, which saves both with a warning. A recipe
                 made from the profile starts in this mode.
    :ivar created_at: When the profile was saved.
    :ivar updated_at: When the profile was last changed.
    """

    id: RecipeProfileId
    stage: Stage
    name: str = field(validator=validators.min_len(1))
    steps: tuple[Step, ...]
    order: OrderMode = OrderMode.USUAL
    created_at: datetime
    updated_at: datetime
