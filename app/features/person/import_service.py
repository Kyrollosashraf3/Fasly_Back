"""Person import - one «الشعب» sheet, one row per human.

A row says who the human is *and* what he does::

    الاسم | التليفون | الدور | الفصل
    مينا سامح | 0100... | ولد | تالتة
    مريم ... | 0111... | خادم | أولى

The import never duplicates a human: a row whose phone (or, without a phone,
whose name) already exists in the church only gains the *assignment* the row
asks for - that is how «ولد بقى خادم» stops being a data-entry chore.

Preview (``dry_run``) classifies every row as one of:

    * ``create``    - a new person + his assignment
    * ``assign``    - an existing person, new assignment only
    * ``skip``      - that person already holds that role in that class
    * ``ambiguous`` - several people share the name; the caller decides
    * ``error``     - unknown role/class, missing name, phone of another church

Nothing is written until the caller applies the same file (with the decisions
the preview asked for), so a bad sheet can never half-import.
"""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO

from fastapi import HTTPException, UploadFile, status
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from app.config.logger import get_logger
from app.core.data.base import BaseService
from app.core.data.common import (
    commit,
    ensure_person_writer,
    has_role,
    is_manager,
    my_church_ids,
    normalise_name,
    normalise_phone,
)
from app.features.church.models.church import Church
from app.features.group.models.group import Group
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.school_class.services import ClassService
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import FatherEnum, GenderEnum, RoleEnum

logger = get_logger(__name__)

SHEET = "الشعب"
EXTENSIONS = (".xlsx", ".xlsm")

#: The template columns, in order. ``key`` is the internal name.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("full_name", "الاسم*"),
    ("church_name", "الكنيسة"),
    ("phone", "التليفون"),
    ("phone_2", "هاتف بديل"),
    ("birth_date", "تاريخ الميلاد"),
    ("gender", "النوع"),
    ("zone", "المنطقة"),
    ("address", "العنوان"),
    ("father_name", "أب الاعتراف"),
    ("national_id", "الرقم القومي"),
    ("note", "ملاحظات"),
    ("issue_flag", "حالة خاصة"),
    ("class_name", "اسم الفصل"),
    ("role", "الدور"),
)

#: Anything a sheet header may be called, folded by ``normalise_name``.
HEADER_ALIASES: dict[str, set[str]] = {
    "full_name": {"الاسم", "الاسم*", "اسم", "name", "full_name", "اسم الشخص", "اسم الشخص كامل"},
    "phone": {"التليفون", "الهاتف", "هاتف", "phone", "الموبايل", "رقم الهاتف", "الرقم"},
    "church_name": {"الكنيسة", "اسم الكنيسة", "كنيسة", "church", "church_name"},
    "role": {"الدور", "role", "الصفة", "الوظيفة"},
    "class_name": {"الفصل", "class", "class_name", "الصف", "الشعبة", "اسم الفصل"},
    "phone_2": {"هاتف بديل", "الهاتف البديل", "phone_2", "رقم بديل"},
    "birth_date": {"تاريخ الميلاد", "الميلاد", "birth_date"},
    "gender": {"النوع الاجتماعي", "النوع", "gender", "الجنس"},
    "zone": {"المنطقة", "منطقة", "zone"},
    "address": {"العنوان", "عنوان", "address"},
    "father_name": {
        "أب الاعتراف",
        "اب الاعتراف",
        "أب الاعتراف — اسم الكاهن",
        "اسم الكاهن",
        "father_name",
    },
    "national_id": {"الرقم القومي", "رقم قومي", "national_id", "national id"},
    "issue_flag": {"حالة خاصة", "حالة خاصة؟", "issue_flag", "محتاج متابعة"},
    "note": {"ملاحظة", "ملاحظات", "note", "ملحوظة"},
}

_FATHER_ALIASES = {
    normalise_name(member.value): member for member in FatherEnum
}


def _father(value) -> FatherEnum | None:
    text = normalise_name(_text(value) or "")
    if not text:
        return None
    return _FATHER_ALIASES.get(text)


def _flag(value) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return bool(value)
    text = normalise_name(_text(value) or "")
    return text in {"نعم", "ايوه", "ايوه", "true", "1", "yes", "محتاج متابعة", "متابعة"}

#: role cell -> the roles table name.
ROLE_ALIASES: dict[str, str] = {
    "ولد": "BOY",
    "اولاد": "BOY",
    "أولاد": "BOY",
    "طالب": "BOY",
    "boy": "BOY",
    "user": "BOY",
    "خادم": "TEACHER",
    "خدام": "TEACHER",
    "servant": "TEACHER",
    "teacher": "TEACHER",
    "امين": "ADMIN",
    "أمين": "ADMIN",
    "امين فصل": "ADMIN",
    "أمين فصل": "ADMIN",
    "admin": "ADMIN",
    "امين مرحله": "GENERAL_ADMIN",
    "أمين مرحلة": "GENERAL_ADMIN",
    "امين عام": "GENERAL_ADMIN",
    "أمين عام": "GENERAL_ADMIN",
    "general_admin": "GENERAL_ADMIN",
    "ابونا": "ABONA",
    "أبونا": "ABONA",
    "abona": "ABONA",
}

#: Roles that need no class in the sheet.
FREE_ROLES = {"ABONA"}

_GENDER_ALIASES = {
    "ذكر": GenderEnum.MALE,
    "ولد": GenderEnum.MALE,
    "m": GenderEnum.MALE,
    "male": GenderEnum.MALE,
    "انثي": GenderEnum.FEMALE,
    "أنثى": GenderEnum.FEMALE,
    "بنت": GenderEnum.FEMALE,
    "f": GenderEnum.FEMALE,
    "female": GenderEnum.FEMALE,
}

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d")


def _text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _phone(value) -> str | None:
    text = _text(value)
    if text is None:
        return None
    if text.endswith(".0"):  # numeric cells come back as floats
        text = text[:-2]
    return normalise_phone(text) or None


def _date(value) -> date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"تاريخ غير مقروء: {value!r} (استخدم YYYY-MM-DD)")


def _role_name(value) -> str:
    key = normalise_name(_text(value) or "")
    return ROLE_ALIASES.get(key, "")


class PersonImportService(BaseService):
    """Read a people sheet, preview it, then apply it - one file, one truth."""

    # ------------------------------------------------------------- template
    def template(self) -> bytes:
        """«شعبي» — the columns, a worked example of every case, the lookups.

        One row = one assignment. A human with two roles or two classes is the
        same phone on two rows, so the sheet can express «خادم في فصلين» and
        «أمين عام لثلاثة فصول» without inventing a column per assignment.
        """
        ensure_person_writer(self.user)
        book = Workbook()
        sheet = book.active
        sheet.title = SHEET

        # عمود الكنيسة للسوبر أدمن بس؛ المستخدم التابع لكنيسة بيتحسب تلقائي.
        show_church = has_role(self.user, RoleEnum.SUPER_ADMIN)
        columns = [
            (key, label)
            for key, label in COLUMNS
            if key != "church_name" or show_church
        ]
        head_font = Font(bold=True, color="FFFFFF")
        head_fill = PatternFill("solid", fgColor="1E2A4A")
        for index, (_, label) in enumerate(columns, start=1):
            cell = sheet.cell(row=1, column=index, value=label)
            cell.font = head_font
            cell.fill = head_fill
            sheet.column_dimensions[get_column_letter(index)].width = max(
                14, len(label) + 6
            )

        classes = self._classes()
        names = [klass.name for klass in classes] or ["أولي ابتدائي"]
        first = names[0]
        second = names[1] if len(names) > 1 else first
        third = names[2] if len(names) > 2 else second
        church = self._default_church_name()

        def row(name, phone, role, klass, **extra):
            values = {
                "full_name": name,
                "church_name": church,
                "phone": phone,
                "phone_2": extra.get("phone_2", ""),
                "birth_date": extra.get("birth_date", ""),
                "gender": extra.get("gender", ""),
                "zone": extra.get("zone", ""),
                "address": extra.get("address", ""),
                "father_name": extra.get("father_name", ""),
                "national_id": extra.get("national_id", ""),
                "note": extra.get("note", ""),
                "issue_flag": extra.get("issue_flag", ""),
                "class_name": klass,
                "role": role,
            }
            sheet.append([values.get(key, "") for key, _ in columns])

        # ولد + خادمة، كل واحد في فصله
        row(
            "مينا سامح",
            "01000000001",
            "ولد",
            first,
            birth_date="2018-05-01",
            gender="ذكر",
            zone="المنيا",
            address="شارع الجمهورية",
            father_name="ابونا كيرلس روماني",
            national_id="31805011234567",
            note="متابعة أسبوعية",
            issue_flag="لا",
        )
        row(
            "مريم عاطف",
            "01000000002",
            "خادم",
            first,
            gender="أنثى",
            phone_2="01100000002",
            zone="المنيا",
            father_name="ابونا ارسانيوس عزت",
            issue_flag="لا",
        )
        # نفس الخادمة بتخدم في فصل تاني — صف تاني بنفس التليفون
        row("مريم عاطف", "01000000002", "خادم", second)
        # أمين فصل
        row("بيتر ماجد", "01000000003", "أمين فصل", first)
        # أمين عام لثلاثة فصول — 3 صفوف بنفس التليفون
        row("كيرلس سمير", "01000000004", "أمين عام", first)
        row("كيرلس سمير", "01000000004", "أمين عام", second)
        row("كيرلس سمير", "01000000004", "أمين عام", third)
        # ولد بقى خادم — صف تاني بنفس الاسم والتليفون
        row("مينا سامح", "01000000001", "خادم", second)
        sheet.freeze_panes = "A2"

        explain = book.create_sheet("شرح")
        explain.append(["إزاي تملأ الشيت"])
        explain["A1"].font = Font(bold=True, size=13)
        notes = [
            "صف واحد = تعيين واحد. الشخص اللي ليه أكتر من دور أو فصل بيتكرر بنفس التليفون.",
            "مثال: خادم بيخدم في فصلين → صفّين بنفس الاسم والتليفون والفصل مختلف.",
            "مثال: أمين عام لثلاثة فصول → تلات صفوف بنفس التليفون والدور «أمين عام» والفصل مختلف.",
            "مثال: ولد بقى خادم → صف تاني بنفس التليفون والدور «خادم».",
            "الدور: ولد / خادم / أمين فصل / أمين عام. (والأمين العام بيتضاف من الأدمن العام أو أبونا.)",
            "الفصل مطلوب لكل دور ما عدا «أبونا».",
            "الأعمدة: الاسم*، التليفون، هاتف بديل، تاريخ الميلاد، النوع، المنطقة، العنوان، أب الاعتراف، الرقم القومي، ملاحظات، حالة خاصة، اسم الفصل، الدور.",
            "حالة خاصة: اكتب «نعم» أو «لا» (يظهر بعلامة حمرا في القوائم).",
            "عمود «الكنيسة» بيظهر للسوبر أدمن بس؛ ولو فاضي بيتعتمد الكنيسة المختارة. حساب الكنيسة بتتحسب كنيسته تلقائي.",
            "التليفون هو مفتاح التعرف على الشخص الأول، ولو مفيش تليفون بيتم التعرف بالاسم.",
            "المعاينة قبل الحفظ بتقسم الصفوف: جديد / موجود (تعيين جديد بس) / مشكلة.",
            "الشيتات التانية: «الفصول» فيها أسماء الفصول المسموحة، و«الأدوار» فيها أسماء الأدوار.",
        ]
        for note in notes:
            explain.append([note])
        explain.column_dimensions["A"].width = 96

        classes_sheet = book.create_sheet("الفصول")
        classes_sheet.append(["الفصل"])
        classes_sheet["A1"].font = head_font
        classes_sheet["A1"].fill = head_fill
        for klass in classes:
            classes_sheet.append([klass.name])
        classes_sheet.column_dimensions["A"].width = 28

        roles_sheet = book.create_sheet("الأدوار")
        roles_sheet.append(["الدور"])
        roles_sheet["A1"].font = head_font
        roles_sheet["A1"].fill = head_fill
        for label in ("ولد", "خادم", "أمين فصل", "أمين عام", "أبونا"):
            roles_sheet.append([label])
        roles_sheet.column_dimensions["A"].width = 20

        churches_sheet = book.create_sheet("الكنائس")
        churches_sheet.append(["الكنيسة"])
        churches_sheet["A1"].font = head_font
        churches_sheet["A1"].fill = head_fill
        for name in self._church_names():
            churches_sheet.append([name])
        churches_sheet.column_dimensions["A"].width = 30

        out = BytesIO()
        book.save(out)
        return out.getvalue()

    # ----------------------------------------------------------------- run
    def run(
        self,
        file: UploadFile,
        *,
        dry_run: bool = True,
        default_role: str | None = None,
        default_class_id: int | None = None,
        decisions: dict[str, int | str] | None = None,
    ) -> dict:
        ensure_person_writer(self.user)
        rows = self._read(file)
        prepared, errors = self._prepare(rows, default_role, default_class_id)

        decisions = decisions or {}
        if not dry_run:
            self._apply(prepared, decisions)

        return self._report(prepared, errors, dry_run)

    # ---------------------------------------------------------------- read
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
        sheet = book.active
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
        if "full_name" not in columns:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="مفيش عمود «الاسم» في الملف.",
            )

        out: list[dict] = []
        for number, raw in enumerate(rows[1:], start=2):
            if all(cell is None or (isinstance(cell, str) and not cell.strip()) for cell in raw):
                continue
            record = {"row": number}
            for key, index in columns.items():
                record[key] = raw[index] if index < len(raw) else None
            out.append(record)
        return out

    # ------------------------------------------------------------- prepare
    def _prepare(
        self,
        rows: list[dict],
        default_role: str | None,
        default_class_id: int | None,
    ) -> tuple[list[dict], list[dict]]:
        all_classes = self._classes()
        class_maps: dict[int, dict[str, SchoolClass]] = {}
        roles = {row.name: row for row in self.db.query(Role).all()}
        fallback_role = _role_name(default_role or "")
        fallback_class = (
            self._class(default_class_id) if default_class_id is not None else None
        )
        default_church_id = self.church_for(None)
        churches = self._churches_by_name()
        every_church = self._churches_by_name(only_mine=False)
        wide_grant = has_role(self.user, RoleEnum.SUPER_ADMIN, RoleEnum.ABONA)

        prepared: list[dict] = []
        errors: list[dict] = []
        # One human may hold several rows (a servant in two classes, an amin over
        # three): rows are joined by phone, then by name.
        file_people: dict[tuple, dict] = {}
        file_assignments: dict[tuple, int] = {}

        for record in rows:
            row = record["row"]
            name = _text(record.get("full_name"))
            if not name:
                errors.append(
                    {"row": row, "name": "", "error": "الاسم مطلوب."}
                )
                continue

            role_name = _role_name(record.get("role")) or fallback_role
            if not role_name or role_name not in roles:
                errors.append(
                    {
                        "row": row,
                        "name": name,
                        "error": "الدور غير معروف - اكتب ولد أو خادم أو أمين.",
                    }
                )
                continue
            role = roles[role_name]

            if role_name in ("GENERAL_ADMIN", "ABONA") and not wide_grant:
                errors.append(
                    {
                        "row": row,
                        "name": name,
                        "error": (
                            f"الدور «{self._role_label(role_name)}» بيتضاف من "
                            "الأدمن العام أو أبونا بس."
                        ),
                    }
                )
                continue
            if role_name == "ADMIN" and not is_manager(self.user):
                errors.append(
                    {
                        "row": row,
                        "name": name,
                        "error": "دور أمين الفصل بيتضاف من أدمن فأعلى.",
                    }
                )
                continue

            church_name = _text(record.get("church_name"))
            if church_name:
                church = churches.get(normalise_name(church_name))
                if church is None:
                    known = every_church.get(normalise_name(church_name))
                    errors.append(
                        {
                            "row": row,
                            "name": name,
                            "error": (
                                f"الكنيسة «{church_name}» مش موجودة."
                                if known is None
                                else f"مش مسموح تكتب في كنيسة «{church_name}»."
                            ),
                        }
                    )
                    continue
                church_id = church.id
            else:
                church_id = default_church_id

            if church_id not in class_maps:
                class_maps[church_id] = {
                    normalise_name(klass.name): klass
                    for klass in all_classes
                    if klass.church_id == church_id
                }
            church_classes = class_maps[church_id]

            class_name = _text(record.get("class_name"))
            klass = church_classes.get(normalise_name(class_name)) if class_name else None
            if klass is None and not class_name:
                if fallback_class is not None and fallback_class.church_id == church_id:
                    klass = fallback_class
            if klass is None and role_name not in FREE_ROLES:
                errors.append(
                    {
                        "row": row,
                        "name": name,
                        "error": (
                            f"الفصل «{class_name}» غير معروف."
                            if class_name
                            else "الفصل مطلوب لهذا الدور."
                        ),
                    }
                )
                continue

            phone = _phone(record.get("phone"))
            person_key = (
                (church_id, "phone", phone)
                if phone
                else (church_id, "name", normalise_name(name))
            )
            assignment_key = person_key + (
                role.id,
                klass.id if klass is not None else None,
            )
            earlier_row = file_assignments.get(assignment_key)
            if earlier_row is not None:
                errors.append(
                    {
                        "row": row,
                        "name": name,
                        "error": f"نفس التعيين مكرر في الملف (صف {earlier_row}).",
                    }
                )
                continue
            file_assignments[assignment_key] = row
            earlier_person = file_people.get(person_key)

            try:
                birth_date = _date(record.get("birth_date"))
            except ValueError as exc:
                errors.append({"row": row, "name": name, "error": str(exc)})
                continue

            gender = _GENDER_ALIASES.get(
                normalise_name(_text(record.get("gender")) or ""), GenderEnum.MALE
            )
            zone = _text(record.get("zone"))
            address = _text(record.get("address"))
            father_name = _father(record.get("father_name"))
            national_id = _text(record.get("national_id"))
            issue_flag = _flag(record.get("issue_flag"))

            person, matched_by, candidates = self._match_person(
                church_id, phone, name
            )
            action = "create"
            message = ""
            if candidates:
                action = "ambiguous"
                message = "فيه أكتر من شخص بنفس الاسم - اختار نفس الشخص."
            elif person is not None:
                if self._assignment_exists(
                    person.id, role.id, klass.id if klass else None, church_id
                ):
                    action = "skip"
                    message = "الشخص ده ليه نفس الدور في نفس الفصل بالفعل."
                else:
                    action = "assign"
                    message = (
                        "رقم التليفون موجود بالفعل - هيتضاف التعيين بس."
                        if matched_by == "phone"
                        else "الاسم موجود بالفعل - هيتضاف التعيين بس."
                    )
            elif earlier_person is not None:
                action = "assign"
                matched_by = "file"
                message = (
                    f"نفس الشخص في صف {earlier_person['row']} — "
                    "هيتضاف له تعيين تاني."
                )

            if action != "ambiguous":
                if earlier_person is None:
                    file_people[person_key] = {"row": row, "person": person}

            prepared.append(
                {
                    "_church_id": church_id,
                    "_class": klass,
                    "_person_key": person_key,
                    "church_name": self._church_name(church_id),
                    "row": row,
                    "name": name,
                    "phone": phone,
                    "phone_2": _phone(record.get("phone_2")),
                    "gender": gender,
                    "birth_date": birth_date,
                    "zone": zone,
                    "address": address,
                    "father_name": father_name,
                    "national_id": national_id,
                    "issue_flag": issue_flag,
                    "note": _text(record.get("note")),
                    "role": role_name,
                    "role_id": role.id,
                    "role_label": self._role_label(role_name),
                    "class_id": klass.id if klass is not None else None,
                    "class_name": klass.name if klass is not None else None,
                    "action": action,
                    "message": message,
                    "matched_by": matched_by,
                    "person_id": person.id if person is not None else None,
                    "person_name": person.full_name if person is not None else None,
                    "candidates": candidates,
                }
            )
        return prepared, errors

    # --------------------------------------------------------------- apply
    def _apply(self, prepared: list[dict], decisions: dict[str, int | str]) -> None:
        created: dict[tuple, Person] = {}
        for item in prepared:
            choice = decisions.get(str(item["row"]))
            if item["action"] == "error":
                continue
            if item["action"] == "skip":
                continue
            if item["action"] == "ambiguous":
                if choice in (None, "", "skip"):
                    item["applied"] = False
                    item["message"] = "اتساب للمراجعة."
                    continue
                if choice == "new":
                    person = None
                else:
                    person = self.db.query(Person).filter(
                        Person.id == int(choice),
                        Person.church_id == item["_church_id"],
                    ).first()
                    if person is None:
                        item["applied"] = False
                        item["message"] = "الشخص المختار مش موجود."
                        continue
                    if self._assignment_exists(
                        person.id,
                        item["role_id"],
                        item["_class"].id if item["_class"] else None,
                        item["_church_id"],
                    ):
                        item["action"] = "skip"
                        item["applied"] = False
                        item["message"] = "التعيين موجود بالفعل."
                        continue
                    item["person_id"] = person.id
                    item["person_name"] = person.full_name
                    item["action"] = "assign"
            else:
                person = (
                    self.db.query(Person).filter(Person.id == item["person_id"]).first()
                    if item["person_id"]
                    else None
                )

            if person is None:
                key = item["_person_key"]
                person = created.get(key)
                if person is None:
                    person = Person(
                        church_id=item["_church_id"],
                        full_name=item["name"],
                        phone=item["phone"],
                        phone_2=item["phone_2"],
                        gender=item["gender"],
                        birth_date=item["birth_date"],
                        zone=item["zone"],
                        address=item["address"],
                        father_name=item["father_name"],
                        national_id=item["national_id"],
                        note=item["note"],
                        issue_flag=item["issue_flag"],
                    )
                    self.db.add(person)
                    self.db.flush()
                    created[key] = person
                    item["action"] = "create"
                item["person_id"] = person.id
                item["person_name"] = person.full_name

            assignment = UserAssignment(
                church_id=item["_church_id"],
                person_id=person.id,
                role_id=item["role_id"],
                class_id=item["_class"].id if item["_class"] else None,
                is_active=True,
            )
            self.db.add(assignment)
            self.db.flush()
            item["applied"] = True
            item["assignment_id"] = assignment.id

        commit(self.db, "people import")

    def _link_group(self, item: dict, boy_assignment: UserAssignment) -> None:
        """File a freshly imported boy under his named servant, when both exist."""
        needle = normalise_name(item["teacher_name"])
        class_id = item["_class"].id if item["_class"] else None
        rows = (
            self.db.query(UserAssignment)
            .join(Role, Role.id == UserAssignment.role_id)
            .join(Person, Person.id == UserAssignment.person_id)
            .filter(
                UserAssignment.church_id == item["_church_id"],
                UserAssignment.class_id == class_id,
                UserAssignment.is_active.is_(True),
                Role.name == "TEACHER",
            )
            .all()
        )
        teacher = next(
            (row for row in rows if normalise_name(row.person.full_name) == needle),
            None,
        )
        if teacher is None:
            return
        exists = (
            self.db.query(Group)
            .filter(Group.boy_assignment_id == boy_assignment.id)
            .first()
        )
        if exists is not None:
            return
        self.db.add(
            Group(
                church_id=item["_church_id"],
                teacher_assignment_id=teacher.id,
                boy_assignment_id=boy_assignment.id,
            )
        )
        self.db.flush()

    # -------------------------------------------------------------- report
    def _report(self, prepared: list[dict], errors: list[dict], dry_run: bool) -> dict:
        counts = {
            "rows": len(prepared) + len(errors),
            "create": 0,
            "assign": 0,
            "skip": 0,
            "ambiguous": 0,
        }
        rows = []
        for item in prepared:
            counts[item["action"]] = counts.get(item["action"], 0) + 1
            rows.append(
                {
                    "row": item["row"],
                    "name": item["name"],
                    "phone": item["phone"],
                    "role": item["role"],
                    "role_label": item["role_label"],
                    "church_name": item.get("church_name"),
                    "class_id": item["class_id"],
                    "class_name": item["class_name"],
                    "action": item["action"],
                    "message": item["message"],
                    "matched_by": item["matched_by"],
                    "person_id": item.get("person_id"),
                    "person_name": item.get("person_name"),
                    "candidates": item["candidates"],
                }
            )
        counts["errors"] = len(errors)
        return {
            "dry_run": dry_run,
            "summary": counts,
            "rows": rows,
            "errors": errors,
        }

    # ------------------------------------------------------------- lookups
    def _church_query(self, only_mine: bool = True):
        query = self.db.query(Church)
        if only_mine:
            ids = my_church_ids(self.user)
            if ids is not None:
                query = query.filter(Church.id.in_(ids or [-1]))
        return query

    def _churches_by_name(self, only_mine: bool = True) -> dict[str, Church]:
        return {
            normalise_name(church.name): church
            for church in self._church_query(only_mine).all()
        }

    def _church_names(self) -> list[str]:
        return [
            church.name
            for church in self._church_query().order_by(Church.name).all()
        ]

    def _church_name(self, church_id: int) -> str:
        church = self.db.get(Church, church_id)
        return church.name if church is not None else ""

    def _default_church_name(self) -> str:
        return self._church_name(self.church_for(None))

    def _classes(self) -> list[SchoolClass]:
        return ClassService(self.db, self.user).list()

    def _class(self, class_id: int) -> SchoolClass:
        klass = (
            self.db.query(SchoolClass)
            .filter(
                SchoolClass.id == class_id,
                SchoolClass.church_id == self.church_for(None),
            )
            .first()
        )
        if klass is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="الفصل المختار مش موجود في كنيستك.",
            )
        return klass

    def _assignment_exists(
        self, person_id: int, role_id: int, class_id: int | None, church_id: int
    ) -> bool:
        query = self.db.query(UserAssignment).filter(
            UserAssignment.person_id == person_id,
            UserAssignment.role_id == role_id,
            UserAssignment.church_id == church_id,
        )
        if class_id is None:
            query = query.filter(UserAssignment.class_id.is_(None))
        else:
            query = query.filter(UserAssignment.class_id == class_id)
        return query.first() is not None

    def _match_person(
        self, church_id: int, phone: str | None, name: str
    ) -> tuple[Person | None, str | None, list[dict]]:
        """Phone first, then the name - an unsure name match is a question.

        Returns ``(person, matched_by, candidates)``. ``candidates`` is non-empty
        only when several people share the name and the phone decided nothing.
        """
        if phone:
            person = (
                self.db.query(Person).filter(Person.phone == phone).first()
            )
            if person is not None:
                if person.church_id != church_id:
                    return None, None, []
                return person, "phone", []

        needle = normalise_name(name)
        people = (
            self.db.query(Person)
            .filter(Person.church_id == church_id)
            .all()
        )
        matches = [p for p in people if normalise_name(p.full_name) == needle]
        if len(matches) == 1:
            return matches[0], "name", []
        if len(matches) > 1:
            return None, None, [
                {
                    "person_id": p.id,
                    "full_name": p.full_name,
                    "phone": p.phone,
                    "roles": self._person_roles(p.id),
                }
                for p in matches
            ]
        return None, None, []

    def _person_roles(self, person_id: int) -> list[str]:
        rows = (
            self.db.query(Role.name)
            .join(UserAssignment, UserAssignment.role_id == Role.id)
            .filter(UserAssignment.person_id == person_id)
            .all()
        )
        return sorted({row[0] for row in rows})

    @staticmethod
    def _role_label(role_name: str) -> str:
        return {
            "BOY": "ولد",
            "TEACHER": "خادم",
            "ADMIN": "أمين فصل",
            "GENERAL_ADMIN": "أمين عام (مرحلة)",
            "ABONA": "أبونا",
        }.get(role_name, role_name)

