"""Every router the app mounts - one module per domain."""

from app.features.attendance.routes import router as attendance_router
from app.features.user.routes import router as auth_router
from app.routes.base import router as base_router
from app.features.church.routes import router as churches_router
from app.features.school_class.routes import router as classes_router
from app.features.dashboard.routes import router as dashboard_router
from app.features.follow_up.routes import router as follow_ups_router
from app.features.group.routes import router as groups_router
from app.features.location.routes import router as locations_router
from app.features.notification.routes import router as notifications_router
from app.features.person.routes import router as persons_router
from app.features.role.routes import router as roles_router
from app.features.subscription.routes import router as subscriptions_router
from app.features.team.routes.team import router as teams_router
from app.features.team.routes.team_member import router as team_members_router
from app.features.task_value.routes import router as task_values_router
from app.features.task.routes import router as tasks_router
from app.features.teacher_check.routes import router as teacher_checks_router
from app.features.trip_attendance.routes import router as trip_attendance_router
from app.features.trip.routes import router as trips_router
from app.features.user_assignment.routes import router as user_assignments_router
from app.features.visits.routes import router as visits_router
from app.features.inventory.routes import router as inventory_router
from app.features.lessons.routes import router as lessons_router
from app.features.image.routes import router as images_router
from app.features.reference.routes import router as references_router
from app.features.promotion.routes import (
    promotions_router,
    service_years_router,
)
from app.features.wallet.routes import boy_router, router as wallet_router
from app.features.face.routes import router as face_router
from app.features.saas.routes import router as saas_router

__all__ = [
    "base_router",
    "auth_router",
    "classes_router",
    "churches_router",
    "attendance_router",
    "follow_ups_router",
    "groups_router",
    "locations_router",
    "subscriptions_router",
    "teams_router",
    "team_members_router",
    "notifications_router",
    "persons_router",
    "roles_router",
    "teacher_checks_router",
    "trips_router",
    "trip_attendance_router",
    "tasks_router",
    "task_values_router",
    "user_assignments_router",
    "dashboard_router",
    "visits_router",
    "inventory_router",
    "lessons_router",
    "images_router",
    "references_router",
    "service_years_router",
    "promotions_router",
    "wallet_router",
    "boy_router",
    "face_router",
    "saas_router",
]
