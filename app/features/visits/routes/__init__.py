"""visits HTTP routes — one router per entity, composed here."""

from fastapi import APIRouter

from . import fathers

from . import slots

from . import requests

from . import visits

router = APIRouter()

router.include_router(fathers.router)

router.include_router(slots.router)

router.include_router(requests.router)

router.include_router(visits.router)
