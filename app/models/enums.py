from enum import Enum


class RoleEnum(str, Enum):
    """What an account is allowed to see.

    USER        -> a boy in the service: his own data only.
    TEACHER     -> a servant: his own follow-ups and performance only - and he can add new boy or edit boys of his class - take attend for class.
    ADMIN       -> a class amin: the servants and boys of his class.
    GENERAL_ADMIN
                  -> a stage amin: the servants and boys of a group of classes
                     (the group is written on his servant row in
                     ``general_admin_classes``, so the classes follow him even
                     if his login's phone changes).
    ABONA       -> the church amin (أبونا): every class and stage **in his own
                  church only**. He cannot see another tenant's data.
    SUPER_ADMIN -> the platform owner (developer): every church.
    """

    USER = "user"
    TEACHER = "teacher"
    ADMIN = "admin"
    GENERAL_ADMIN = "general_admin"
    ABONA = "abona"
    SUPER_ADMIN = "super_admin"
    ASSISTANT = "assistant"
    INVENTORY_ASSISTANT = "inventory_assistant"

ROLE_ENUM_NAME = "role_enum"
SUBSCRIPTION_TYPE_ENUM_NAME = "subscription_type_enum"
VISIT_REQ_STATUS_ENUM_NAME = "visit_req_status"

###########################


class GenderEnum(str, Enum):
    """Gender of a boy."""

    MALE = "m"
    FEMALE = "f"

GENDER_ENUM_NAME = "gender_enum"

###########################


class FollowEnum(str, Enum):
    """Result of a servant's weekly follow-up contact with a boy."""

    CALL = "call"
    VISIT = "visit"
    WHATSAPP = "whatsapp"
    NO_ANSWER = "no_answer"
    OTHER = "other"

FOLLOW_ENUM_NAME = "follow_enum"


#: Labels for the existing ``FollowEnum`` - the *only* follow-up type, stored
#: on ``follow_ups.status``. The location button may write one of these into
#: that table; coordinates themselves live on ``boys``.
FOLLOW_STATUS_LABELS: dict[FollowEnum, str] = {
    FollowEnum.CALL: "تليفون",
    FollowEnum.VISIT: "زيارة",
    FollowEnum.WHATSAPP: "واتساب",
    FollowEnum.NO_ANSWER: "مفيش رد",
    FollowEnum.OTHER: "أخرى",
}

###########################


class FatherEnum(str, Enum):
    """ابونا الاعتراف الخاص بالولد (optional)."""
    KIERLOS = "ابونا كيرلس روماني"
    ARSANIOUS = "ابونا ارسانيوس عزت"
    FAMES = "ابونا فام عبدالمسيح"

FATHER_ENUM_NAME = "father_enum"


class SubscriptionTypeEnum(str, Enum):
    """نوع الحركة المالية للولد في الرحلة."""
    CHARGE = "charge"    # مصروف (دفع)
    RECOVER = "recover"  # استرداد (رد)


class VisitReqStatus(str, Enum):
    """حالة طلب حجز ميعاد اعتراف.

    ``pending`` بيحجز الميعاد فورًا. ``approved`` بيأكده. ``rejected`` و
    ``cancelled`` نهائيين وبيرجّعوا الميعاد للمتاح.
    """

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class SkillEnum(str, Enum):
    """مهارات الولد - predefined skills  'أخرى'."""
    ACTING = "تمثيل"
    DRAWING = "رسم"
    COLORING = "تلوين"
    PLAYING = "عزف"
    DECOR = "ديكور"
    PROGRAMMING = "برمجة"
    GRAPHIC_DESIGN = "تصميم جرافيك"
    EXCEL = "اكسيل"
    COMPUTER = "كمبيوتر"
    COMPOSITION = "تأليف"
    OTHER = "أخرى"

SKILL_ENUM_NAME = "skill_enum"


class InvMovementType(str, Enum):
    IN = "in"
    OUT = "out"
    RETURN = "return"
    WRITE_OFF = "write_off"
    ADJUST = "adjust"


class InvRequestStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


ROLE_ENUM_NAME = "role_enum"
SUBSCRIPTION_TYPE_ENUM_NAME = "subscription_type_enum"
 
