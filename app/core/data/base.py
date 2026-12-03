"""Base service classes shared across feature services."""

from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy.orm import Query, Session

from app.core.data.common import (
    apply_update,
    commit,
    ensure_manager,
    ensure_my_class,
    get_or_404,
    scope_classes,
    target_church_id,
)
from app.features.user.models.user import User


class BaseService:
    """The DB session and the login this request acts as."""

    def __init__(self, db: Session, current_user: User):
        self.db = db
        self.user = current_user
        self.user_id = current_user.id

    def classes_query(self, model) -> Query:
        return scope_classes(self.db, self.db.query(model), model, self.user)

    def church_for(
        self,
        requested_church_id: int | None = None,
        *,
        class_id: int | None = None,
        person=None,
    ) -> int:
        return target_church_id(
            self.db,
            self.user,
            requested_church_id,
            class_id=class_id,
            person=person,
        )

    def ensure_class(self, class_id: int | None) -> None:
        ensure_my_class(self.db, self.user, class_id)

    def ensure_manager(self) -> None:
        ensure_manager(self.user)


class WeeklySheetService(BaseService):
    """CRUD shared by the two Friday sheets: attendance and teacher checks.

    Both are keyed by ``(assignment_id, date)`` and stamp ``class_id`` as a
    historical snapshot taken on ``date``.
    """

    model = None
    person = None
    person_fk: str = ""
    person_attr: str = ""
    label: str = "Record"
    person_label: str = "User assignment"

    IDENTITY = ("date",)

    def query(self) -> Query:
        return self.classes_query(self.model)

    def can_read(self, assignment) -> None:
        raise NotImplementedError

    def can_write(self, assignment) -> None:
        raise NotImplementedError

    def get(self, record_id: int):
        record = self.query().filter(self.model.id == record_id).first()
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"{self.label} {record_id} not found.",
            )
        return record

    def list(
        self, class_id: int | None = None, action_date: date | None = None
    ) -> list:
        query = self.query()
        if class_id is not None:
            self.ensure_class(class_id)
            query = query.filter(self.model.class_id == class_id)
        if action_date is not None:
            query = query.filter(self.model.date == action_date)
        return query.order_by(self.model.date.desc(), self.model.id.desc()).all()

    def create(self, data):
        assignment = self._person(getattr(data, self.person_fk))
        record = self._save(assignment, data, data.date or date.today())
        commit(self.db, f"{self.label} save assignment={assignment.id}")
        return record

    def create_bulk(self, data) -> list:
        action_date = data.date or date.today()
        records = [
            self._save(self._person(getattr(item, self.person_fk)), item, action_date)
            for item in data.items
        ]
        commit(self.db, f"{self.label} bulk {action_date}")
        return records

    def update(self, record_id: int, data):
        record = self.get(record_id)
        self.can_write(getattr(record, self.person_attr))
        apply_update(record, data, skip=self.IDENTITY)
        record.recorded_by = self.user_id
        commit(self.db, f"{self.label} update id={record_id}")
        return record

    def delete(self, record_id: int) -> None:
        record = self.get(record_id)
        self.ensure_manager()
        self.db.delete(record)
        commit(self.db, f"{self.label} delete id={record_id}")

    def _person(self, assignment_id: int):
        assignment = get_or_404(self.db, self.person, assignment_id, self.person_label)
        self.can_read(assignment)
        self.can_write(assignment)
        return assignment

    def _save(self, assignment, data, action_date: date):
        record = (
            self.db.query(self.model)
            .filter(
                getattr(self.model, self.person_fk) == assignment.id,
                self.model.date == action_date,
            )
            .first()
        )
        if record is None:
            record = self.model(
                **{
                    self.person_fk: assignment.id,
                    "date": action_date,
                    "class_id": assignment.class_id,
                    "church_id": assignment.church_id,
                    "recorded_by": self.user_id,
                }
            )
            self.db.add(record)
        else:
            record.recorded_by = self.user_id
        apply_update(record, data, skip=self.IDENTITY)
        return record
