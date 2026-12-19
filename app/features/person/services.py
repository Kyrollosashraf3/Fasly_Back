"""Shared person directory - one table for boys and servants.

The table lives next to ``boys`` and ``teachers`` and is not linked to either
of them. A login may point at one row through ``users.person_id``, which gives
that boy read access to his row and lets him edit it. Every permission question
is answered in ``app.core.data.common``.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Query, selectinload

from app.core.data.base import BaseService
from app.core.data.common import (
    apply_update,
    commit,
    ensure_person_editor,
    ensure_person_access,
    ensure_person_writer,
    ensure_unique,
    scope_persons,
)
from app.features.image.services import latest_person_images
from app.features.person.models.person import Person
from app.features.person.schemas.person import PersonCreate, PersonUpdate
from app.features.user_assignment.models.user_assignment import UserAssignment


class PersonService(BaseService):
    """Staff see their church; a linked boy sees himself.

    Servant / class amin and above may add and delete. They may edit anyone in
    scope; a boy may edit only the person linked to his login.
    """

    def query(self) -> Query:
        return scope_persons(self.db, self.db.query(Person), self.user)

    def get_all(self) -> list[Person]:
        people = self.query().order_by(Person.full_name).all()
        self._attach_latest_images(people)
        return people

    def _attach_latest_images(self, people: list[Person]) -> None:
        """Expose each person's newest photo so lists can show it by the name."""
        latest = latest_person_images(self.db, [person.id for person in people])
        for person in people:
            image = latest.get(person.id)
            person.latest_image_id = image.id if image else None
            person.latest_image_url = image.image_url if image else None
            person.latest_image_note = image.note if image else None

    def directory(self) -> list[dict]:
        """Every person in scope with the active roles/classes they hold.

        This is the compact shape a picker needs; the full row stays on
        ``GET /persons``. Assignments are loaded in one query, not per row.
        """
        people = (
            self.query()
            .options(
                selectinload(Person.assignments).joinedload(UserAssignment.role)
            )
            .order_by(Person.full_name)
            .all()
        )
        latest = latest_person_images(self.db, [person.id for person in people])
        rows: list[dict] = []
        for person in people:
            active = [a for a in person.assignments if a.is_active]
            image = latest.get(person.id)
            rows.append(
                {
                    "id": person.id,
                    "church_id": person.church_id,
                    "full_name": person.full_name,
                    "phone": person.phone,
                    "gender": person.gender,
                    "roles": sorted(
                        {
                            a.role.name
                            for a in active
                            if a.role is not None
                        }
                    ),
                    "class_ids": sorted(
                        {a.class_id for a in active if a.class_id is not None}
                    ),
                    "latest_image_id": image.id if image else None,
                    "latest_image_url": image.image_url if image else None,
                    "latest_image_note": image.note if image else None,
                }
            )
        return rows

    def get_by_id(self, person_id: int) -> Person:
        # Self-read always wins over the active church/class filter: a login
        # must be able to open its own record from the profile screen.
        if person_id == self.user.person_id:
            person = self.db.get(Person, person_id)
            if person is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Person {person_id} not found.",
                )
            self._attach_latest_images([person])
            return person
        person = self.query().filter(Person.id == person_id).first()
        if person is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Person {person_id} not found.",
            )
        self._attach_latest_images([person])
        return person

    def create(self, data: PersonCreate) -> Person:
        ensure_person_writer(self.user)
        ensure_unique(self.db, Person, "phone", data.phone, label="Person")
        ensure_unique(self.db, Person, "national_id", data.national_id, label="Person")
        person = Person(
            church_id=self.church_for(data.church_id),
            full_name=data.full_name,
            gender=data.gender,
            birth_date=data.birth_date,
            phone=data.phone,
            phone_2=data.phone_2,
            zone=data.zone,
            address=data.address,
            latitude=data.latitude,
            longitude=data.longitude,
            father_name=data.father_name,
            national_id=data.national_id,
            skills=data.skills,
            note=data.note,
            issue_flag=False if data.issue_flag is None else data.issue_flag,
        )
        self.db.add(person)
        commit(self.db, f"Person create name={data.full_name}")
        return person

    def update(self, person_id: int, data: PersonUpdate) -> Person:
        person = self.get_by_id(person_id)
        ensure_person_editor(self.user, person)
        ensure_person_access(self.db, self.user, person)
        fields = data.model_dump(exclude_unset=True)
        if "phone" in fields and fields["phone"] != person.phone:
            ensure_unique(
                self.db, Person, "phone", fields["phone"],
                exclude_id=person_id, label="Person",
            )
        if "national_id" in fields and fields["national_id"] != person.national_id:
            ensure_unique(
                self.db, Person, "national_id", fields["national_id"],
                exclude_id=person_id, label="Person",
            )
        apply_update(person, data, skip=("church_id",))
        commit(self.db, f"Person update id={person_id}")
        return person

    def delete(self, person_id: int) -> None:
        person = self.get_by_id(person_id)
        ensure_person_writer(self.user)
        ensure_person_access(self.db, self.user, person)
        self.db.delete(person)
        commit(self.db, f"Person delete id={person_id}")
