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
    normalise_name,
    normalise_phone,
)
from app.features.group.models.group import Group
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.school_class.services import ClassService
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import GenderEnum

logger = get_logger(__name__)

SHEET = "الشعب"
EXTENSIONS = (".xlsx", ".xlsm")

#: The template columns, in order. ``key`` is the internal name.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("full_name", "الاسم"),
    ("phone", "التليفون"),
    ("role", "الدور"),
    ("class_name", "الفصل"),
    ("phone_2", "هاتف بديل"),
    ("birth_date", "تاريخ الميلاد"),
    ("gender", "النوع"),
    ("teacher_name", "خادم المجموعة"),
    ("note", "ملاحظة"),
)

#: Anything a sheet header may be called, folded by ``normalise_name``.
HEADER_ALIASES: dict[str, set[str]] = {
    "full_name": {"الاسم", "اسم", "name", "full_name", "اسم الشخص", "اسم الشخص كامل"},
    "phone": {"التليفون", "الهاتف", "هاتف", "phone", "الموبايل", "رقم الهاتف", "الرقم"},
    "role": {"الدور", "role", "الصفة", "الوظيفة"},
    "class_name": {"الفصل", "class", "class_name", "الصف", "الشعبة", "اسم الفصل"},
    "phone_2": {"هاتف بديل", "الهاتف البديل", "phone_2", "رقم بديل"},
    "birth_date": {"تاريخ الميلاد", "الميلاد", "birth_date"},
    "gender": {"النوع الاجتماعي", "gender", "الجنس"},
    "teacher_name": {"خادم المجموعة", "الخادم", "teacher_name", "اسم الخادم", "خادم"},
    "note": {"ملاحظة", "ملاحظات", "note", "ملحوظة"},
}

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
    "admin": "ADMIN",
    "امين مرحله": "GENERAL_ADMIN",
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
        """A workbook ready to fill: the columns, two examples, the classes."""
        ensure_person_writer(self.user)
        book = Workbook()
        sheet = book.active
        sheet.title = SHEET

        head_font = Font(bold=True, color="FFFFFF")
        head_fill = PatternFill("solid", fgColor="1E2A4A")
        for index, (_, label) in enumerate(COLUMNS, start=1):
            cell = sheet.cell(row=1, column=index, value=label)
            cell.font = head_font
            cell.fill = head_fill
            sheet.column_dimensions[get_column_letter(index)].width = max(
                14, len(label) + 6
            )

        classes = self._classes()
        first = classes[0].name if classes else "تالتة"
        sheet.append(["مينا سامح", "01000000000", "ولد", first, "", "2018-05-01", "ذكر", "", ""])
        sheet.append(["مريم عاطف", "01100000000", "خادم", first, "", "", "أنثى", "", ""])
        sheet.freeze_panes = "A2"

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
        for label in ("ولد", "خادم", "أمين", "أمين مرحلة"):
            roles_sheet.append([label])
        roles_sheet.column_dimensions["A"].width = 20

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
        classes = {normalise_name(row.name): row for row in self._classes()}
        roles = {row.name: row for row in self.db.query(Role).all()}
        fallback_role = _role_name(default_role or "")
        fallback_class = (
            self._class(default_class_id) if default_class_id is not None else None
        )
        church_id = self.church_for(None)

        prepared: list[dict] = []
        errors: list[dict] = []
        seen_phones: dict[str, int] = {}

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

            class_name = _text(record.get("class_name"))
            klass = classes.get(normalise_name(class_name)) if class_name else None
            if klass is None and not class_name:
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
            if phone and phone in seen_phones:
                errors.append(
                    {
                        "row": row,
                        "name": name,
                        "error": f"التليفون مكرر في الملف (صف {seen_phones[phone]}).",
                    }
                )
                continue
            if phone:
                seen_phones[phone] = row

            try:
                birth_date = _date(record.get("birth_date"))
            except ValueError as exc:
                errors.append({"row": row, "name": name, "error": str(exc)})
                continue

            gender = _GENDER_ALIASES.get(
                normalise_name(_text(record.get("gender")) or ""), GenderEnum.MALE
            )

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

            prepared.append(
                {
                    "_church_id": church_id,
                    "_class": klass,
                    "row": row,
                    "name": name,
                    "phone": phone,
                    "phone_2": _phone(record.get("phone_2")),
                    "gender": gender,
                    "birth_date": birth_date,
                    "note": _text(record.get("note")),
                    "role": role_name,
                    "role_id": role.id,
                    "role_label": self._role_label(role_name),
                    "class_id": klass.id if klass is not None else None,
                    "class_name": klass.name if klass is not None else None,
                    "teacher_name": _text(record.get("teacher_name")),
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
                key = (normalise_name(item["name"]), item["phone"])
                person = created.get(key)
                if person is None:
                    person = Person(
                        church_id=item["_church_id"],
                        full_name=item["name"],
                        phone=item["phone"],
                        phone_2=item["phone_2"],
                        gender=item["gender"],
                        birth_date=item["birth_date"],
                        note=item["note"],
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

            if item["role"] == "BOY" and item["teacher_name"] and item["_class"]:
                self._link_group(item, assignment)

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
            "ADMIN": "أمين",
            "GENERAL_ADMIN": "أمين مرحلة",
            "ABONA": "أبونا",
        }.get(role_name, role_name)

