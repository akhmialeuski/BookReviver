"""The routers of the API, most of them objects of the book, in the order the application includes them and where."""

from fastapi import APIRouter, Depends, FastAPI

from bookreviver.api.access import access
from bookreviver.api.routers import (
    books,
    editions,
    iiif,
    jobs,
    page_stages,
    page_steps,
    pages,
    pagination,
    places,
    processors,
    profiles,
    provider_keys,
    recipes,
    sources,
    stage_order,
    stages,
    steps,
    versions,
)

# Every one of these is mounted under the guard that refuses a request without a session. A router below the books is
# one object of the tree of the book, and its routes are the actions on that object
GUARDED_ROUTERS = (
    books.router,
    sources.router,
    pages.router,
    pagination.router,
    stages.router,
    stage_order.router,
    places.router,
    recipes.router,
    steps.router,
    page_stages.router,
    page_steps.router,
    versions.router,
    profiles.router,
    editions.router,
    processors.router,
    jobs.router,
    provider_keys.router,
)
# Served to anyone who holds the address
PUBLIC_ROUTERS = (iiif.router,)
# Every endpoint lives below this prefix
API_PREFIX: str = '/api/v1'


def mount_api(app: FastAPI, account_routes: APIRouter) -> None:
    """Mount every router of the API below the prefix, the guarded ones behind the check of the session.

    The guard is a dependency of the router they are all mounted on, so a route that declares nothing is still refused
    without a session. The routes of sign-in and of the signed-in account, which the application builds from its
    settings, are mounted beside the public routers, outside the guard.

    :param app: The application to mount the routers on.
    :type app: FastAPI
    :param account_routes: The routes of sign-in, registration and the signed-in account.
    :type account_routes: APIRouter
    """
    guarded = APIRouter(prefix=API_PREFIX, dependencies=[Depends(access)])
    for router in GUARDED_ROUTERS:
        guarded.include_router(router)
    public = APIRouter(prefix=API_PREFIX)
    for router in PUBLIC_ROUTERS:
        public.include_router(router)
    public.include_router(account_routes)
    app.include_router(guarded)
    app.include_router(public)
