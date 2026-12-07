"""Follow-up groups: which boys each servant is responsible for.

``groups`` is the only servant <-> boy link in the schema, and it holds no
``class_id`` - the class is reachable through either side.

Both ends of a group row are ``user_assigns`` rows: a BOY assignment and a
TEACHER/ADMIN assignment. Every ``teacher_id`` / ``boy_id`` in this feature's
requests and responses is therefore an assignment id (the field names are
unchanged so the frontend keeps working).
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import case, func, or_

from app.core.data.base import BaseService
from app.core.data.common import (
    SERVANT_ASSIGNMENT_ROLES,
    assignment_ids_for_person,
    commit,
    ensure_boy_access,
    ensure_manager,
    group_boy_ids_for_teacher,
    has_role,
    is_manager,
    normalise_name,
    resolve_assignment,
    scope_boys,
    scope_church,
    scope_teachers,
    scoped_team,
)
from app.features.attendance.models.attend import Attend
from app.features.follow_up.models.follow_up import FollowUp
from app.features.group.models.group import Group
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum


class GroupsService(BaseService):
    """read : super_admin all | any amin his classes | teacher his own group
    write: super_admin all | any amin his classes
    """

    # --------------------------------------------------------------- queries
    def _is_plain_servant(self) -> bool:
        return has_role(self.user, RoleEnum.TEACHER) and not is_manager(self.user)

    def _my_teacher_assignment_ids(self) -> list[int]:
        """The caller's own active servant assignments."""
        return assignment_ids_for_person(
            self.db,
            self.user.person_id,
            church_id=self.user.church_id,
            role_names=SERVANT_ASSIGNMENT_ROLES,
            active_only=True,
        )

    def visible_servants(self):
        """Servant assignments whose roster this login may see."""
        return scope_teachers(self.db, self.db.query(UserAssignment), self.user)

    def visible_boys(self):
        """BOY assignments this login may file under a servant."""
        query = scope_boys(self.db, self.db.query(UserAssignment), self.user)
        if self._is_plain_servant():
            query = query.filter(
                UserAssignment.id.in_(self._group_boy_ids() or [-1])
            )
        return query

    def visible_rows(self):
        """Group rows this login may see (class scope is applied per query)."""
        return scope_church(self.db.query(Group), Group, self.user)

    def _rows(
        self,
        *,
        class_id: int | None = None,
        teacher_id: int | None = None,
        team=None,
    ):
        """Group rows filtered by assignment ids.

        ``teacher_id`` is a servant assignment id.
        """
        query = self.visible_rows().join(
            UserAssignment, Group.teacher_assignment_id == UserAssignment.id
        )
        if self._is_plain_servant():
            ids = self._my_teacher_assignment_ids()
            query = query.filter(Group.teacher_assignment_id.in_(ids or [-1]))
        if class_id is not None:
            query = query.filter(UserAssignment.class_id == class_id)
        if teacher_id is not None:
            query = query.filter(Group.teacher_assignment_id == teacher_id)
        if team is not None:
            query = query.filter(
                or_(
                    Group.boy_assignment_id.in_(team.boy_assignment_ids or [-1]),
                    Group.teacher_assignment_id.in_(
                        team.teacher_assignment_ids or [-1]
                    ),
                )
            )
        return query

    # ------------------------------------------------------------------ read
    def list(
        self,
        class_id: int | None = None,
        teacher_id: int | None = None,
        team_id: int | None = None,
    ) -> dict:
        """Servants with their boy rosters, plus the boys nobody has yet."""
        team = scoped_team(self.db, self.user, team_id)

        servants_query = self.visible_servants()
        if class_id is not None:
            self.ensure_class(class_id)
            servants_query = servants_query.filter(UserAssignment.class_id == class_id)
        if teacher_id is not None:
            servants_query = servants_query.filter(UserAssignment.id == teacher_id)

        boys_query = self.visible_boys()
        if class_id is not None:
            boys_query = boys_query.filter(UserAssignment.class_id == class_id)
        if team is not None:
            boys_query = boys_query.filter(
                UserAssignment.id.in_(team.boy_assignment_ids or [-1])
            )
        boys_by_id = {boy.id: boy for boy in boys_query.all()}

        rows = self._rows(class_id=class_id, teacher_id=teacher_id, team=team).all()

        members: dict[int, list[dict]] = {}
        for row in rows:
            boy = boys_by_id.get(row.boy_assignment_id)  # a servant's own roster
            if boy is not None:
                members.setdefault(row.teacher_assignment_id, []).append(_boy_row(boy))

        if team is not None:
            # Keep the boys' current servants even when they are not in the
            # team, plus any servant explicitly assigned to it.
            relevant_ids = set(members) | set(team.teacher_assignment_ids)
            servants_query = servants_query.filter(
                UserAssignment.id.in_(relevant_ids or [-1])
            )
        servants = sorted(
            servants_query.all(), key=lambda a: a.person.full_name or ""
        )

        groups = [
            {
                "teacher_id": servant.id,
                "teacher_name": servant.person.full_name,
                "phone": servant.person.phone,
                "class_id": servant.class_id,
                "note": servant.person.note,
                "boys_count": len(members.get(servant.id, [])),
                "boys": members.get(servant.id, []),
            }
            for servant in servants
        ]
        grouped = {row["boy_id"] for rows_ in members.values() for row in rows_}
        unassigned = [
            _boy_row(boy) for boy in boys_by_id.values() if boy.id not in grouped
        ]
        return {
            "groups": groups,
            "unassigned": unassigned,
            "unassigned_count": len(unassigned),
        }

    def list_with_stats(
        self,
        class_id: int | None = None,
        teacher_id: int | None = None,
        team_id: int | None = None,
    ) -> dict:
        """:meth:`list` plus the two columns the roster sheet prints - each
        boy's attendance % and his last follow-up. Computed for the whole sheet
        in two bulk queries, never row by row."""
        payload = self.list(
            class_id=class_id, teacher_id=teacher_id, team_id=team_id
        )
        boy_ids = [row["boy_id"] for g in payload["groups"] for row in g["boys"]]
        stats = _attendance_stats(self.db, boy_ids)
        lasts = _last_followups(self.db, boy_ids)
        for group in payload["groups"]:
            for row in group["boys"]:
                row.update(
                    stats.get(
                        row["boy_id"], {"present": 0, "absent": 0, "percent": None}
                    )
                )
                row["last_followup"] = lasts.get(row["boy_id"])
        return payload

    # ----------------------------------------------------------------- write
    def assign(self, teacher_id: int, boy_ids: list[int]) -> dict:
        """Put boys under a servant - a boy may be in several groups at once,
        so his other servants keep him.

        ``teacher_id`` is the servant's assignment id and ``boy_ids`` are BOY
        assignment ids; both must be active in the same church and class.
        """
        ensure_manager(self.user)
        servant = resolve_assignment(
            self.db,
            teacher_id,
            allowed_roles=SERVANT_ASSIGNMENT_ROLES,
            require_class=True,
            label="Servant",
        )
        self.ensure_class(servant.class_id)

        assigned = 0
        for boy_id in dict.fromkeys(boy_ids):  # de-dupe, keep order
            boy = resolve_assignment(
                self.db,
                boy_id,
                church_id=servant.church_id,
                allowed_roles=("BOY",),
                label="Boy",
            )
            ensure_boy_access(self.db, self.user, boy)
            if boy.class_id != servant.class_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Boy '{boy.person.full_name}' and servant "
                        f"'{servant.person.full_name}' are not in the same class."
                    ),
                )
            if self._pair_exists(servant.id, boy.id):
                continue
            self.db.add(
                Group(
                    teacher_assignment_id=servant.id,
                    boy_assignment_id=boy.id,
                    church_id=boy.church_id,
                )
            )
            assigned += 1

        commit(self.db, f"Group assign servant={servant.id} boys={assigned}")
        return {
            "teacher_id": servant.id,
            "teacher_name": servant.person.full_name,
            "assigned": assigned,
        }

    def unassign(self, boy_ids: list[int], teacher_id: int | None = None) -> dict:
        """Take boys (BOY assignment ids) out of one servant's group, or out of
        every group when no ``teacher_id`` is given."""
        ensure_manager(self.user)
        removed = 0
        for boy_id in dict.fromkeys(boy_ids):
            boy = resolve_assignment(
                self.db,
                boy_id,
                allowed_roles=("BOY",),
                require_active=False,
                label="Boy",
            )
            ensure_boy_access(self.db, self.user, boy)
            removed += self._unfile(boy.id, teacher_id)
        commit(self.db, f"Group unassign boys={removed} teacher={teacher_id}")
        return {"removed": removed}

    def import_rows(self, rows: list[dict]) -> dict:
        """Apply a parsed assignment sheet (``teacher_name|boy_name|class_id``).

        Rows are bucketed per servant first so each servant gets one
        ``assign`` call; a row that cannot be resolved is reported, not fatal.
        """
        ensure_manager(self.user)
        buckets: dict[int, list[int]] = {}
        names: dict[int, str] = {}
        failed: list[dict] = []

        for row in rows:
            try:
                servant = self._find_servant(row["teacher_name"], row["class_id"])
                boy = self._find_boy(row["boy_name"], row["class_id"])
                bucket = buckets.setdefault(servant.id, [])
                if boy.id not in bucket:
                    bucket.append(boy.id)
                    names[servant.id] = servant.person.full_name
            except HTTPException as exc:
                failed.append({**row, "error": exc.detail})

        created = []
        for servant_id, boy_ids in buckets.items():
            try:
                created.append(self.assign(servant_id, boy_ids))
            except HTTPException as exc:
                failed.append(
                    {
                        "teacher_name": names.get(servant_id),
                        "boy_name": None,
                        "error": exc.detail,
                    }
                )
        return {"created": created, "failed": failed}

    # -------------------------------------------------------------- internals
    def _group_boy_ids(self) -> list[int]:
        """BOY assignment ids in the caller's own groups."""
        ids = self._my_teacher_assignment_ids()
        if not ids:
            return []
        return list(group_boy_ids_for_teacher(self.db, ids))

    def _pair_exists(self, teacher_assignment_id: int, boy_assignment_id: int) -> bool:
        return (
            self.db.query(Group.id)
            .filter(
                Group.teacher_assignment_id == teacher_assignment_id,
                Group.boy_assignment_id == boy_assignment_id,
            )
            .first()
            is not None
        )

    def _unfile(
        self, boy_assignment_id: int, teacher_assignment_id: int | None = None
    ) -> int:
        query = self.db.query(Group).filter(
            Group.boy_assignment_id == boy_assignment_id
        )
        if teacher_assignment_id is not None:
            query = query.filter(Group.teacher_assignment_id == teacher_assignment_id)
        return query.delete(synchronize_session=False)

    def _find_servant(self, name: str, class_id: int) -> UserAssignment:
        wanted = normalise_name(name)
        for servant in (
            self.visible_servants().filter(UserAssignment.class_id == class_id).all()
        ):
            if normalise_name(servant.person.full_name) == wanted:
                return servant
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Servant '{name}' not found in that class.",
        )

    def _find_boy(self, name: str, class_id: int) -> UserAssignment:
        wanted = normalise_name(name)
        for boy in (
            self.visible_boys().filter(UserAssignment.class_id == class_id).all()
        ):
            if normalise_name(boy.person.full_name) == wanted:
                return boy
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Boy '{name}' not found in that class.",
        )


def _boy_row(boy: UserAssignment) -> dict:
    """The boy fields the group screen shows (``boy_id`` = BOY assignment id)."""
    person = boy.person
    return {
        "boy_id": boy.id,
        "boy_name": person.full_name,
        "phone": person.phone,
        "phone_2": person.phone_2,
        "address": person.address,
        "issue_flag": person.issue_flag,
        "note": person.note,
    }


def _attendance_stats(db, boy_ids: list[int]) -> dict[int, dict]:
    """present / absent / percent per boy, straight from his BOY assignment."""
    if not boy_ids:
        return {}
    rows = (
        db.query(
            Attend.user_assignment_id.label("boy_id"),
            func.sum(case((Attend.present, 1), else_=0)).label("present"),
            func.count(Attend.id).label("total"),
        )
        .filter(Attend.user_assignment_id.in_(boy_ids))
        .group_by(Attend.user_assignment_id)
        .all()
    )
    stats: dict[int, dict] = {}
    for row in rows:
        present, total = int(row.present or 0), int(row.total)
        stats[row.boy_id] = {
            "present": present,
            "absent": total - present,
            "percent": round(100 * present / total) if total else None,
        }
    return stats


def _last_followups(db, boy_ids: list[int]) -> dict[int, dict]:
    """The most recent follow-up per boy, newest row first."""
    if not boy_ids:
        return {}
    rows = (
        db.query(FollowUp)
        .filter(FollowUp.boy_assignment_id.in_(boy_ids))
        .order_by(FollowUp.action_date.desc(), FollowUp.id.desc())
        .all()
    )
    lasts: dict[int, dict] = {}
    for row in rows:
        lasts.setdefault(
            row.boy_assignment_id,
            {"action_date": row.action_date, "status": row.status.value},
        )
    return lasts