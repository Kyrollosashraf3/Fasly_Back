"""The feature catalogue a SaaS plan is built from.

One entry per capability the platform sells. The keys are the contract with
the React app: a plan lists keys, the UI hides the matching buttons and routes
when a church's plan does not carry that key.
"""

FEATURES: tuple[tuple[str, str, str], ...] = (
    ("people", "الشعب والأولاد", "سجل موحد للأولاد والخدام وبياناتهم"),
    ("attendance", "الحضور والغياب", "تسجيل حضور الجمعة والقداس ومتابعة المواظبة"),
    ("follow_up", "الافتقاد", "افتقاد أسبوعي وخطة زيارات للبيوت"),
    ("groups", "مجموعات الافتقاد", "تقسيم الأولاد على الخدام"),
    ("teams", "الفرق", "فرق الفصل والمسابقات الجماعية"),
    ("visits", "مواعيد الاعتراف", "حجز المواعيد وتسجيل الاعتراف"),
    ("trips", "الرحلات", "رحلات الأولاد ورحلات الخدام والحسابات"),
    ("tasks", "المسابقات والتسميع", "مسابقات الفقرات وتسجيل التسميع والطايو"),
    ("tokens", "الطايو والمحافظ", "محافظ الأولاد وطايو الفرق وحد الفصل"),
    ("inventory", "وسائل الإيضاح", "مخزن الوسائل والطلبات والتسليمات"),
    ("lessons", "الفقرات والخطط", "مكتبة الفقرات وتوزيعها على الفصول"),
    ("references", "المراجع", "فولدرات وملفات حسب الفصول"),
    ("promotions", "الترقية السنوية", "ترقية الأولاد وإقفال تعيينات الخدام"),
    ("dashboards", "التحليلات والتقارير", "لوحات أداء الأولاد والخدام والافتقاد"),
    ("notifications", "الإشعارات", "إرسال إشعارات لموبايلات الخدام"),
    ("reveal", "اكشفلي", "اختيار عشوائي للأولاد"),
    ("birthdays", "أعياد الميلاد", "مناسبات الأولاد في الشهر القادم"),
)

FEATURE_KEYS: tuple[str, ...] = tuple(key for key, _, _ in FEATURES)
FEATURE_LABELS: dict[str, str] = {key: label for key, label, _ in FEATURES}
FEATURE_NOTES: dict[str, str] = {key: note for key, _, note in FEATURES}


def clean_features(values: list[str] | None) -> list[str]:
    """Keep only known keys, once each, in catalogue order."""
    wanted = set(values or [])
    return [key for key in FEATURE_KEYS if key in wanted]
