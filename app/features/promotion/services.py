"""Annual promotion: close the old assignment, open a new one.

The old row is never edited except ``is_active=false`` + ``ended_at`` +
``end_reason``. Every attendance / follow-up / check / task record hangs off
the old assignment id, so history stays intact automatically.
"""

from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, joinedload

from app.core.data.base import BaseService
from app.core.data.common import (
    default_church_id,
    deny,
    ensure_my_church,
    get_or_404,
    is_unrestricted,
    my_class_ids,
)
import re

from app.features.attendance.models.attend import Attend
from app.features.follow_up.models.follow_up import FollowUp
from app.features.person.models.person import Person
from app.features.promotion.models import PromotionBatch, ServiceYear
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.features.wallet.models import WalletTransaction
from app.models.enums import RoleEnum

PROMOTION_ROLES = (RoleEnum.SUPER_ADMIN, RoleEnum.ABONA, RoleEnum.GENERAL_ADMIN)
SERVANT_CLOSE_ROLES = ("TEACHER", "ADMIN", "GENERAL_ADMIN")


def current_academic_year(today: date | None = None) -> str:
    today = today or date.today()
    start = today.year if today.month >= 9 else today.year - 1
    return f"{start}/{start + 1}"


def year_bounds(today: date | None = None) -> tuple[date, date]:
    today = today or date.today()
    start = today.year if today.month >= 9 else today.year - 1
    return date(start, 9, 1), date(start + 1, 8, 31)


def next_year_label(name: str) -> str | None:
    """Next label after ``name`` (``1743`` -> ``1744``, ``2026/2027`` -> ``2027/2028``)."""
    parts = re.findall(r"\d+", name or "")
    if len(parts) >= 2:
        start, end = int(parts[0]), int(parts[1])
        if end <= start:
            return None
        return f"{str(start + 1).zfill(len(parts[0]))}/{str(end + 1).zfill(len(parts[1]))}"
    if len(parts) == 1 and len(parts[0]) >= 4:
        return str(int(parts[0]) + 1).zfill(len(parts[0]))
    return None


def academic_year_bounds(name: str) -> tuple[date, date]:
    """Map a class academic year (``2027/2028``) to its start / end dates."""
    import re

    found = re.findall(r"\d{2,4}", name or "")
    try:
        start = int(found[0])
        end = int(found[1])
        if start < 100:
            start += 2000
        if end < 100:
            end += 2000
        if end <= start:
            end = start + 1
        return date(start, 9, 1), date(end, 8, 31)
    except (IndexError, ValueError):
        return year_bounds()


def ensure_current_service_year(db, church_id: int) -> ServiceYear:
    """Return the church's current service year, creating it when missing."""
    year = (
        db.query(ServiceYear)
        .filter(ServiceYear.church_id == church_id, ServiceYear.is_current.is_(True))
        .order_by(ServiceYear.starts_on.desc(), ServiceYear.id.desc())
        .first()
    )
    if year is not None:
        return year
    year = (
        db.query(ServiceYear)
        .filter(ServiceYear.church_id == church_id)
        .order_by(ServiceYear.starts_on.desc(), ServiceYear.id.desc())
        .first()
    )
    if year is not None:
        year.is_current = True
        db.flush()
        return year
    starts_on, ends_on = year_bounds()
    year = ServiceYear(
        church_id=church_id,
        name=current_academic_year(),
        starts_on=starts_on,
        ends_on=ends_on,
        is_current=True,
    )
    db.add(year)
    db.flush()
    return year


def resolve_service_year(
    db, church_id: int, service_year_id: int | None = None
) -> ServiceYear:
    if service_year_id is None:
        return ensure_current_service_year(db, church_id)
    year = db.get(ServiceYear, int(service_year_id))
    if year is None or year.church_id != church_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="السنة الخدمية مش موجودة في الكنيسة دي.",
        )
    return year


class ServiceYearService(BaseService):
    def _church_id(self, requested: int | None = None) -> int:
        if is_unrestricted(self.user):
            selected = getattr(self.user, "selected_church_id", None)
            if requested is not None:
                ensure_my_church(self.db, self.user, int(requested))
                return int(requested)
            if selected is not None:
                return int(selected)
            return default_church_id(self.db)
        if requested is not None and int(requested) != self.user.church_id:
            deny("مش مسموح بالوصول للكنيسة دي.")
        if self.user.church_id is None:
            deny("الحساب مش مربوط بكنيسة.")
        return int(self.user.church_id)

    def _ensure_writer(self, church_id: int) -> None:
        if is_unrestricted(self.user) or "ABONA" in _roles(self.user):
            ensure_my_church(self.db, self.user, church_id)
            return
        deny("إدارة السنة الخدمية متاحة لأبونا أو مالك المنصة.")

    def _sync_class_years(self, church_id: int) -> None:
        """Turn every class academic year into a service year when missing.

        A class can be created with ``2027/2028`` before anyone adds that
        service year, so the promotion dropdowns never show the new year.
        """
        names = {
            (name or "").strip()
            for (name,) in self.db.query(SchoolClass.academic_year)
            .filter(SchoolClass.church_id == church_id)
            .distinct()
        }
        names.discard("")
        if not names:
            return
        existing = {
            name
            for (name,) in self.db.query(ServiceYear.name).filter(
                ServiceYear.church_id == church_id
            )
        }
        for name in sorted(names - existing):
            starts_on, ends_on = academic_year_bounds(name)
            self.db.add(
                ServiceYear(
                    church_id=church_id,
                    name=name,
                    starts_on=starts_on,
                    ends_on=ends_on,
                    is_current=False,
                )
            )
        # The following year is always available so a class can be promoted
        # into it before any class of that year exists.
        ordered = sorted(names | existing, reverse=True)
        upcoming = next_year_label(ordered[0]) if ordered else None
        if upcoming and upcoming not in names and upcoming not in existing:
            starts_on, ends_on = academic_year_bounds(upcoming)
            self.db.add(
                ServiceYear(
                    church_id=church_id,
                    name=upcoming,
                    starts_on=starts_on,
                    ends_on=ends_on,
                    is_current=False,
                )
            )
        self.db.flush()

    def list(self) -> list[ServiceYear]:
        church_id = self._church_id()
        ensure_current_service_year(self.db, church_id)
        self._sync_class_years(church_id)
        self.db.commit()
        return (
            self.db.query(ServiceYear)
            .filter(ServiceYear.church_id == church_id)
            .order_by(ServiceYear.starts_on.desc(), ServiceYear.id.desc())
            .all()
        )

    def create(self, data) -> ServiceYear:
        church_id = self._church_id(getattr(data, "church_id", None))
        self._ensure_writer(church_id)
        if data.ends_on < data.starts_on:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="تاريخ النهاية لازم يكون بعد البداية.",
            )
        year = ServiceYear(
            church_id=church_id,
            name=data.name.strip(),
            starts_on=data.starts_on,
            ends_on=data.ends_on,
            is_current=False,
        )
        self.db.add(year)
        try:
            self.db.flush()
            if data.is_current:
                self._make_current(year)
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="فيه سنة خدمية بنفس الاسم.",
            )
        self.db.refresh(year)
        return year

    def update(self, year_id: int, data) -> ServiceYear:
        year = get_or_404(self.db, ServiceYear, year_id, "Service year")
        self._ensure_writer(year.church_id)
        fields = data.model_dump(exclude_unset=True)
        starts = fields.get("starts_on", year.starts_on)
        ends = fields.get("ends_on", year.ends_on)
        if ends < starts:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="تاريخ النهاية لازم يكون بعد البداية.",
            )
        for key in ("name", "starts_on", "ends_on"):
            if key in fields and fields[key] is not None:
                setattr(year, key, fields[key].strip() if key == "name" else fields[key])
        if fields.get("is_current") is True:
            self._make_current(year)
        elif fields.get("is_current") is False:
            year.is_current = False
        try:
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="فيه سنة خدمية بنفس الاسم.",
            )
        self.db.refresh(year)
        return year

    def _make_current(self, year: ServiceYear) -> None:
        self.db.query(ServiceYear).filter(
            ServiceYear.church_id == year.church_id,
            ServiceYear.id != year.id,
            ServiceYear.is_current.is_(True),
        ).update({ServiceYear.is_current: False})
        year.is_current = True


def _roles(user) -> set[str]:
    return {
        a.role.name
        for a in getattr(user, "active_assignments", [])
        if a.role is not None
    }


class PromotionService(BaseService):
    def _church_id(self, requested: int | None = None) -> int:
        if is_unrestricted(self.user):
            selected = getattr(self.user, "selected_church_id", None)
            if requested is not None:
                ensure_my_church(self.db, self.user, int(requested))
                return int(requested)
            if selected is not None:
                return int(selected)
            return default_church_id(self.db)
        if requested is not None and int(requested) != self.user.church_id:
            deny("مش مسموح بالوصول للكنيسة دي.")
        if self.user.church_id is None:
            deny("الحساب مش مربوط بكنيسة.")
        return int(self.user.church_id)

    def _ensure_writer(self, church_id: int) -> None:
        if is_unrestricted(self.user):
            ensure_my_church(self.db, self.user, church_id)
            return
        roles = {a.role.name for a in getattr(self.user, "active_assignments", [])}
        if "ABONA" in roles and self.user.church_id == church_id:
            return
        if "GENERAL_ADMIN" in roles:
            ensure_my_church(self.db, self.user, church_id)
            return
        deny("الترقية السنوية متاحة لأبونا أو أمين المرحلة أو مالك المنصة.")

    def _scope_class_ids(self, church_id: int) -> set[int] | None:
        """Classes the caller may promote; ``None`` = all classes in church."""
        if is_unrestricted(self.user):
            return None
        roles = {a.role.name for a in getattr(self.user, "active_assignments", [])}
        if "ABONA" in roles:
            return None
        return set(self.user.managed_class_ids or [])

    def _scope_classes_query(self, church_id: int) -> Query:
        return self.db.query(SchoolClass).filter(SchoolClass.church_id == church_id)

    def _year(self, church_id: int, year_id: int | None) -> ServiceYear | None:
        if year_id is None:
            return ensure_current_service_year(self.db, church_id)
        year = self.db.get(ServiceYear, int(year_id))
        if year is None or year.church_id != church_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="السنة الخدمية مش موجودة في الكنيسة دي.",
            )
        return year

    def preview(self, data) -> dict:
        """Preview one class transfer from the old year to the new year.

        Only boys whose current class already has a next class configured are
        returned; classes without a promotion order are ignored entirely.
        """
        church_id = self._church_id(data.church_id)
        self._ensure_writer(church_id)
        to_year = self._year(church_id, data.to_year_id)
        from_year = None
        if data.from_year_id is not None:
            from_year = self._year(church_id, data.from_year_id)
        scope = self._scope_class_ids(church_id)

        classes = {
            klass.id: klass
            for klass in self.db.query(SchoolClass)
            .filter(SchoolClass.church_id == church_id)
            .all()
        }
        to_classes = {
            cid: klass
            for cid, klass in classes.items()
            if (klass.academic_year or "").strip() == (to_year.name or "").strip()
        }
        target_override = None
        if getattr(data, "to_class_id", None) is not None:
            target_override = to_classes.get(int(data.to_class_id))
            if target_override is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="الفصل الجديد لازم يكون من السنة الجديدة.",
                )
        from_class_id = getattr(data, "from_class_id", None)
        if from_class_id is not None:
            from_class_id = int(from_class_id)
            klass = classes.get(from_class_id)
            if klass is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="الفصل المختار مش موجود في الكنيسة.",
                )
            if from_year is not None and (
                (klass.academic_year or "").strip() != (from_year.name or "").strip()
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="الفصل المختار مش تابع لسنة الترقية.",
                )

        query = (
            self.db.query(UserAssignment)
            .options(
                joinedload(UserAssignment.role),
                joinedload(UserAssignment.person),
                joinedload(UserAssignment.class_),
            )
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(
                UserAssignment.church_id == church_id,
                UserAssignment.is_active.is_(True),
                Role.name == "BOY",
            )
        )
        if from_year is not None:
            query = query.filter(UserAssignment.service_year_id == from_year.id)
        if from_class_id is not None:
            query = query.filter(UserAssignment.class_id == from_class_id)
        if scope is not None:
            query = query.filter(UserAssignment.class_id.in_(scope or [-1]))

        items: list[dict] = []
        summary = {"total": 0, "promote": 0}
        for assignment in query.order_by(UserAssignment.id).all():
            if assignment.service_year_id == to_year.id:
                continue
            klass = assignment.class_ or classes.get(assignment.class_id)
            person = assignment.person
            if klass is None:
                continue
            # Classes without a configured next class never show up here.
            if klass.is_terminal or klass.next_class_id is None or klass.next_class_id == klass.id:
                continue
            nxt = classes.get(klass.next_class_id)
            proposed = target_override
            if proposed is None:
                if nxt is None or nxt.church_id != church_id:
                    continue
                if (nxt.academic_year or "").strip() != (to_year.name or "").strip():
                    continue
                proposed = nxt
            summary["total"] += 1
            summary["promote"] += 1
            items.append(
                {
                    "assignment_id": assignment.id,
                    "person_id": assignment.person_id,
                    "full_name": person.full_name if person is not None else "",
                    "role_name": "BOY",
                    "from_class_id": klass.id,
                    "from_class_name": klass.name,
                    "proposed_class_id": proposed.id,
                    "proposed_class_name": proposed.name,
                    "action": "promote",
                }
            )
        self.db.commit()
        return {
            "church_id": church_id,
            "from_year_id": from_year.id if from_year is not None else None,
            "to_year_id": to_year.id,
            "from_class_id": from_class_id,
            "to_class_id": target_override.id if target_override is not None else None,
            "items": items,
            "summary": summary,
        }

    def commit(self, data) -> dict:
        church_id = self._church_id(data.church_id)
        self._ensure_writer(church_id)
        to_year = self._year(church_id, data.to_year_id)
        from_year = None
        if data.from_year_id is not None:
            from_year = self._year(church_id, data.from_year_id)
        scope = self._scope_class_ids(church_id)
        year_already_promoted = (
            self.db.query(PromotionBatch.id)
            .filter(
                PromotionBatch.church_id == church_id,
                PromotionBatch.kind == "boys",
                PromotionBatch.action == "promote",
                PromotionBatch.to_year_id == to_year.id,
            )
            .first()
            is not None
        )
        classes = {
            klass.id: klass
            for klass in self.db.query(SchoolClass)
            .filter(SchoolClass.church_id == church_id)
            .all()
        }
        role_boy = self.db.query(Role).filter(Role.name == "BOY").first()
        if role_boy is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="دور الأولاد مش موجود.",
            )

        # Validate every decision before touching a row: the whole batch is one
        # transaction, so one bad row rolls everything back.
        prepared: list[tuple] = []
        seen: set[int] = set()
        for decision in data.decisions:
            if decision.assignment_id in seen:
                continue
            seen.add(decision.assignment_id)
            assignment = (
                self.db.query(UserAssignment)
                .options(
                    joinedload(UserAssignment.role),
                    joinedload(UserAssignment.class_),
                )
                .filter(
                    UserAssignment.id == decision.assignment_id,
                    UserAssignment.church_id == church_id,
                )
                .first()
            )
            if assignment is None or not assignment.is_active:
                prepared.append((decision, None, "skipped"))
                continue
            if (
                year_already_promoted
                and assignment.service_year_id == to_year.id
                and decision.action not in ("close", "year_closed")
            ):
                prepared.append((decision, assignment, "skipped"))
                continue
            if scope is not None and assignment.class_id not in scope:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="فيه تعيين خارج نطاق فصولك.",
                )
            target_class = None
            if decision.action in ("promote", "move", "stay"):
                target_id = decision.to_class_id
                if target_id is None and decision.action == "promote":
                    current = classes.get(assignment.class_id)
                    target_id = current.next_class_id if current is not None else None
                if target_id is None and decision.action == "stay":
                    target_id = assignment.class_id
                target_class = classes.get(target_id) if target_id is not None else None
                if target_class is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"الفصل {target_id} مش موجود في الكنيسة.",
                    )
                if (target_class.academic_year or "").strip() != (to_year.name or "").strip():
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="الفصل الجديد لازم يكون من السنة الجديدة.",
                    )
                if scope is not None and target_class.id not in scope:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="مش مسموح تنقل ولد لفصل خارج نطاقك.",
                    )
                if decision.action == "move" and target_class.id == assignment.class_id:
                    decision.action = "stay"
            prepared.append((decision, assignment, "ok"))

        closed = created = skipped = 0
        results: list[dict] = []
        today = date.today()
        try:
            for decision, assignment, state in prepared:
                if state != "ok" or assignment is None:
                    skipped += 1
                    results.append(
                        {
                            "assignment_id": decision.assignment_id,
                            "status": "skipped",
                        }
                    )
                    continue

                if decision.action in ("close", "year_closed"):
                    assignment.is_active = False
                    assignment.ended_at = today
                    assignment.end_reason = (
                        "left" if decision.action == "close" else "year_closed"
                    )
                    closed += 1
                    results.append(
                        {"assignment_id": assignment.id, "status": "closed"}
                    )
                    self.db.flush()
                    continue

                target_id = (
                    decision.to_class_id
                    if decision.to_class_id is not None
                    else (
                        assignment.class_.next_class_id
                        if decision.action == "promote"
                        and assignment.class_ is not None
                        else assignment.class_id
                    )
                )
                target_class = classes.get(target_id)
                if target_class is None:
                    skipped += 1
                    results.append(
                        {
                            "assignment_id": assignment.id,
                            "status": "skipped",
                            "reason": "no_target_class",
                        }
                    )
                    continue

                existing = (
                    self.db.query(UserAssignment.id)
                    .filter(
                        UserAssignment.id != assignment.id,
                        UserAssignment.person_id == assignment.person_id,
                        UserAssignment.role_id == assignment.role_id,
                        UserAssignment.church_id == church_id,
                        UserAssignment.service_year_id == to_year.id,
                        UserAssignment.class_id == target_class.id,
                        UserAssignment.is_active.is_(True),
                    )
                    .first()
                )
                if existing is not None:
                    skipped += 1
                    results.append(
                        {
                            "assignment_id": assignment.id,
                            "status": "skipped",
                            "reason": "already_in_year",
                        }
                    )
                    continue

                old_class_id = assignment.class_id
                if decision.action == "stay" and target_class.id == old_class_id:
                    end_reason = "year_closed"
                elif target_class.id != old_class_id and decision.action in (
                    "promote",
                    "move",
                ):
                    end_reason = "promoted" if decision.action == "promote" else "moved"
                else:
                    end_reason = "promoted"
                assignment.is_active = False
                assignment.ended_at = today
                assignment.end_reason = end_reason
                self.db.flush()

                new_assignment = UserAssignment(
                    church_id=church_id,
                    person_id=assignment.person_id,
                    role_id=assignment.role_id,
                    class_id=target_class.id,
                    service_year_id=to_year.id,
                    is_active=True,
                )
                self.db.add(new_assignment)
                self.db.flush()
                closed += 1
                created += 1
                results.append(
                    {
                        "assignment_id": assignment.id,
                        "new_assignment_id": new_assignment.id,
                        "status": "promoted",
                        "to_class_id": target_class.id,
                    }
                )

            batch = PromotionBatch(
                church_id=church_id,
                kind="boys",
                action="promote",
                from_year_id=from_year.id if from_year is not None else None,
                to_year_id=to_year.id,
                created_by=self.user.id,
                total_rows=len(prepared),
                closed_count=closed,
                created_count=created,
                skipped_count=skipped,
                details=results,
            )
            self.db.add(batch)
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="تعارض في الترقية — أعد التحميل وجرب تاني.",
            )
        except Exception:
            self.db.rollback()
            raise
        self.db.refresh(batch)
        return {
            "batch_id": batch.id,
            "closed": closed,
            "created": created,
            "skipped": skipped,
            "items": results,
        }

    def close_servants(self, data) -> dict:
        church_id = self._church_id(data.church_id)
        self._ensure_writer(church_id)
        to_year = self._year(church_id, data.to_year_id)
        scope = self._scope_class_ids(church_id)

        query = (
            self.db.query(UserAssignment)
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(
                UserAssignment.church_id == church_id,
                UserAssignment.is_active.is_(True),
                UserAssignment.class_id.is_not(None),
                Role.name.in_(list(SERVANT_CLOSE_ROLES)),
            )
        )
        if data.assignment_ids:
            query = query.filter(UserAssignment.id.in_(data.assignment_ids))
        if scope is not None:
            query = query.filter(UserAssignment.class_id.in_(scope or [-1]))

        today = date.today()
        closed = 0
        rows: list[dict] = []
        for assignment in query.order_by(UserAssignment.id).all():
            assignment.is_active = False
            assignment.ended_at = today
            assignment.end_reason = "year_closed"
            closed += 1
            rows.append(
                {
                    "assignment_id": assignment.id,
                    "person_id": assignment.person_id,
                    "class_id": assignment.class_id,
                }
            )
        batch = PromotionBatch(
            church_id=church_id,
            kind="servants",
            action="year_closed",
            to_year_id=to_year.id,
            created_by=self.user.id,
            total_rows=len(rows),
            closed_count=closed,
            created_count=0,
            skipped_count=0,
            details=rows,
        )
        self.db.add(batch)
        self.db.commit()
        self.db.refresh(batch)
        return {"batch_id": batch.id, "closed": closed}

    def batches(self, church_id: int | None = None) -> list[PromotionBatch]:
        resolved = self._church_id(church_id)
        self._ensure_writer(resolved)
        return (
            self.db.query(PromotionBatch)
            .filter(PromotionBatch.church_id == resolved)
            .order_by(PromotionBatch.id.desc())
            .limit(30)
            .all()
        )

    def _effective_current_year_name(self, church_id: int) -> str | None:
        """Same rule as the classes page: pinned year, then latest attendance year."""
        class_years = {
            (row[0] or "").strip()
            for row in self.db.query(SchoolClass.academic_year)
            .filter(SchoolClass.church_id == church_id)
            .all()
        }
        class_years.discard("")
        pinned = (
            self.db.query(ServiceYear)
            .filter(
                ServiceYear.church_id == church_id,
                ServiceYear.is_current.is_(True),
            )
            .order_by(ServiceYear.id.desc())
            .all()
        )
        for year in pinned:
            if (year.name or "").strip() in class_years:
                return year.name.strip()
        latest = (
            self.db.query(SchoolClass.academic_year)
            .join(
                Attend,
                (Attend.class_id == SchoolClass.id)
                & (Attend.church_id == SchoolClass.church_id),
            )
            .filter(
                SchoolClass.church_id == church_id,
                SchoolClass.academic_year.isnot(None),
            )
            .order_by(Attend.created_at.desc(), Attend.id.desc())
            .first()
        )
        if latest and (latest[0] or "").strip():
            return latest[0].strip()
        ordered = sorted(class_years, reverse=True)
        return ordered[0] if ordered else None

    def past_years(self) -> list[dict]:
        """Every earlier service year that still holds boy records."""
        church_id = self._church_id()
        self._ensure_writer(church_id)
        current_name = self._effective_current_year_name(church_id)
        years = (
            self.db.query(ServiceYear)
            .filter(ServiceYear.church_id == church_id)
            .order_by(ServiceYear.starts_on.desc(), ServiceYear.id.desc())
            .all()
        )
        out: list[dict] = []
        for year in years:
            if current_name and (year.name or "").strip() == current_name:
                continue
            count = (
                self.db.query(func.count(UserAssignment.id))
                .join(Role, UserAssignment.role_id == Role.id)
                .filter(
                    UserAssignment.church_id == church_id,
                    UserAssignment.service_year_id == year.id,
                    Role.name == "BOY",
                )
                .scalar()
                or 0
            )
            if not count:
                continue
            out.append(
                {
                    "id": year.id,
                    "name": year.name,
                    "starts_on": year.starts_on,
                    "ends_on": year.ends_on,
                    "boys_count": int(count),
                }
            )
        return out

    def past_year_detail(self, year_id: int) -> dict:
        """One past year: attendance, liturgy, follow-ups, notes and tokens per boy."""
        church_id = self._church_id()
        self._ensure_writer(church_id)
        year = self.db.get(ServiceYear, int(year_id))
        if year is None or year.church_id != church_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="السنة الخدمية مش موجودة في الكنيسة دي.",
            )
        scope = self._scope_class_ids(church_id)
        start, end = year.starts_on, year.ends_on
        query = (
            self.db.query(UserAssignment)
            .options(
                joinedload(UserAssignment.person),
                joinedload(UserAssignment.class_),
            )
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(
                UserAssignment.church_id == church_id,
                UserAssignment.service_year_id == year.id,
                Role.name == "BOY",
            )
        )
        if scope is not None:
            query = query.filter(UserAssignment.class_id.in_(scope or [-1]))
        assignments = sorted(
            query.all(),
            key=lambda row: (
                row.person.full_name if row.person is not None else "",
                row.id,
            ),
        )
        rows: list[dict] = []
        for assignment in assignments:
            total_sessions = (
                self.db.query(func.count(func.distinct(Attend.date)))
                .filter(
                    Attend.church_id == church_id,
                    Attend.class_id == assignment.class_id,
                    Attend.date >= start,
                    Attend.date <= end,
                )
                .scalar()
                or 0
            )
            present = (
                self.db.query(func.count(Attend.id))
                .filter(
                    Attend.user_assignment_id == assignment.id,
                    Attend.present.is_(True),
                    Attend.date >= start,
                    Attend.date <= end,
                )
                .scalar()
                or 0
            )
            liturgy = (
                self.db.query(func.count(Attend.id))
                .filter(
                    Attend.user_assignment_id == assignment.id,
                    Attend.liturgy.is_(True),
                    Attend.date >= start,
                    Attend.date <= end,
                )
                .scalar()
                or 0
            )
            total_sessions, present, liturgy = int(total_sessions), int(present), int(liturgy)
            follow_ups = (
                self.db.query(FollowUp)
                .filter(FollowUp.boy_assignment_id == assignment.id)
                .order_by(FollowUp.action_date.asc(), FollowUp.id.asc())
                .all()
            )
            notes = [
                {
                    "date": row.action_date.isoformat() if row.action_date else None,
                    "note": (row.note or "").strip(),
                    "status": (
                        row.status.value if hasattr(row.status, "value") else str(row.status)
                    ),
                }
                for row in follow_ups
                if (row.note or "").strip()
            ]
            tokens_received = (
                self.db.query(func.coalesce(func.sum(WalletTransaction.amount), 0))
                .filter(
                    WalletTransaction.church_id == church_id,
                    WalletTransaction.person_id == assignment.person_id,
                    WalletTransaction.service_year_id == year.id,
                    WalletTransaction.amount > 0,
                )
                .scalar()
                or 0
            )
            rows.append(
                {
                    "assignment_id": assignment.id,
                    "person_id": assignment.person_id,
                    "full_name": (
                        assignment.person.full_name
                        if assignment.person is not None
                        else ""
                    ),
                    "class_id": assignment.class_id,
                    "class_name": (
                        assignment.class_.name
                        if assignment.class_ is not None
                        else None
                    ),
                    "is_active": bool(assignment.is_active),
                    "sessions": total_sessions,
                    "present": present,
                    "liturgy": liturgy,
                    "attendance_percent": (
                        round(present * 100 / total_sessions) if total_sessions else 0
                    ),
                    "liturgy_percent": (
                        round(liturgy * 100 / total_sessions) if total_sessions else 0
                    ),
                    "follow_ups_count": len(follow_ups),
                    "notes": notes,
                    "tokens_received": int(tokens_received),
                }
            )
        return {
            "id": year.id,
            "name": year.name,
            "starts_on": year.starts_on,
            "ends_on": year.ends_on,
            "rows": rows,
        }
