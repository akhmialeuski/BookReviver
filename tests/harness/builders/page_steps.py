"""The address a request names a step on a page by, built from the key the tests keep the step under."""

from typing import TYPE_CHECKING

from bookreviver.domain.page_steps import PageStepAddress

if TYPE_CHECKING:
    from bookreviver.domain.page_steps import PageStepKey


def address_of(key: PageStepKey) -> PageStepAddress:
    """Name a step on a page the way a request does, by the page and the step without its stage.

    :param key: The page, the stage and the step.
    :type key: PageStepKey
    :returns: The page and the step.
    :rtype: PageStepAddress
    """
    return PageStepAddress(key.page_id, key.step_id)
