"""بيانات تجربة لوسائل الإيضاح (المخزن) والفقرات.

    python seed_inv.py

بيمشي على الكنيسة الافتراضية (أول كنيسة نشطة) وبيملأ:

* الأماكن  ``inv_locations``
* التصنيفات ``inv_categories``
* الأصناف  ``inv_items``
* الحركات  ``inv_movements`` (وارد / صادر / مرتجع / إتلاف / تسوية)
* الطلبات  ``inv_requests`` + ``inv_request_lines``
  (معلّق فيه سطر «صنف مش موجود»، معتمد جزئيًا، مرفوض، وخلص)
* التسليم  ``inv_issues`` + ``inv_issue_lines``
* الفقرات  ``lesson`` + ``lesson_assign`` + ``mission``

كل حاجة بتتدارى بالاسم أو بالنوع قبل الكتابة، فتشغيله أكتر من مرة
مش بيكرر داتا. الحركات والطلبات والتسليم بيتعملوا مرة واحدة بس
(لو فيه حركات في الكنيسة بيتخطّوا).

حسابات الخدام اللي بيتعملوا كلهم بكلمة سر ``123456``.
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.auth.security import get_password_hash  # noqa: E402
from app.db.database import SessionLocal, create_tables  # noqa: E402
from app.features.church.models.church import Church  # noqa: E402
from app.features.inventory.models import (  # noqa: E402
    InventoryCategory,
    InventoryIssue,
    InventoryIssueLine,
    InventoryItem,
    InventoryLocation,
    InventoryMovement,
    InventoryRequest,
    InventoryRequestLine,
)
from app.features.lessons.models import (  # noqa: E402
    Lesson,
    LessonAssign,
    Mission,
)
from app.features.person.models.person import Person  # noqa: E402
from app.features.role.models.role import Role  # noqa: E402
from app.features.school_class.models.school_class import SchoolClass  # noqa: E402
from app.features.user.models.user import User  # noqa: E402
from app.features.user_assignment.models.user_assignment import (  # noqa: E402
    UserAssignment,
)
from app.models.enums import (  # noqa: E402
    GenderEnum,
    InvMovementType,
    InvRequestStatus,
    RoleEnum,
)

CAIRO = ZoneInfo("Africa/Cairo")

#: كلمة سر كل الحسابات اللي بيعملها السكربت.
DEMO_PASSWORD = "123456"

CATEGORIES = (
    "كيميا",
    "أدوات كهرباء",
    "وسائل تعليمية",
    "أدوات مكتبية",
    "نظافة",
)

#: (اسم المكان، ملاحظة)
LOCATIONS = (
    ("رف A - يمين", "أرفف قابلة للدوران أمام الباب"),
    ("رف B - شمال", "أدوات كهرباء ومعدات"),
    ("رف C - وسائل تعليمية", "مجسمات ووسائل الحصص"),
    ("دولاب الزجاج", "أدوات معمل كيميائية قابلة للكسر"),
    ("مخزن فرعي - الدور التاني", "الفائض والكميات الكبيرة"),
)

#: أصناف مبدئية: (الاسم، التصنيف، الوحدة، مرتجع؟، حد النواقص، المكان، رصيد افتتاحي)
ITEMS = (
    ("مجسم الهيكل", "وسائل تعليمية", "قطعة", True, 2, "رف C - وسائل تعليمية", 5),
    ("أنبوبة اختبار", "كيميا", "قطعة", True, 3, "دولاب الزجاج", 12),
    ("فينول فيثالين", "كيميا", "ازازة", False, 2, "دولاب الزجاج", 6),
    ("كابل كهرباء 2 متر", "أدوات كهرباء", "متر", False, 5, "رف B - شمال", 30),
    ("لمبة LED 9 وات", "أدوات كهرباء", "قطعة", False, 4, "رف B - شمال", 10),
    ("ألوان خشبية 12 لون", "أدوات مكتبية", "علبة", False, 3, "رف A - يمين", 8),
    ("ورق مقوى A4", "أدوات مكتبية", "رزمة", False, 2, "رف A - يمين", 4),
    ("مقص طلاب", "أدوات مكتبية", "قطعة", True, 5, "رف A - يمين", 20),
    ("قفازات لاتكس", "نظافة", "علبة", False, 2, "مخزن فرعي - الدور التاني", 3),
    ("صابون سائل", "نظافة", "ازازة", False, 3, "مخزن فرعي - الدور التاني", 2),
)

#: الفقرات الثابتة الأسبوعية: (النوع، العنوان، المرجع، المدة، يوم الأسبوع، الترتيب)
CONSTANT_LESSONS = (
    ("كتاب مقدس", "قصة يوسف - مقدمة", "تكوين 37", 20, 5, 10),
    ("عقيدة", "الثالوث القدوس", "اللاهوت المقارن", 15, 5, 20),
    ("طقس", "شرح القداس الإلهي", "الطقس القبطي", 15, 5, 30),
    ("ألعاب", "ألعاب حركية ومسابقات", "دليل الألعاب", 10, 5, 40),
)

#: فقرات المكتبة (متحركة) — مش بتتوزع تلقائيًا.
DYNAMIC_LESSONS = (
    ("عمل فني", "رسم قصة يونان", 25, "علبة ألوان + ورق"),
    ("فيديو", "فيلم قصير عن خدمة الخدام", 10, "لابتوب + بروجيكتور"),
    ("سلوك", "درس الأمانة", 20, "تحضير سؤال وجواب"),
)

#: الكلمات اللي ممكن تظهر في العناوين عشان الفرونت يلاقي كل الأنواع.
CLASS_NAMES = ("أولي ابتدائي", "تانية ابتدائي")

#: خدام بيتعملوا لتوزيع الفقرات: (الاسم، الموبايل)
TEACHERS = (
    ("مينا فوزي عزيز", "01221000001"),
    ("بيشوي صبري حنا", "01221000002"),
)

#: أولاد للتسليم: (الاسم، الموبايل)
BOYS = (
    ("آدم أحمد محمود", "01222000001"),
    ("أمير محمد حسن", "01222000002"),
)


def _now() -> datetime:
    return datetime.now(CAIRO)


def _next_weekday(day: date, weekday: int) -> date:
    """أقرب يوم بالأسبوع المطلوب (1=الاتنين ... 5=الجمعة) من ``day`` أو بعده."""
    return day + timedelta(days=(weekday - day.isoweekday()) % 7)


class InventorySeeder:
    def __init__(self, db) -> None:
        self.db = db
        self.password_hash = get_password_hash(DEMO_PASSWORD)
        self.counts = {
            "locations": 0,
            "categories": 0,
            "items": 0,
            "movements": 0,
            "requests": 0,
            "request_lines": 0,
            "issues": 0,
            "issue_lines": 0,
            "lessons": 0,
            "assignments": 0,
            "missions": 0,
        }

    # ------------------------------------------------------------- covered?
    def already_has_movements(self, church: Church) -> bool:
        return (
            self.db.query(InventoryMovement.id)
            .filter(InventoryMovement.church_id == church.id)
            .first()
            is not None
        )

    # --------------------------------------------------------------- lookups
    def church(self) -> Church:
        church = (
            self.db.query(Church)
            .filter(Church.is_active.is_(True))
            .order_by(Church.id)
            .first()
        )
        if church is None:
            raise SystemExit(
                "مفيش كنيسة في النظام. شغّل السيرفر مرة الأول عشان الكنيسة الافتراضية تتعمل."
            )
        return church

    def role(self, name: str, description: str) -> Role:
        role = self.db.query(Role).filter(Role.name == name).first()
        if role is None:
            role = Role(name=name, description=description)
            self.db.add(role)
            self.db.flush()
        return role

    def category(self, church: Church, name: str) -> InventoryCategory:
        row = (
            self.db.query(InventoryCategory)
            .filter(
                InventoryCategory.church_id == church.id,
                InventoryCategory.name == name,
            )
            .first()
        )
        if row is None:
            row = InventoryCategory(church_id=church.id, name=name)
            self.db.add(row)
            self.db.flush()
            self.counts["categories"] += 1
        return row

    def location(self, church: Church, name: str, note: str) -> InventoryLocation:
        row = (
            self.db.query(InventoryLocation)
            .filter(
                InventoryLocation.church_id == church.id,
                InventoryLocation.name == name,
            )
            .first()
        )
        if row is None:
            row = InventoryLocation(church_id=church.id, name=name, note=note)
            self.db.add(row)
            self.db.flush()
            self.counts["locations"] += 1
        return row

    def person(self, church: Church, full_name: str, phone: str, **fields) -> Person:
        row = self.db.query(Person).filter(Person.phone == phone).first()
        if row is None:
            row = Person(
                church_id=church.id,
                full_name=full_name,
                phone=phone,
                gender=GenderEnum.MALE,
                zone=church.region,
                address=church.address,
                **fields,
            )
            self.db.add(row)
            self.db.flush()
        return row

    def account(self, church: Church, person: Person, role: RoleEnum) -> User:
        row = self.db.query(User).filter(User.phone == person.phone).first()
        if row is None:
            row = User(
                phone=person.phone,
                password_hash=self.password_hash,
                role=role,
                church_id=church.id,
                person_id=person.id,
            )
            self.db.add(row)
            self.db.flush()
        return row

    def user_assignment(
        self,
        church: Church,
        person: Person,
        role: Role,
        class_record: SchoolClass | None,
    ) -> UserAssignment:
        query = self.db.query(UserAssignment).filter(
            UserAssignment.person_id == person.id,
            UserAssignment.role_id == role.id,
            UserAssignment.church_id == church.id,
        )
        if class_record is None:
            query = query.filter(UserAssignment.class_id.is_(None))
        else:
            query = query.filter(UserAssignment.class_id == class_record.id)
        row = query.first()
        if row is None:
            row = UserAssignment(
                church_id=church.id,
                person_id=person.id,
                role_id=role.id,
                class_id=class_record.id if class_record is not None else None,
                is_active=True,
            )
            self.db.add(row)
            self.db.flush()
        elif not row.is_active:
            row.is_active = True
        return row

    def school_class(
        self, church: Church, name: str, academic_year: str
    ) -> SchoolClass:
        row = (
            self.db.query(SchoolClass)
            .filter(
                SchoolClass.church_id == church.id,
                SchoolClass.name == name,
            )
            .first()
        )
        if row is None:
            row = SchoolClass(
                church_id=church.id, name=name, academic_year=academic_year
            )
            self.db.add(row)
            self.db.flush()
        return row

    # ---------------------------------------------------------------- people
    def people(self, church: Church) -> dict:
        """الخدام والأولاد اللي الطلبات والتسليم والفقرات بتشير ليهم."""
        inventory_role = self.role(
            "inventory_assistant", "خادم وسائل الإيضاح"
        )
        teacher_role = self.role("TEACHER", "Servant / teacher in a class")

        staff_person = self.person(
            church, "ماريو سمير فؤاد", "01220000001", note="أمين مخزن وسائل الإيضاح"
        )
        staff = self.account(church, staff_person, RoleEnum.INVENTORY_ASSISTANT)
        self.user_assignment(church, staff_person, inventory_role, None)

        classes = []
        year_start = date.today().year if date.today().month >= 9 else date.today().year - 1
        academic_year = f"{year_start}/{year_start + 1}"
        for name in CLASS_NAMES:
            classes.append(self.school_class(church, name, academic_year))

        teachers = []
        for index, (name, phone) in enumerate(TEACHERS):
            person = self.person(church, name, phone)
            account = self.account(church, person, RoleEnum.TEACHER)
            assignment = self.user_assignment(
                church, person, teacher_role, classes[index % len(classes)]
            )
            teachers.append((person, account, assignment))

        boys = []
        for name, phone in BOYS:
            boys.append(self.person(church, name, phone))

        return {
            "staff": staff,
            "staff_person": staff_person,
            "classes": classes,
            "teachers": teachers,
            "boys": boys,
        }

    # -------------------------------------------------------------- inventory
    def seed_inventory(self, church: Church, people: dict) -> dict:
        staff = people["staff"]

        categories = {
            name: self.category(church, name) for name in CATEGORIES
        }
        locations = {
            name: self.location(church, name, note)
            for name, note in LOCATIONS
        }

        items: dict[str, InventoryItem] = {}
        for name, category, unit, returnable, threshold, location, _opening in ITEMS:
            item = (
                self.db.query(InventoryItem)
                .filter(
                    InventoryItem.church_id == church.id,
                    InventoryItem.name == name,
                )
                .first()
            )
            if item is None:
                item = InventoryItem(
                    church_id=church.id,
                    category_id=categories[category].id,
                    name=name,
                    unit=unit,
                    is_returnable=returnable,
                    low_stock_threshold=threshold,
                    location_id=locations[location].id,
                    location=location,
                    qty_on_hand=0,
                )
                self.db.add(item)
                self.db.flush()
                self.counts["items"] += 1
            items[name] = item

        if self.already_has_movements(church):
            # الحركات بتتكتب مرة واحدة: لو فيه حركة، الطلبات والتسليم موجودين.
            return {"items": items, "categories": categories, "locations": locations}

        opening = {spec[0]: spec[6] for spec in ITEMS}
        locations_by_item = {spec[0]: spec[5] for spec in ITEMS}
        for name, qty in opening.items():
            if qty <= 0:
                continue
            self.movement(
                church,
                items[name],
                InvMovementType.IN,
                qty,
                staff=staff,
                note="رصيد افتتاحي",
                location=locations[locations_by_item[name]],
            )

        # ---------------------------------------------------------- requests
        pending = self.request(
            church,
            staff,
            class_record=people["classes"][0],
            purpose="حصة الأحد - وسائل الدرس",
            needed_date=_now().date() + timedelta(days=3),
            status=InvRequestStatus.PENDING,
            lines=[
                ("أنبوبة اختبار", 4, "معمل الكيميا"),
                ("ورق مقوى A4", 2, None),
            ],
            custom_lines=[
                ("شرائح مجهرية", "علبة", "كيميا", 5, "مش موجودة في المخزن خالص"),
                ("طباشير ملون", "علبة", "أدوات مكتبية", 3, None),
            ],
        )

        approved = self.request(
            church,
            staff,
            class_record=people["classes"][0],
            purpose="وسائل حصة يوم الجمعة",
            needed_date=_now().date() + timedelta(days=2),
            status=InvRequestStatus.APPROVED,
            lines=[
                ("مجسم الهيكل", 3, "مجسم للحصة"),
                ("أنبوبة اختبار", 4, None),
            ],
        )

        self.request(
            church,
            staff,
            class_record=people["classes"][1],
            purpose="أدوات عمل فني",
            needed_date=_now().date() + timedelta(days=1),
            status=InvRequestStatus.REJECTED,
            reject_reason="الكمية المتاحة مش كفاية؛ اطلب تاني الأسبوع الجاي.",
            lines=[("ألوان خشبية 12 لون", 10, None)],
        )

        completed = self.request(
            church,
            staff,
            class_record=people["classes"][1],
            purpose="حصة الألوان",
            needed_date=_now().date() - timedelta(days=2),
            status=InvRequestStatus.COMPLETED,
            lines=[
                ("ألوان خشبية 12 لون", 2, None),
                ("ورق مقوى A4", 1, None),
            ],
        )
        # الطلب ده اتسلم بالكامل، فكل سطر معتمد بكميته المطلوبة.
        for line in completed.lines:
            line.qty_approved = line.qty_requested
        self.db.flush()

        self.request(
            church,
            staff,
            class_record=None,
            purpose="طلب اتلغى بعد ما اتغيرت الخطة",
            needed_date=_now().date() + timedelta(days=6),
            status=InvRequestStatus.CANCELLED,
            lines=[("لمبة LED 9 وات", 2, None)],
        )

        # الأصناف اللي اتقبلت في الطلب المعتمد.
        approved_lines = {
            line.item.name: line
            for line in self.db.query(InventoryRequestLine)
            .filter(InventoryRequestLine.request_id == approved.id)
            .all()
            if line.item is not None
        }
        approved_lines["مجسم الهيكل"].qty_approved = 2
        approved_lines["أنبوبة اختبار"].qty_approved = 3

        # ------------------------------------------------------------ issues
        issue_a = self.issue(
            church,
            staff,
            recipient=people["boys"][0],
            request=approved,
            expected_return_date=_now().date() + timedelta(days=7),
            note="لتلاميذ أولي ابتدائي - حصة الجمعة",
            lines=[
                (items["مجسم الهيكل"], 2, True, 1, 0, approved_lines["مجسم الهيكل"]),
                (items["أنبوبة اختبار"], 3, True, 1, 1, approved_lines["أنبوبة اختبار"]),
            ],
        )
        approved_lines["مجسم الهيكل"].qty_issued = 2
        approved_lines["أنبوبة اختبار"].qty_issued = 3

        issue_b = self.issue(
            church,
            staff,
            recipient=people["boys"][1],
            request=completed,
            expected_return_date=None,
            note="أدوات غير مرتجعة - حصة الألوان",
            lines=[
                (items["ألوان خشبية 12 لون"], 2, False, 0, 0, None),
                (items["ورق مقوى A4"], 1, False, 0, 0, None),
            ],
        )
        for line in issue_b.lines:
            request_lines = (
                self.db.query(InventoryRequestLine)
                .filter(
                    InventoryRequestLine.request_id == completed.id,
                    InventoryRequestLine.item_id == line.item_id,
                )
                .all()
            )
            for request_line in request_lines:
                request_line.qty_issued = request_line.qty_approved or line.qty

        self.issue(
            church,
            staff,
            recipient=people["boys"][0],
            request=None,
            expected_return_date=_now().date() + timedelta(days=3),
            note="مقص للأنشطة - بدون طلب",
            lines=[(items["مقص طلاب"], 4, True, 4, 0, None)],
        )

        # حركة إتلاف وحركة صادر بدون تسليم وحركة تسوية جرد.
        self.movement(
            church,
            items["فينول فيثالين"],
            InvMovementType.WRITE_OFF,
            -1,
            staff=staff,
            note="ازازة مكسورة أثناء النقل",
            location=locations["دولاب الزجاج"],
        )
        self.movement(
            church,
            items["قفازات لاتكس"],
            InvMovementType.OUT,
            -1,
            staff=staff,
            note="استخدام في تنظيف القاعة",
            person=people["boys"][1],
        )
        self.movement(
            church,
            items["صابون سائل"],
            InvMovementType.ADJUST,
            1,
            staff=staff,
            note="جرد: لقينا ازازة زيادة",
            location=locations["مخزن فرعي - الدور التاني"],
        )

        self.db.flush()
        return {
            "items": items,
            "categories": categories,
            "locations": locations,
            "approved_request": approved,
            "pending_request": pending,
            "issues": [issue_a, issue_b],
        }

    def movement(
        self,
        church: Church,
        item: InventoryItem,
        kind: InvMovementType,
        qty: int,
        *,
        staff: User,
        note: str | None = None,
        person: Person | None = None,
        location: InventoryLocation | None = None,
        issue_line: InventoryIssueLine | None = None,
    ) -> InventoryMovement:
        item.qty_on_hand = item.qty_on_hand + qty
        movement = InventoryMovement(
            church_id=church.id,
            item_id=item.id,
            type=kind,
            qty=qty,
            issue_line_id=issue_line.id if issue_line is not None else None,
            person_id=person.id if person is not None else None,
            location_id=location.id if location is not None else None,
            note=note,
            created_by=staff.id,
        )
        self.db.add(movement)
        self.db.flush()
        self.counts["movements"] += 1
        return movement

    def request(
        self,
        church: Church,
        staff: User,
        *,
        class_record: SchoolClass | None,
        purpose: str,
        needed_date: date,
        status: InvRequestStatus,
        lines: list[tuple[str, int, str | None]],
        custom_lines: list[tuple[str, str, str, int, str | None]] | None = None,
        reject_reason: str | None = None,
    ) -> InventoryRequest:
        decided = status != InvRequestStatus.PENDING
        request = InventoryRequest(
            church_id=church.id,
            requested_by=staff.id,
            class_id=class_record.id if class_record is not None else None,
            needed_date=needed_date,
            purpose=purpose,
            status=status,
            reject_reason=reject_reason,
            requested_at=_now() - timedelta(days=3 if decided else 0),
            decided_at=_now() - timedelta(days=1) if decided else None,
            decided_by=staff.id if decided else None,
        )
        self.db.add(request)
        self.db.flush()
        self.counts["requests"] += 1

        for name, qty, note in lines:
            item = (
                self.db.query(InventoryItem)
                .filter(
                    InventoryItem.church_id == church.id,
                    InventoryItem.name == name,
                )
                .one()
            )
            self.db.add(
                InventoryRequestLine(
                    request_id=request.id,
                    item_id=item.id,
                    qty_requested=qty,
                    note=note,
                )
            )
            self.counts["request_lines"] += 1

        for name, unit, category_name, qty, note in custom_lines or []:
            category = (
                self.db.query(InventoryCategory)
                .filter(
                    InventoryCategory.church_id == church.id,
                    InventoryCategory.name == category_name,
                )
                .first()
            )
            # سطر «صنف مش موجود»: مفيش item_id، الطالب كتب الاسم بنفسه.
            self.db.add(
                InventoryRequestLine(
                    request_id=request.id,
                    item_id=None,
                    requested_name=name,
                    requested_unit=unit,
                    requested_category_id=category.id if category else None,
                    qty_requested=qty,
                    note=note,
                )
            )
            self.counts["request_lines"] += 1

        self.db.flush()
        return request

    def issue(
        self,
        church: Church,
        staff: User,
        *,
        recipient: Person,
        request: InventoryRequest | None,
        expected_return_date: date | None,
        note: str,
        lines: list[tuple[InventoryItem, int, bool, int, int, InventoryRequestLine | None]],
    ) -> InventoryIssue:
        issue = InventoryIssue(
            church_id=church.id,
            issued_to_person_id=recipient.id,
            issued_by=staff.id,
            issued_at=_now() - timedelta(days=1),
            request_id=request.id if request is not None else None,
            expected_return_date=expected_return_date,
            note=note,
        )
        self.db.add(issue)
        self.db.flush()
        self.counts["issues"] += 1

        for item, qty, returnable, returned, lost, request_line in lines:
            line = InventoryIssueLine(
                issue_id=issue.id,
                item_id=item.id,
                request_line_id=request_line.id if request_line is not None else None,
                qty=qty,
                is_returnable=returnable,
                qty_returned=returned,
                qty_lost=lost,
            )
            self.db.add(line)
            self.db.flush()
            self.counts["issue_lines"] += 1

            self.movement(
                church,
                item,
                InvMovementType.OUT,
                -qty,
                staff=staff,
                note=f"تسليم #{issue.id} إلى {recipient.full_name}",
                person=recipient,
                issue_line=line,
            )
            if returned:
                self.movement(
                    church,
                    item,
                    InvMovementType.RETURN,
                    returned,
                    staff=staff,
                    note=f"مرتجع من تسليم #{issue.id}",
                    person=recipient,
                    issue_line=line,
                )
            if lost:
                self.movement(
                    church,
                    item,
                    InvMovementType.WRITE_OFF,
                    -lost,
                    staff=staff,
                    note=f"تالف/مفقود من تسليم #{issue.id}",
                    person=recipient,
                    issue_line=line,
                )

        self.db.flush()
        return issue

    # ---------------------------------------------------------------- lessons
    def seed_lessons(self, church: Church, people: dict) -> dict:
        staff = people["staff"]
        classes = people["classes"]
        teachers = people["teachers"]
        created_on = _now()

        lessons: dict[str, Lesson] = {}
        for kind, rows in (
            ("constant", CONSTANT_LESSONS),
            ("dynamic", DYNAMIC_LESSONS),
        ):
            sort_base = 10 if kind == "constant" else 100
            for index, row in enumerate(rows):
                if kind == "constant":
                    lesson_type, address, reference, minutes, weekday, sort_order = row
                    extra = {"weekday": weekday}
                else:
                    lesson_type, address, minutes, reference = row
                    sort_order = sort_base + index * 10
                    extra = {"weekday": None}
                lesson = (
                    self.db.query(Lesson)
                    .filter(
                        Lesson.church_id == church.id,
                        Lesson.type == lesson_type,
                        Lesson.kind == kind,
                    )
                    .first()
                )
                if lesson is None:
                    lesson = Lesson(
                        church_id=church.id,
                        kind=kind,
                        type=lesson_type,
                        address=address,
                        reference=reference,
                        minutes=minutes,
                        sort_order=sort_order,
                        is_active=True,
                        created_by=staff.id,
                        created_at=created_on,
                        **extra,
                    )
                    self.db.add(lesson)
                    self.db.flush()
                    self.counts["lessons"] += 1
                lessons[lesson_type] = lesson

        # فقرة مرة واحدة لفصل واحد: درس سلوك الأمانة الأربع الجاي.
        once_lesson = (
            self.db.query(Lesson)
            .filter(
                Lesson.church_id == church.id,
                Lesson.type == "درس الأمانة بالفصل",
                Lesson.kind == "once",
            )
            .first()
        )
        if once_lesson is None:
            once_lesson = Lesson(
                church_id=church.id,
                kind="once",
                type="درس الأمانة بالفصل",
                address="مناقشة الأمانة مع الأولاد + نشاط",
                minutes=20,
                sort_order=200,
                is_active=True,
                created_by=staff.id,
                created_at=created_on,
            )
            self.db.add(once_lesson)
            self.db.flush()
            self.counts["lessons"] += 1

        # فقرة متحركة معطلة عشان شاشة المكتبة تبان فيها الحالتين.
        paused = lessons["فيديو"]
        if paused.is_active:
            paused.is_active = False

        friday = _next_weekday(_now().date(), 5)
        next_friday = friday + timedelta(days=7)

        constants = [
            lessons[row[0]]
            for row in CONSTANT_LESSONS
        ]
        for class_record in classes:
            for session_day in (friday, next_friday):
                for lesson in constants:
                    assignment = self.assignment(
                        lesson,
                        class_record,
                        session_day,
                        created_by=staff,
                    )
                    teacher_assignment = teachers[classes.index(class_record) % len(teachers)][2]
                    self.mission(assignment, teacher_assignment, staff)

        # فقرة مرة واحدة + فقرة متحركة على التواريخ القريبة.
        self.assignment(
            once_lesson,
            classes[1],
            _next_weekday(_now().date(), 3),
            created_by=staff,
        )
        self.assignment(
            lessons["عمل فني"],
            classes[0],
            friday,
            created_by=staff,
        )
        skipped = self.assignment(
            lessons["سلوك"],
            classes[0],
            next_friday,
            created_by=staff,
        )
        skipped.is_skipped = True

        self.db.flush()
        return {"lessons": lessons, "friday": friday}

    def assignment(
        self,
        lesson: Lesson,
        class_record: SchoolClass,
        day: date,
        *,
        created_by: User,
    ) -> LessonAssign:
        row = (
            self.db.query(LessonAssign)
            .filter(
                LessonAssign.lesson_id == lesson.id,
                LessonAssign.class_id == class_record.id,
                LessonAssign.date == day,
            )
            .first()
        )
        if row is not None:
            return row
        row = LessonAssign(
            lesson_id=lesson.id,
            class_id=class_record.id,
            date=day,
            minutes=lesson.minutes,
            sort_order=lesson.sort_order,
            is_skipped=False,
            created_by=created_by.id,
        )
        self.db.add(row)
        self.db.flush()
        self.counts["assignments"] += 1
        return row

    def mission(
        self,
        assignment: LessonAssign,
        teacher_assignment: UserAssignment,
        staff: User,
    ) -> Mission:
        row = (
            self.db.query(Mission)
            .filter(
                Mission.lesson_assign_id == assignment.id,
                Mission.teacher_user_assign_id == teacher_assignment.id,
            )
            .first()
        )
        if row is not None:
            return row
        row = Mission(
            lesson_assign_id=assignment.id,
            teacher_user_assign_id=teacher_assignment.id,
            created_by=staff.id,
        )
        self.db.add(row)
        self.db.flush()
        self.counts["missions"] += 1
        return row


def main() -> int:
    print("بتجهيز الجداول...")
    create_tables()

    db = SessionLocal()
    try:
        seeder = InventorySeeder(db)
        church = seeder.church()
        print(f"الكنيسة: #{church.id} - {church.name}")

        people = seeder.people(church)
        seeder.seed_inventory(church, people)
        seeder.seed_lessons(church, people)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    counts = seeder.counts
    print("تم. اللي اتضاف في التشغيل ده:")
    for key, value in counts.items():
        print(f"  {key:14} {value}")
    print()
    print("حساب أمين المخزن:")
    print("  موبايل: 01220000001")
    print(f"  باسورد: {DEMO_PASSWORD}")
    print("حسابات الخدام:")
    for _name, phone in TEACHERS:
        print(f"  {phone} / {DEMO_PASSWORD}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
