"""The order of the steps of a recipe, as the processors ask for it in their specs.

A processor says where its step usually stands (``after``, ``before``) and where it must stand (``requires_after``)
relative to the steps of other processors. A step that stands off its usual place is a warning the interface shows, and
it may stay. A step that stands where it cannot work is refused when the recipe is saved, unless the recipe is saved in
the free order, which turns the refusal into the same kind of warning.

The rules name processors, and a recipe may hold two steps of one processor, so a rule is broken when any step of the
other processor stands on the wrong side, and the first such step is the one the issue names. A processor the catalogue
does not offer has no rules, and a rule that names one has nothing to compare with.

A processor may also say that every recipe of its stage keeps a step of it switched on (``required_in_recipe``), as
Margins does, since it sets the one page size of the book. A recipe without one is refused the same way, and the free
order turns that refusal into a warning too.
"""

from typing import TYPE_CHECKING

from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.processors import MissingStep, OrderIssue, OrderRuleKind
from bookreviver.domain.recipes import OrderMode

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from bookreviver.core.plugins import ProcessorCatalog
    from bookreviver.domain.recipes import Step
    from bookreviver.domain.stages import Stage


class RecipeOrder:
    """Finds the steps of a recipe that stand off their processors' places or that it goes without, and refuses them.

    A step where it cannot work and a step every recipe of the stage keeps that the recipe goes without are refused in
    the usual order, and a step off its usual place only reported.
    """

    def __init__(self, processors: ProcessorCatalog) -> None:
        """Read the rules from the specs of a catalogue.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        """
        self._specs = {spec.key: spec for spec in processors.specs()}

    def issues(self, steps: Sequence[Step]) -> tuple[OrderIssue, ...]:
        """Find the steps that stand where their processor does not want them.

        :param steps: The steps of a recipe in the order they run, whether they are on or off.
        :type steps: Sequence[Step]
        :returns: One issue for each broken rule of each step, in the order of the steps.
        :rtype: tuple[OrderIssue, ...]
        """
        places: dict[str, list[int]] = {}
        for index, step in enumerate(steps):
            places.setdefault(step.processor_key, []).append(index)
        found: list[OrderIssue] = []
        for index, step in enumerate(steps):
            if (spec := self._specs.get(step.processor_key)) is None:
                continue
            # Each kind of rule with whether the other step has to come first, so one that comes later breaks it
            for kind, rules, other_first in (
                (OrderRuleKind.USUAL, spec.after, True),
                (OrderRuleKind.REQUIRED, spec.requires_after, True),
                (OrderRuleKind.USUAL, spec.before, False),
            ):
                for rule in rules:
                    wrong = next(
                        (other for other in places.get(rule.processor_key, ()) if (other > index) == other_first),
                        None,
                    )
                    if wrong is not None:
                        found.append(
                            OrderIssue(
                                step_id=step.step_id,
                                processor_key=step.processor_key,
                                kind=kind,
                                other_step_id=steps[wrong].step_id,
                                other_key=rule.processor_key,
                                reason=rule.reason,
                            )
                        )
        return tuple(found)

    def missing(self, stage: Stage, steps: Sequence[Step]) -> tuple[MissingStep, ...]:
        """Find the processors every recipe of a stage keeps a step of, which the steps go without.

        :param stage: Stage the recipe processes.
        :type stage: Stage
        :param steps: The steps of a recipe, whether they are on or off. A step that is off does not count.
        :type steps: Sequence[Step]
        :returns: One entry for each such processor with no step switched on, in the order of the catalogue.
        :rtype: tuple[MissingStep, ...]
        """
        kept = {step.processor_key for step in steps if step.enabled}
        return tuple(
            MissingStep(processor_key=spec.key, reason=spec.required_in_recipe)
            for spec in self._specs.values()
            if spec.stage is stage and spec.required_in_recipe and spec.key not in kept
        )

    def enforce(self, stage: Stage, steps: Sequence[Step], order: OrderMode) -> None:
        """Refuse steps that stand where they cannot work or go without a step they must keep, unless the order is free.

        :param stage: Stage the recipe processes.
        :type stage: Stage
        :param steps: The steps of a recipe in the order they run.
        :type steps: Sequence[Step]
        :param order: Whether a required place or step is kept or only warned of.
        :type order: OrderMode
        :raises InvalidParametersError: If the order is the usual one and a step stands off a required place, or a
                                        required step is missing. The message gives the reason of each.
        """
        if order is OrderMode.FREE:
            return
        self._refuse(self.issues(steps), self.missing(stage, steps))

    def enforce_change(self, stage: Stage, before: Sequence[Step], after: Sequence[Step], order: OrderMode) -> None:
        """Refuse a change that puts a step where it cannot work or drops a step every recipe keeps, unless free.

        A required place the steps already break before the change is not counted, nor a required step they already go
        without, so a recipe saved in the free order can still be changed in the usual one, and only a change that makes
        the recipe worse is refused.

        :param stage: Stage the recipe processes.
        :type stage: Stage
        :param before: The steps of the recipe before the change, in the order they run.
        :type before: Sequence[Step]
        :param after: The steps after the change, in the order they run.
        :type after: Sequence[Step]
        :param order: Whether a required place or step is kept or only warned of.
        :type order: OrderMode
        :raises InvalidParametersError: If the order is the usual one and the change breaks a required place or drops
                                        a required step. The message gives the reason of each.
        """
        if order is OrderMode.FREE:
            return
        broken = {(issue.step_id, issue.other_step_id, issue.reason) for issue in self.issues(before)}
        gone = set(self.missing(stage, before))
        self._refuse(
            (issue for issue in self.issues(after) if (issue.step_id, issue.other_step_id, issue.reason) not in broken),
            (step for step in self.missing(stage, after) if step not in gone),
        )

    @staticmethod
    def _refuse(issues: Iterable[OrderIssue], missing: Iterable[MissingStep]) -> None:
        """Refuse the required places among some issues, and the required steps a recipe goes without.

        :param issues: Issues of the order of a recipe.
        :type issues: Iterable[OrderIssue]
        :param missing: Required steps the recipe goes without.
        :type missing: Iterable[MissingStep]
        :raises InvalidParametersError: If an issue is of a required place, or a step is missing. The message gives the
                                        reason of each.
        """
        reasons = dict.fromkeys(
            [
                *(issue.reason for issue in issues if issue.kind is OrderRuleKind.REQUIRED),
                *(step.reason for step in missing),
            ]
        )
        if reasons:
            raise InvalidParametersError(' '.join(reasons))
