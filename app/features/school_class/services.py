"""Class catalogue (الفصول) - the anchor every permission scope resolves to."""
from __future__ import annotations

import re

from fastapi import HTTPException, status
from sqlalchemy.orm import Query

from app.core.data.base import BaseService
from app.core.data.common import (
    CLASS_KEEPERS,
    apply_update,
    commit,
    default_church_id,
    deny,
    ensure_roles,
    is_unrestricted,
    my_class_ids,
    normalise_name,
    scope_attendance,
    scope_church,
)
from app.features.attendance.models.attend import Attend
from app.features.promotion.models import ServiceYear
from app.features.promotion.services import academic_year_bounds, year_key
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.features.school_class.models.school_class import SchoolClass
from app.features.school_class.schemas.school_class import (
    ClassYearsOut,
    SchoolClassCreate,
    SchoolClassUpdate,
)


def _next_year_label(name: str) -> str | None:
    """Next label after ``name`` (``2026/2027`` -> ``2027/2028``, ``1473`` -> ``1474``)."""
    parts = re.findall(r"\d+", name or "")
    if len(parts) >= 2:
        start, end = int(parts[0]), int(parts[1])
        if end <= start:
            return None
        return f"{str(start + 1).zfill(len(parts[0]))}/{str(end + 1).zfill(len(parts[1]))}"
    if len(parts) == 1 and len(parts[0]) >= 4:
        return str(int(parts[0]) + 1).zfill(len(parts[0]))
    return None


class ClassService(BaseService):
    """Reads are open to every login (a grade label leaks nothing); only the
    class amin or the super admin may create / rename / retire a class - a
    stage amin works the classes he was given.
    """


    def query(self) -> Query:
        # Church first: no tenant may ever read a class of another church.
        return scope_church(self.db.query(SchoolClass), SchoolClass, self.user)

    def list(self) -> list[SchoolClass]:
        return (
            self.query()
            .order_by(
                SchoolClass.academic_year.desc(),
                SchoolClass.sort_order.asc().nulls_last(),
                SchoolClass.id,
            )
            .all()
        )

    def get(self, class_id: int) -> SchoolClass:
        school_class = self.query().filter(SchoolClass.id == class_id).first()
        if school_class is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Class {class_id} not found.",
            )
        return school_class

    def create(self, data: SchoolClassCreate) -> SchoolClass:
        ensure_roles(self.user, *CLASS_KEEPERS)
        church_id = self.church_for(getattr(data, "church_id", None))
        self._validate_next_class(
            church_id, data.next_class_id
        )
        sort_order = data.sort_order
        if sort_order is None:
            last = (
                self.db.query(SchoolClass.sort_order)
                .filter(
                    SchoolClass.church_id == church_id,
                    SchoolClass.sort_order.is_not(None),
                )
                .order_by(SchoolClass.sort_order.desc())
                .first()
            )
            sort_order = (last[0] if last is not None else 0) + 1
        school_class = SchoolClass(
            name=data.name.strip(),
            academic_year=data.academic_year,
            church_id=church_id,
            sort_order=sort_order,
            next_class_id=data.next_class_id,
            is_terminal=bool(data.is_terminal),
        )
        self.db.add(school_class)
        commit(self.db, f"Class create name={data.name}")
        return school_class

    def update(self, class_id: int, data: SchoolClassUpdate) -> SchoolClass:
        school_class = self.get(class_id)
        ensure_roles(self.user, *CLASS_KEEPERS)
        fields = data.model_dump(exclude_unset=True)
        if "next_class_id" in fields:
            self._validate_next_class(school_class.church_id, fields["next_class_id"])
        apply_update(school_class, data, strip=("name",))
        commit(self.db, f"Class update id={class_id}")
        return school_class

    def _validate_next_class(self, church_id: int | None, next_class_id: int | None) -> None:
        if next_class_id is None:
            return
        nxt = self.db.get(SchoolClass, next_class_id)
        if nxt is None or nxt.church_id != church_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="الفصل التالي لازم يكون في نفس الكنيسة.",
            )

    def delete(self, class_id: int) -> None:
        school_class = self.get(class_id)
        ensure_roles(self.user, *CLASS_KEEPERS)
        # A class still holding active assignments is refused; this message
        # says why before the database does.
        occupied = (
            self.db.query(UserAssignment.id)
            .filter(
                UserAssignment.class_id == class_id,
                UserAssignment.is_active.is_(True),
            )
            .first()
        )
        if occupied is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Move the class's assignments out first.",
            )
        self.db.query(SchoolClass).filter(
            SchoolClass.next_class_id == class_id
        ).update({SchoolClass.next_class_id: None}, synchronize_session=False)
        self.db.delete(school_class)
        commit(self.db, f"Class delete id={class_id}")

    def years(self) -> ClassYearsOut:
        """Academic years available in the app + the effective current year.

        The current year is, in order: the year a super admin pinned as
        current, the academic year of the newest attendance record's class,
        then the newest class year.
        """
        class_years = {
            (row[0] or "").strip()
            for row in self.query().with_entities(SchoolClass.academic_year).all()
        }
        service_query = scope_church(self.db.query(ServiceYear), ServiceYear, self.user)
        service_rows = service_query.order_by(ServiceYear.is_current.desc(), ServiceYear.id.desc()).all()
        class_year_by_key = {year_key(y): y for y in class_years if y}
        names = {y for y in class_years if y}
        for row in service_rows:
            if row.name and row.name.strip() and year_key(row.name) not in class_year_by_key:
                names.add(row.name.strip())
        def _year_sort(label: str):
            key = year_key(label)
            return (int(key) if key.isdigit() else 0, label)

        ordered = sorted(names, key=_year_sort, reverse=True)
        if ordered:
            top_key = year_key(ordered[0])
            upcoming = str(int(top_key) + 1) if top_key.isdigit() else _next_year_label(ordered[0])
            if upcoming and upcoming not in {year_key(n) for n in names}:
                ordered.insert(0, upcoming)

        pinned = next(
            (
                class_year_by_key[year_key(row.name)]
                for row in service_rows
                if row.is_current and row.name and year_key(row.name) in class_year_by_key
            ),
            None,
        )
        latest = (
            scope_attendance(
                self.db,
                self.db.query(SchoolClass.academic_year).join(
                    Attend,
                    (Attend.class_id == SchoolClass.id)
                    & (Attend.church_id == SchoolClass.church_id),
                ),
                self.user,
            )
            .filter(SchoolClass.academic_year.isnot(None))
            .order_by(Attend.created_at.desc(), Attend.id.desc())
            .first()
        )
        latest_year = (latest[0] or "").strip() if latest else ""
        current = pinned or class_year_by_key.get(year_key(latest_year), "")
        if not current and class_years:
            current = sorted(class_years, reverse=True)[0]
        if not current and ordered:
            current = ordered[0]
        return ClassYearsOut(years=ordered, current_year=current or None)

    def set_current_year(self, academic_year: str) -> ClassYearsOut:
        """Super admin pins the current academic year (persisted as service year)."""
        if not is_unrestricted(self.user):
            deny("اختيار السنة الحالية متاح لمالك المنصة فقط.")
        name = (academic_year or "").strip()
        if not name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="اختار السنة الدراسية.",
            )
        selected = getattr(self.user, "selected_church_id", None)
        if selected is not None:
            church_id = int(selected)
        else:
            row = (
                self.db.query(SchoolClass.church_id)
                .filter(SchoolClass.academic_year == name)
                .first()
                or self.db.query(ServiceYear.church_id)
                .filter(ServiceYear.name == name)
                .first()
            )
            church_id = int(row[0]) if row else default_church_id(self.db)
        year = (
            self.db.query(ServiceYear)
            .filter(ServiceYear.church_id == church_id, ServiceYear.name == name)
            .first()
        )
        if year is None:
            starts_on, ends_on = academic_year_bounds(name)
            year = ServiceYear(
                church_id=church_id,
                name=name,
                starts_on=starts_on,
                ends_on=ends_on,
                is_current=False,
            )
            self.db.add(year)
            self.db.flush()
        self.db.query(ServiceYear).filter(
            ServiceYear.church_id == church_id,
            ServiceYear.id != year.id,
            ServiceYear.is_current.is_(True),
        ).update({ServiceYear.is_current: False}, synchronize_session=False)
        year.is_current = True
        commit(self.db, f"Class set current year name={name}")
        return self.years()

    def label_lookup(self) -> dict[str, int]:
        """Normalized class label -> id, so a spreadsheet's ``class_name``
        column can become a ``class_id``.

        Only the classes this login may *write into* are offered (super admin:
        every class, an amin: his own), so an import can never point at a class
        the caller is not allowed to fill.
        """
        mine = my_class_ids(self.db, self.user)
        return {
            normalise_name(row.name): row.id
            for row in self.list()
            if mine is None or row.id in mine
        }
