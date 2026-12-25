"""The keys of the cloud providers of models that the signed-in account saves in the settings of its account.

A step that asks a model of a cloud provider sends the key of the account that asked for its job. ``GET`` lists every
provider with whether the account saved a key of it, ``PUT`` saves the key of one provider in place of the one before,
and ``DELETE`` removes it. No answer holds a key: the key is written and never read back.

FastAPI publishes a route's docstring as the description of its operation, up to a form feed. Each route docstring
puts a form feed before its reST fields, so the parameter lists stay in the code and out of the OpenAPI schema.
"""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Body, Path, status

from bookreviver.api.access import AccessDep
from bookreviver.api.schemas.provider_keys import ProviderKeyBody, ProviderKeyStateSchema
from bookreviver.domain.processors import ModelProvider
from bookreviver.services.provider_keys import ProviderKeysService

PROVIDER_DESCRIPTION: str = 'Cloud provider of models'

router = APIRouter(prefix='/account/provider-keys', tags=['provider-keys'], route_class=DishkaRoute)


@router.get('')
async def list_provider_keys(access: AccessDep, keys: FromDishka[ProviderKeysService]) -> list[ProviderKeyStateSchema]:
    """List every cloud provider with whether the signed-in account saved a key of it, never the key.

    \N{FORM FEED}
    :param access: Access of the signed-in account, the owner of the keys.
    :type access: Access
    :param keys: Service of the keys of the providers of the request.
    :type keys: ProviderKeysService
    :returns: One state for each provider, in the order of the providers.
    :rtype: list[ProviderKeyStateSchema]
    """
    return [ProviderKeyStateSchema.model_validate(state) for state in await keys.states(access.actor)]


@router.put('/{provider}', status_code=status.HTTP_204_NO_CONTENT)
async def save_provider_key(
    access: AccessDep,
    provider: Annotated[ModelProvider, Path(description=PROVIDER_DESCRIPTION)],
    body: Annotated[ProviderKeyBody, Body()],
    keys: FromDishka[ProviderKeysService],
) -> None:
    """Save the key of a provider for the signed-in account, in place of the one saved before.

    The key is stored encrypted, and the answer has no body, so the key never comes back.

    \N{FORM FEED}
    :param access: Access of the signed-in account, the owner of the key.
    :type access: Access
    :param provider: The provider, from the path.
    :type provider: ModelProvider
    :param body: The key.
    :type body: ProviderKeyBody
    :param keys: Service of the keys of the providers of the request.
    :type keys: ProviderKeysService
    """
    await keys.save(access.actor, provider, body.key.get_secret_value())


@router.delete('/{provider}', status_code=status.HTTP_204_NO_CONTENT)
async def remove_provider_key(
    access: AccessDep,
    provider: Annotated[ModelProvider, Path(description=PROVIDER_DESCRIPTION)],
    keys: FromDishka[ProviderKeysService],
) -> None:
    """Remove the key of a provider the signed-in account saved, which changes nothing when it saved none.

    \N{FORM FEED}
    :param access: Access of the signed-in account, the owner of the key.
    :type access: Access
    :param provider: The provider, from the path.
    :type provider: ModelProvider
    :param keys: Service of the keys of the providers of the request.
    :type keys: ProviderKeysService
    """
    await keys.remove(access.actor, provider)
