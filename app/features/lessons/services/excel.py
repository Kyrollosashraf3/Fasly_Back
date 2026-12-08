"""lessons: Excel للأسبوع — نموذج توزيعات + استيرادها.

الشيت بيخلي أمين المرحلة يوزّع الفقرات كلها مرة واحدة بدل ما يفتح كل فصل:

    نوع الفقرة | الفصل | التاريخ | المدة (دقيقة) | الترتيب | الخادم | متخطية؟

* «نوع الفقرة» لازم يكون نوع موجود في مكتبة الكنيسة. لو أكتر من فقرة بالاسم
  نفسه، النموذج بيكتب النوع مع كودها ``النوع#12`` وانت تكتبه زي ما هو.
* «الفصل» بالاسم، و«التاريخ» YYYY-MM-DD (أو خلية تاريخ في الإكسيل).
* المدة اختيارية: لو فاضية بناخد مدة الفقرة، ولو الاتنين فاضيين = خطأ للسطر.
* «الخادم» اختياري، وأكتر من خادم بيتفصلوا بفاصلة (، أو ,).
* التوزيع الموجود بالفعل (نفس الفقرة/الفصل/اليوم) بيتساب وميتكررش.

كل سطر بيتحقق قبل ما يتكتب، والسطور الغلط بترجع بأرقامها مع السبب، فملف
واحد إما بيتحفظ صح أو بيعرّفك اللي ناقص فيه.
"""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO

from fastapi import HTTPException, UploadFile, status
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.core.data.common import ensure_class_planner, normalise_name
from app.features.lessons.models.lesson import Lesson, LessonKind
from app.features.lessons.models.lesson_assign import LessonAssign
from app.features.lessons.models.mission import Mission
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.user_assignment.models.user_assignment import UserAssignment

from ._shared import *  # noqa: F401,F403

SHEET = "التوزيعات"
EXTENSIONS = (".xlsx", ".xlsm")

#: أعمدة النموذج بالترتيب: (المفتاح الداخلي، اللي بيتكتب في الهيدر)
COLUMNS: tuple[tuple[str, str], ...] = (
    ("type", "نوع الفقرة"),
    ("class_name", "الفصل"),
    ("date", "التاريخ"),
    ("minutes", "المدة (دقيقة)"),
    ("sort_order", "الترتيب"),
    ("teacher_name", "الخادم"),
    ("is_skipped", "متخطية"),
)

#: كل اسم ممكن يتحط مكان الهيدر.
HEADER_ALIASES: dict[str, set[str]] = {
    "type": {
        "نوع الفقرة",
        "نوع الفقره",
        "النوع",
        "الفقرة",
        "الفقره",
        "نوع الدرس",
        "type",
    },
    "class_name": {"الفصل", "الصف", "الشعبة", "الفصل الدراسي", "class", "class_name"},
    "date": {"التاريخ", "تاريخ", "يوم", "date"},
    "minutes": {"المدة", "المدة (دقيقة)", "المده", "الدقايق", "الدقائق", "minutes"},
    "sort_order": {"الترتيب", "ترتيب", "order", "sort_order"},
    "teacher_name": {"الخادم", "اسم الخادم", "الخدام", "خادم", "teacher"},
    "is_skipped": {"متخطية", "متخطاة", "تخطي", "skipped", "is_skipped"},
}

_YES = {"نعم", "متخطية", "متخطاة", "true", "1", "yes", "y", "✓"}

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d")


def _text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    if text is None:
        raise ValueError("التاريخ مطلوب (YYYY-MM-DD).")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"تاريخ غير مقروء: {text!r} — استخدم YYYY-MM-DD.")


def _int(value, label: str) -> int | None:
    text = _text(value)
    if text is None:
        return None
    try:
        number = int(float(text))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} لازم يكون رقم صحيح: {text!r}") from exc
    return number


def _truthy(value) -> bool:
    text = _text(value)
    return bool(text) and normalise_name(text) in _YES


def _names(value) -> list[str]:
    text = _text(value)
    if text is None:
        return []
    for separator in ("،", "؛", ";", "/", "|"):
        text = text.replace(separator, ",")
    return [part.strip() for part in text.split(",") if part.strip()]


class LessonExcelMixin:
    """نموذج الإكسيل واستيراد التوزيعات لكل فصول الكنيسة."""

    # -------------------------------------------------------------- template
    def assignments_template(self) -> bytes:
        church_id = self.church_id()
        lessons = (
            self.db.query(Lesson)
            .filter(Lesson.church_id == church_id, Lesson.is_active.is_(True))
            .order_by(Lesson.kind, Lesson.sort_order, Lesson.id)
            .all()
        )
        classes = (
            self.db.query(SchoolClass)
            .filter(SchoolClass.church_id == church_id)
            .order_by(SchoolClass.name, SchoolClass.id)
            .all()
        )
        teachers = self._teacher_directory(church_id)

        book = Workbook()
        sheet = book.active
        sheet.title = SHEET

        head_font = Font(bold=True, color="FFFFFF")
        head_fill = PatternFill("solid", fgColor="1E2A4A")
        for index, (_, label) in enumerate(COLUMNS, start=1):
            cell = sheet.cell(row=1, column=index, value=label)
            cell.font = head_font
            cell.fill = head_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
            sheet.column_dimensions[get_column_letter(index)].width = max(
                14, len(label) + 6
            )
        sheet.freeze_panes = "A2"

        # سطرين مثال بالداتا الحقيقية بتاعة الكنيسة، وواحد بفقرة ثابتة.
        sample_class = classes[0].name if classes else "أولي ابتدائي"
        sample_teacher = teachers[0]["name"] if teachers else ""
        friday = _next_weekday(today(), 5)
        constant = next(
            (row for row in lessons if row.kind == LessonKind.CONSTANT.value),
            None,
        )
        dynamic = next(
            (row for row in lessons if row.kind != LessonKind.CONSTANT.value),
            None,
        )
        sheet.append(
            [
                self._lesson_key(constant, lessons) if constant else "كتاب مقدس",
                sample_class,
                friday.isoformat(),
                constant.minutes if constant else 20,
                constant.sort_order if constant else 10,
                sample_teacher,
                "",
            ]
        )
        sheet.append(
            [
                self._lesson_key(dynamic, lessons) if dynamic else "عمل فني",
                sample_class,
                (friday + timedelta(days=2)).isoformat(),
                dynamic.minutes if dynamic and dynamic.minutes else 25,
                "",
                "",
                "",
            ]
        )

        explain = book.create_sheet("شرح")
        explain.append(["إزاي تملأ شيت التوزيعات"])
        explain["A1"].font = Font(bold=True, size=13)
        notes = [
            "صف واحد = فقرة في فصل في يوم. توزّع الأسبوع كله في ملف واحد.",
            "نوع الفقرة: اختاره من شيت «الفقرات» (أو اكتب اسم النوع زي ما هو).",
            "لو فيه أكتر من فقرة بنفس النوع، اكتبها بالكود زي ما هو في الشيت: النوع#12.",
            "الفصل: اكتب اسم الفصل زي ما هو في شيت «الفصول» بالظبط.",
            "التاريخ: YYYY-MM-DD (مثال 2026-09-18)، أو خلية تاريخ في الإكسيل.",
            "المدة (دقيقة): اختيارية. لو فاضية بناخد مدة الفقرة نفسها؛ لو الاتنين فاضيين السطر بيترفض.",
            "الترتيب: اختياري — رقم صغير يظهر الأول في الخطة.",
            "الخادم: اختياري. أكتر من خادم بفاصلة. الأسماء من شيت «خدام الفصول».",
            "متخطية: اكتب «نعم» لو التوزيع موجود بس مش هيتشرح.",
            "التوزيع الموجود بالفعل (نفس الفقرة والفصل واليوم) مش هيتكرر — هيظهر كـ «موجود».",
            "الفقرات الثابتة بتتولد تلقائيًا كل أسبوع؛ الاستيراد مفيد للفقرات المتحركة والمرة الواحدة، أو لضبط الترتيب والخدام بدري.",
            "السطور الغلط مش هتتكتب، وهترجعلك بأرقامها وسبب الرفض عشان تصلحها وترفع الملف تاني.",
        ]
        for note in notes:
            explain.append([note])
        explain.column_dimensions["A"].width = 110

        lessons_sheet = book.create_sheet("الفقرات")
        lessons_sheet.append(
            [
                "نوع الفقرة",
                "النوع الأساسي",
                "المدة الافتراضية",
                "يوم الأسبوع (1=الاتنين)",
                "العنوان",
                "الحالة",
            ]
        )
        for cell in lessons_sheet[1]:
            cell.font = head_font
            cell.fill = head_fill
        for lesson in lessons:
            lessons_sheet.append(
                [
                    self._lesson_key(lesson, lessons),
                    {
                        LessonKind.CONSTANT.value: "ثابتة",
                        LessonKind.DYNAMIC.value: "متحركة",
                        LessonKind.ONCE.value: "مرة واحدة",
                    }.get(lesson.kind, lesson.kind),
                    lesson.minutes or "",
                    lesson.weekday or "",
                    lesson.address,
                    "مفعّلة" if lesson.is_active else "متوقفة",
                ]
            )
        for index, width in enumerate((46, 14, 16, 22, 40, 12), start=1):
            lessons_sheet.column_dimensions[get_column_letter(index)].width = width

        classes_sheet = book.create_sheet("الفصول")
        classes_sheet.append(["الفصل", "الكود"])
        classes_sheet["A1"].font = head_font
        classes_sheet["A1"].fill = head_fill
        classes_sheet["B1"].font = head_font
        classes_sheet["B1"].fill = head_fill
        for klass in classes:
            classes_sheet.append([klass.name, klass.id])
        classes_sheet.column_dimensions["A"].width = 30
        classes_sheet.column_dimensions["B"].width = 10

        teachers_sheet = book.create_sheet("خدام الفصول")
        teachers_sheet.append(["الفصل", "الخادم"])
        teachers_sheet["A1"].font = head_font
        teachers_sheet["A1"].fill = head_fill
        teachers_sheet["B1"].font = head_font
        teachers_sheet["B1"].fill = head_fill
        for row in teachers:
            teachers_sheet.append([row["class_name"], row["name"]])
        teachers_sheet.column_dimensions["A"].width = 30
        teachers_sheet.column_dimensions["B"].width = 34

        out = BytesIO()
        book.save(out)
        return out.getvalue()

    # ------------------------------------------------------------------- run
    def import_assignments(self, file: UploadFile) -> dict:
        church_id = self.church_id()
        rows = self._read(file)
        lessons = (
            self.db.query(Lesson)
            .filter(Lesson.church_id == church_id, Lesson.is_active.is_(True))
            .all()
        )
        lessons_by_key = {self._lesson_key(row, lessons): row for row in lessons}
        classes = (
            self.db.query(SchoolClass)
            .filter(SchoolClass.church_id == church_id)
            .all()
        )
        classes_by_name = {normalise_name(row.name): row for row in classes}
        teachers_by_class = self._teachers_by_class(church_id, classes)

        created: list[dict] = []
        skipped: list[dict] = []
        errors: list[dict] = []

        for record in rows:
            row_number = record["row"]
            try:
                lesson = self._resolve_lesson(
                    record.get("type"), lessons_by_key, lessons
                )
                class_name = _text(record.get("class_name"))
                if not class_name:
                    raise ValueError("الفصل مطلوب.")
                klass = classes_by_name.get(normalise_name(class_name))
                if klass is None:
                    raise ValueError(f"الفصل «{class_name}» مش موجود في الكنيسة.")
                ensure_class_planner(self.db, self.user, klass.id)
                day = _date(record.get("date"))
                minutes = _int(record.get("minutes"), "المدة")
                if minutes is None:
                    minutes = lesson.minutes
                if minutes is None:
                    raise ValueError(
                        "المدة مطلوبة — الفقرة دي من غير مدة افتراضية."
                    )
                if minutes <= 0:
                    raise ValueError("المدة لازم تكون أكبر من صفر.")
                sort_order = _int(record.get("sort_order"), "الترتيب")
                teacher_names = _names(record.get("teacher_name"))
                teachers = []
                directory = teachers_by_class.get(klass.id, {})
                for name in teacher_names:
                    assignment = directory.get(normalise_name(name))
                    if assignment is None:
                        raise ValueError(
                            f"الخادم «{name}» مش من خدام فصل «{klass.name}»."
                        )
                    teachers.append(assignment)
                is_skipped = _truthy(record.get("is_skipped"))
            except ValueError as exc:
                errors.append({"row": row_number, "reason": str(exc)})
                continue
            except HTTPException as exc:
                errors.append({"row": row_number, "reason": str(exc.detail)})
                continue

            exists = (
                self.db.query(LessonAssign.id)
                .filter(
                    LessonAssign.lesson_id == lesson.id,
                    LessonAssign.class_id == klass.id,
                    LessonAssign.date == day,
                )
                .first()
            )
            if exists is not None:
                skipped.append(
                    {
                        "row": row_number,
                        "type": lesson.type,
                        "class_name": klass.name,
                        "date": day.isoformat(),
                        "reason": "التوزيع موجود بالفعل.",
                    }
                )
                continue

            assignment = LessonAssign(
                lesson_id=lesson.id,
                class_id=klass.id,
                date=day,
                minutes=minutes,
                sort_order=(
                    sort_order if sort_order is not None else lesson.sort_order
                ),
                is_skipped=is_skipped,
                created_by=self.user_id,
            )
            self.db.add(assignment)
            self.db.flush()
            for teacher in teachers:
                self.db.add(
                    Mission(
                        lesson_assign_id=assignment.id,
                        teacher_user_assign_id=teacher.id,
                        created_by=self.user_id,
                    )
                )
            created.append(
                {
                    "row": row_number,
                    "assignment_id": assignment.id,
                    "type": lesson.type,
                    "class_name": klass.name,
                    "date": day.isoformat(),
                    "minutes": minutes,
                    "teachers": len(teachers),
                }
            )

        if created:
            self._commit_lessons("import lesson assignments")
        return {
            "summary": {
                "rows": len(rows),
                "created": len(created),
                "skipped": len(skipped),
                "errors": len(errors),
            },
            "created": created,
            "skipped": skipped,
            "errors": errors,
        }

    # ---------------------------------------------------------------- helpers
    def _read(self, file: UploadFile) -> list[dict]:
        filename = (file.filename or "").lower()
        if not filename.endswith(EXTENSIONS):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ارفع ملف Excel بصيغة xlsx.",
            )
        data = file.file.read()
        if not data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="الملف فاضي."
            )
        try:
            book = load_workbook(BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001 - openpyxl raises many types
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"مش قادر أفتح الملف: {exc}",
            ) from exc

        sheet = book[SHEET] if SHEET in book.sheetnames else book.active
        rows = list(sheet.iter_rows(values_only=True)) if sheet else []
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="الشيت فاضي."
            )

        header = [normalise_name(_text(cell) or "") for cell in rows[0]]
        columns: dict[str, int] = {}
        for index, label in enumerate(header):
            for key, aliases in HEADER_ALIASES.items():
                if key in columns:
                    continue
                if label in {normalise_name(alias) for alias in aliases}:
                    columns[key] = index
                    break
        missing = [key for key in ("type", "class_name", "date") if key not in columns]
        if missing:
            labels = {key: label for key, label in COLUMNS}
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "الشيت ناقص أعمدة: "
                    + "، ".join(f"«{labels[key]}»" for key in missing)
                    + ". استخدم النموذج الجاهز."
                ),
            )

        out: list[dict] = []
        for number, raw in enumerate(rows[1:], start=2):
            if all(
                cell is None or (isinstance(cell, str) and not cell.strip())
                for cell in raw
            ):
                continue
            record = {"row": number}
            for key, index in columns.items():
                record[key] = raw[index] if index < len(raw) else None
            out.append(record)
        if not out:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="الشيت مفيهوش ولا سطر بيانات.",
            )
        return out

    @staticmethod
    def _lesson_key(lesson: Lesson, lessons: list[Lesson]) -> str:
        """``النوع`` لو فريد، وإلا ``النوع#id`` عشان السطر يبقى محدد."""
        duplicates = [row for row in lessons if row.type == lesson.type]
        if len(duplicates) <= 1:
            return lesson.type
        return f"{lesson.type}#{lesson.id}"

    def _resolve_lesson(
        self,
        value,
        lessons_by_key: dict[str, Lesson],
        lessons: list[Lesson],
    ) -> Lesson:
        text = _text(value)
        if text is None:
            raise ValueError("نوع الفقرة مطلوب.")
        lesson = lessons_by_key.get(text)
        if lesson is not None:
            return lesson

        # ``النوع#12`` — الكود بيحسم أي فقرة لو النوع متكرر.
        if "#" in text:
            type_part, _, code = text.rpartition("#")
            lesson = (
                self.db.query(Lesson)
                .filter(
                    Lesson.church_id == self.church_id(),
                    Lesson.type == type_part.strip(),
                    Lesson.id == _int(code, "كود الفقرة"),
                )
                .first()
            )
            if lesson is not None:
                return lesson

        needle = normalise_name(text)
        matches = [row for row in lessons if normalise_name(row.type) == needle]
        if not matches:
            raise ValueError(
                f"مفيش فقرة نوعها «{text}» في مكتبة الكنيسة (أو إنها متوقفة)."
            )
        if len(matches) > 1:
            codes = "، ".join(str(row.id) for row in matches)
            raise ValueError(
                f"فيه أكتر من فقرة نوعها «{text}» — اكتب «{text}#الكود» "
                f"واحد من: {codes}."
            )
        return matches[0]

    def _teacher_directory(self, church_id: int) -> list[dict]:
        rows = (
            self.db.query(UserAssignment)
            .join(Role, Role.id == UserAssignment.role_id)
            .join(SchoolClass, SchoolClass.id == UserAssignment.class_id)
            .filter(
                UserAssignment.church_id == church_id,
                UserAssignment.is_active.is_(True),
                Role.name != "BOY",
            )
            .order_by(SchoolClass.name, UserAssignment.id)
            .all()
        )
        out = []
        for row in rows:
            if row.person is None:
                continue
            out.append(
                {
                    "name": row.person.full_name,
                    "class_name": row.class_.name if row.class_ else "",
                }
            )
        return out

    def _teachers_by_class(
        self, church_id: int, classes: list[SchoolClass]
    ) -> dict[int, dict[str, UserAssignment]]:
        class_ids = [row.id for row in classes] or [-1]
        rows = (
            self.db.query(UserAssignment)
            .join(Role, Role.id == UserAssignment.role_id)
            .filter(
                UserAssignment.church_id == church_id,
                UserAssignment.class_id.in_(class_ids),
                UserAssignment.is_active.is_(True),
                Role.name != "BOY",
            )
            .all()
        )
        out: dict[int, dict[str, UserAssignment]] = {}
        for row in rows:
            if row.person is None:
                continue
            out.setdefault(row.class_id, {})[
                normalise_name(row.person.full_name)
            ] = row
        return out


def _next_weekday(day: date, weekday: int) -> date:
    return day + timedelta(days=(weekday - day.isoweekday()) % 7)
