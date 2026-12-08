"""lessons HTTP routes — one router per entity, composed here."""

from fastapi import APIRouter

from . import types

from . import lessons

from . import assignments

from . import plan

from . import missions

from . import excel

router = APIRouter()

router.include_router(types.router)

router.include_router(lessons.router)

router.include_router(assignments.router)

router.include_router(plan.router)

router.include_router(missions.router)

router.include_router(excel.router)
