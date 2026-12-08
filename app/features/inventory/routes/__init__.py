"""inventory HTTP routes — one router per entity, composed here."""

from fastapi import APIRouter

from . import categories

from . import locations

from . import items

from . import movements

from . import requests

from . import issues

from . import reports

router = APIRouter(prefix="/inventory")

router.include_router(categories.router)

router.include_router(locations.router)

router.include_router(items.router)

router.include_router(movements.router)

router.include_router(requests.router)

router.include_router(issues.router)

router.include_router(reports.router)
