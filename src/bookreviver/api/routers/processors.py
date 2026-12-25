"""The catalogue of processors: what a recipe can be made of, and the form of each one's parameters.

``GET /processors`` lists the processors the application can run, each with the JSON Schema of its parameters,
from which the interface builds the settings form, and ``GET /processors/{key}/models`` lists the models a step of one
of them can choose, with whether each is ready on this machine for the signed-in account. The catalogue is the same for
every account, so the routes ask for no book, and only the guard of the API keeps out a caller who is not signed in.
"""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Path
from fastapi_pagination import Page, Params

from bookreviver.api.access import AccessDep
from bookreviver.api.pagination import Pager
from bookreviver.api.schemas.processing import ModelChoiceSchema, ProcessorSchema
from bookreviver.domain.processors import ProcessorSpec
from bookreviver.domain.slices import Slice
from bookreviver.services.model_installs import ModelInstalls
from bookreviver.services.processing import ProcessingService

router = APIRouter(prefix='/processors', tags=['processors'], route_class=DishkaRoute)


@router.get('')
async def list_processors(
    params: Annotated[Params, Depends()], processing: FromDishka[ProcessingService]
) -> Page[ProcessorSchema]:
    """List the processors a recipe can use, by key, each with the JSON Schema of its parameters.

    \N{FORM FEED}
    :param params: Page number and size from the query.
    :type params: Params
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: One page of the processors.
    :rtype: Page[ProcessorSchema]
    """
    pager = Pager[ProcessorSpec, ProcessorSchema](params, ProcessorSchema.model_validate)
    specs = processing.processors()
    window = specs[pager.request.offset : pager.request.offset + pager.request.limit]
    return pager.page(Slice(items=window, total=len(specs)))


@router.get('/{key}/models')
async def list_models(
    access: AccessDep,
    key: Annotated[str, Path(description='Key of the processor', min_length=1)],
    models: FromDishka[ModelInstalls],
) -> list[ModelChoiceSchema]:
    """List the models a step of the processor can read with, with whether each is ready on this machine.

    A cloud model is ready when the signed-in account saved the key of its provider, and a local one when the server of
    the local models has it. A processor that reads with one model of its own answers 422, and an unknown one 404.

    \N{FORM FEED}
    :param access: Access of the signed-in account, whose keys of the providers decide the cloud models that are ready.
    :type access: Access
    :param key: Key of the processor.
    :type key: str
    :param models: Lister and installer of the models of the steps.
    :type models: ModelInstalls
    :returns: The models, in the order the parameters of the step offer them.
    :rtype: list[ModelChoiceSchema]
    """
    return [ModelChoiceSchema.model_validate(choice) for choice in await models.models(key, access.actor)]
