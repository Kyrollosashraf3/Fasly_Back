"""Lazy exports for ORM models housed in feature packages."""

from importlib import import_module

_MODEL_MODULES = {
    "Attend": "app.features.attendance.models.attend",
    "Church": "app.features.church.models.church",
    "FollowUp": "app.features.follow_up.models.follow_up",
    "Group": "app.features.group.models.group",
    "NotificationInbox": "app.features.notification.models.notification_inbox",
    "NotificationLog": "app.features.notification.models.notification_log",
    "Person": "app.features.person.models.person",
    "PushDevice": "app.features.notification.models.push_device",
    "Role": "app.features.role.models.role",
    "SchoolClass": "app.features.school_class.models.school_class",
    "Subscription": "app.features.subscription.models.subscription",
    "Team": "app.features.team.models.team",
    "TeamAssignment": "app.features.team.models.team_assignment",
    "Task": "app.features.task.models.task",
    "TaskValue": "app.features.task_value.models.task_value",
    "TeacherCheck": "app.features.teacher_check.models.teacher_check",
    "Trip": "app.features.trip.models.trip",
    "TripAssignment": "app.features.trip.models.trip_assignment",
    "TripAttendance": "app.features.trip_attendance.models.trip_attendance",
    "User": "app.features.user.models.user",
    "UserAssignment": "app.features.user_assignment.models.user_assignment",
    "Visit": "app.features.visits.models.visit",
    "VisitRequest": "app.features.visits.models.visit_req",
    "VisitTimeSheet": "app.features.visits.models.visit_time_sheet",
    "InventoryCategory": "app.features.inventory.models.category",
    "InventoryItem": "app.features.inventory.models.item",
    "InventoryMovement": "app.features.inventory.models.movement",
    "InventoryRequest": "app.features.inventory.models.request",
    "InventoryRequestLine": "app.features.inventory.models.request",
    "InventoryIssue": "app.features.inventory.models.issue",
    "InventoryIssueLine": "app.features.inventory.models.issue",
    "Image": "app.features.image.models.image",
    "ReferenceFolder": "app.features.reference.models.reference",
    "ReferenceFolderClass": "app.features.reference.models.reference",
    "ServiceYear": "app.features.promotion.models",
    "PromotionBatch": "app.features.promotion.models",
    "GeneralAdminClass": "app.features.school_class.models.general_admin_class",
    "BoyWallet": "app.features.wallet.models",
    "WalletTransaction": "app.features.wallet.models",
    "ClassTokenBudget": "app.features.wallet.models",
    "TeamTokenEntry": "app.features.wallet.models",
}


def __getattr__(name: str):
    module_name = _MODEL_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


__all__ = list(_MODEL_MODULES)
