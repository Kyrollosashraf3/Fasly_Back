"""follow_up_performance.py - Aggregated analytics for the "أداء الافتقاد"
(Follow-up Performance) module.

Follow-up is the servant's weekly contact with the boys of his group. This
module answers four questions for a chosen period (last week / last month /
the church service year):

    * what share of the boys were reached at all (نسبة الافتقاد)?
    * which boys were followed and which are still pending?
    * how is each servant doing - did he log his group's follow-ups?
    * a ranked list of boys, each with a glimpse of his follow-up history.

Everything is keyed by the ``user_assigns`` row: a "boy" is a BOY assignment
and a "servant" a TEACHER/ADMIN one, exactly as the rest of the app names them.
``follow_ups.class_id`` is a *historical snapshot*, so a boy counts for the
class he was recorded in even after a promotion. ``groups`` is the only
servant <-> boy link, and it gives every boy his responsible servant.

Each source table is read once, scoped to what the login may see, and the
aggregation is pure arithmetic over the loaded rows (hundreds of boys).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import joinedload

from app.features.dashboard.services import _season_start, current_year_class_ids
from app.core.data.base import BaseService
from app.core.data.common import (
    SERVANT_ASSIGNMENT_ROLES,
    annotate_follow_ups,
    group_boy_ids_for_teacher,
    group_owner_map,
    my_class_ids,
    scope_boys,
    scope_checks,
    scope_church,
    scope_follow_ups,
    scope_teachers,
)

from app.models.enums import RoleEnum
from app.features.follow_up.models.follow_up import FollowUp
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.teacher_check.models.teacher_check import TeacherCheck
from app.features.user_assignment.models.user_assignment import UserAssignment

#: The period windows the module offers (mirrors the query pattern).
PERIODS = ("week", "month", "season", "all")

#: The five ticks the amin records per servant each Friday (max score 5).
SERVANT_FLAGS = ("attend", "prepare", "liturgy", "follow", "teachers_meeting")

#: Below this average score (out of 5) a servant is flagged for follow-up.
WEAK_SCORE = 3.0


def _pct(part: int, total: int) -> float:
    return round(part * 100 / total, 1) if total else 0.0


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _unique_follow_ups(rows: list[FollowUp]) -> list[FollowUp]:
    """Drop duplicate ORM rows (same ``id``) before aggregating."""
    seen: set[int] = set()
    out: list[FollowUp] = []
    for row in rows:
        if row.id in seen:
            continue
        seen.add(row.id)
        out.append(row)
    return out


@dataclass(frozen=True)
class _Member:
    """A boy or a servant as the arithmetic below sees him.

    ``id`` is the assignment id; the personal columns come from ``persons``.
    """

    id: int
    person_id: int
    class_id: int | None
    name: str
    phone: str | None
    phone_2: str | None

    @classmethod
    def of(cls, assignment: UserAssignment) -> "_Member":
        person: Person | None = assignment.person
        return cls(
            id=assignment.id,
            person_id=assignment.person_id,
            class_id=assignment.class_id,
            name=(person.full_name if person is not None else "") or "",
            phone=person.phone if person is not None else None,
            phone_2=person.phone_2 if person is not None else None,
        )


class FollowUpPerformanceService(BaseService):
    """Follow-up analytics. Read-only: the same scope the CRUD routes use.

    A class amin reads his own class, a super admin every class, and a servant
    only his own group and the follow-ups he logged himself.
    """

    # ----------------------------------------------------------------- scope
    def _classes(self):
        """The class catalogue this login may see (an amin: his own classes)."""
        query = scope_church(self.db.query(SchoolClass), SchoolClass, self.user)
        class_ids = my_class_ids(self.db, self.user)
        return query if class_ids is None else query.filter(SchoolClass.id.in_(class_ids))

    def _scope_classes(
        self, class_id: int | None = None, class_ids: list[int] | None = None
    ) -> list[int]:
        if class_ids:
            for cid in class_ids:
                self.ensure_class(cid)
            return list(dict.fromkeys(class_ids))
        if class_id is not None:
            self.ensure_class(class_id)
            return [class_id]
        return current_year_class_ids(self.db, self.user, self._classes())

    def _class_labels(self) -> dict[int, str]:
        return {row.id: row.name for row in self._classes()}

    @staticmethod
    def _period_range(period: str) -> tuple[date | None, date | None]:
        """Turn the period selection into a ``(from, to)`` window.

        * ``week``   -> the last 7 days
        * ``month``  -> the last 30 days
        * ``season`` -> the church service year start until today
        * ``all``    -> no bounds (every recorded day)
        """
        today = date.today()
        if period == "week":
            return today - timedelta(days=7), today
        if period == "month":
            return today - timedelta(days=30), today
        if period == "season":
            return _season_start(), today
        return None, None

    def _is_boy(self) -> bool:
        return self.user.role == RoleEnum.USER

    def _my_teacher_assignment_ids(self) -> set[int]:
        """The servant assignments this login holds (empty for a boy)."""
        if self.user.person_id is None or self._is_boy():
            return set()
        return {
            row.id
            for row in self.db.query(UserAssignment)
            .join(Role, Role.id == UserAssignment.role_id)
            .filter(
                UserAssignment.person_id == self.user.person_id,
                UserAssignment.is_active.is_(True),
                Role.name.in_(SERVANT_ASSIGNMENT_ROLES),
            )
            .all()
        }

    def _servants(
        self, class_set: set[int], teacher_id: int | None
    ) -> list[_Member]:
        """Servants in scope (a servant login: only himself)."""
        if self._is_boy():
            return []
        try:
            query = scope_teachers(
                self.db,
                self.db.query(UserAssignment).options(
                    joinedload(UserAssignment.person)
                ),
                self.user,
            )
        except HTTPException:
            return []
        servants = [
            _Member.of(a)
            for a in query.all()
            if a.class_id in class_set and a.person is not None
        ]
        if teacher_id is not None:
            servants = [s for s in servants if s.id == teacher_id]
        return servants

    def _boys(
        self, class_set: set[int], teacher_id: int | None, boy_id: int | None
    ) -> list[_Member]:
        """Boys in scope - narrowed to one servant's group / one boy."""
        query = scope_boys(
            self.db,
            self.db.query(UserAssignment).options(
                joinedload(UserAssignment.person)
            ),
            self.user,
        )
        boys = [
            _Member.of(a)
            for a in query.all()
            if a.class_id in class_set and a.person is not None
        ]
        if teacher_id is not None:
            group_boy_ids = self._group_boy_ids(teacher_id)
            boys = [b for b in boys if b.id in group_boy_ids]
        if boy_id is not None:
            boys = [b for b in boys if b.id == boy_id]
        return boys

    def _group_map(self, class_set: set[int]) -> dict[int, int]:
        """``boy assignment id -> responsible servant assignment id``.

        The map is read whole (one small query); ``class_set`` only decides
        which boys are looked up in it.
        """
        return group_owner_map(self.db)

    def _group_servant_names(self, class_set: set[int]) -> dict[int, str]:
        """``servant assignment id -> name`` for every servant in the classes.

        The outside-group card names the boy's *responsible* servant, who may
        be another servant than the one whose card is open, so the names are
        read for the whole class rather than only the current servant.
        """
        rows = (
            self.db.query(UserAssignment)
            .join(Role, Role.id == UserAssignment.role_id)
            .options(joinedload(UserAssignment.person))
            .filter(
                UserAssignment.class_id.in_(class_set),
                Role.name.in_(SERVANT_ASSIGNMENT_ROLES),
            )
            .all()
        )
        return {
            row.id: row.person.full_name
            for row in rows
            if row.person is not None
        }

    def _group_boy_ids(self, teacher_id: int) -> set[int]:
        return group_boy_ids_for_teacher(self.db, teacher_id)

    def _follow_ups(
        self,
        class_set: set[int],
        period_from: date | None,
        period_to: date | None,
        teacher_id: int | None,
    ) -> list[FollowUp]:
        """Follow-up rows in scope, inside the period (a boy never gets here)."""
        if self._is_boy():
            return []
        try:
            query = scope_follow_ups(self.db, self.db.query(FollowUp), self.user)
        except HTTPException:
            return []
        rows = []
        for f in annotate_follow_ups(self.db, query.all()):
            if f.class_id not in class_set or f.action_date is None:
                continue
            if period_from is not None and f.action_date < period_from:
                continue
            if period_to is not None and f.action_date > period_to:
                continue
            if teacher_id is not None and f.teacher_assignment_id != teacher_id:
                continue
            rows.append(f)
        return rows

    def _checks(
        self,
        class_set: set[int],
        period_from: date | None,
        period_to: date | None,
        teacher_id: int | None,
    ) -> list[TeacherCheck]:
        """Servant review rows in scope, inside the period (a boy never gets here)."""
        if self._is_boy():
            return []
        try:
            query = scope_checks(self.db, self.db.query(TeacherCheck), self.user)
        except HTTPException:
            return []
        rows = []
        for r in query.all():
            if r.class_id not in class_set or r.date is None:
                continue
            if period_from is not None and r.date < period_from:
                continue
            if period_to is not None and r.date > period_to:
                continue
            if teacher_id is not None and r.teacher_assignment_id != teacher_id:
                continue
            rows.append(r)
        return rows

    def performance(
        self,
        class_id: int | None = None,
        class_ids: list[int] | None = None,
        period: str = "month",
        teacher_id: int | None = None,
        boy_id: int | None = None,
    ) -> dict:
        if period not in PERIODS:
            period = "month"

        classes = self._scope_classes(class_id, class_ids)
        class_set = set(classes)
        labels = self._class_labels()
        period_from, period_to = self._period_range(period)

        # A servant only ever sees his own group and the follow-ups he logged.
        if self.user.role == RoleEnum.TEACHER:
            mine = self._my_teacher_assignment_ids()
            teacher_id = teacher_id if teacher_id in mine else next(iter(mine), -1)

        boys = self._boys(class_set, teacher_id, boy_id)
        boys_by_id = {b.id: b for b in boys}
        servants = self._servants(class_set, teacher_id)
        servant_names = {s.id: s.name for s in servants}
        group_map = self._group_map(class_set)
        group_servant_names = self._group_servant_names(class_set)
        follow_ups = _unique_follow_ups(
            self._follow_ups(class_set, period_from, period_to, teacher_id)
        )
        checks = self._checks(class_set, period_from, period_to, teacher_id)

        by_boy: dict[int, list[FollowUp]] = {}
        for f in follow_ups:
            by_boy.setdefault(f.boy_assignment_id, []).append(f)

        ranking = self._ranking(boys, by_boy, group_map, servant_names, labels)
        followed = sum(1 for row in ranking if row["followed"])
        totals = {
            "boys": len(boys),
            "followed": followed,
            "not_followed": len(boys) - followed,
            "followups": len(follow_ups),
            "percent": _pct(followed, len(boys)),
            "avg": round(len(follow_ups) / len(boys), 1) if boys else 0.0,
        }

        servant_rows = self._servants_report(
            servants,
            boys_by_id,
            group_map,
            follow_ups,
            labels,
            servant_names,
            group_servant_names,
        )
        needs_attention = self._needs_attention(servants, checks, labels)
        totals["servants"] = len(servant_rows)
        totals["servants_active"] = sum(1 for s in servant_rows if s["active"])
        totals["servants_inactive"] = totals["servants"] - totals["servants_active"]
        totals["needs_attention"] = len(needs_attention)

        return {
            "scope": {
                "classes": classes,
                "class_labels": labels,
                "single_class": len(classes) == 1,
                "period": period,
                "period_from": _iso(period_from),
                "period_to": _iso(period_to),
                "teacher_id": teacher_id,
                "teacher_name": servant_names.get(teacher_id) if teacher_id else None,
                "boy_id": boy_id,
                "boy_name": boys_by_id[boy_id].name if boy_id in boys_by_id else None,
            },
            "totals": totals,
            "by_class": self._by_class(classes, boys, by_boy, follow_ups, labels),
            "servants": servant_rows,
            "needs_attention": needs_attention,
            "ranking": ranking,
        }

    # ------------------------------------------------------- needs attention
    @staticmethod
    def _needs_attention(
        servants: list[_Member],
        checks: list[TeacherCheck],
        labels: dict[int, str],
    ) -> list[dict]:
        """Servants to follow up with: weak reviews - or no review - in the period.

        A servant's score is the sum of his five ticks per review (max 5). The
        rows carry the contacts, so an amin can call or message him right away.

        A check row exists only when something was ticked, so the denominator
        is the number of Fridays the class sheet was taken - not the servant's
        own rows (a servant who did nothing has none).
        """
        weeks_by_class: dict[int, set] = {}
        for r in checks:
            if r.date is not None:
                weeks_by_class.setdefault(r.class_id, set()).add(r.date)

        agg: dict[int, dict] = {}
        for r in checks:
            row = agg.setdefault(r.teacher_assignment_id, {"score": 0, "last": None})
            row["score"] += sum(1 for flag in SERVANT_FLAGS if getattr(r, flag))
            if row["last"] is None or r.date > row["last"]:
                row["last"] = r.date

        rows = []
        for t in servants:
            weeks = len(weeks_by_class.get(t.class_id, ()))
            row = agg.get(t.id)
            if row is None:
                rows.append(
                    {
                        "teacher_id": t.id,
                        "teacher_name": t.name,
                        "class_id": t.class_id,
                        "class_name": labels.get(t.class_id, ""),
                        "phone": t.phone,
                        "phone_2": t.phone_2,
                        "checks": weeks,
                        "score": 0,
                        "avg": 0.0,
                        "last": None,
                        "reason": "no_checks",
                    }
                )
                continue
            avg = round(row["score"] / weeks, 2) if weeks else 0.0
            if avg >= WEAK_SCORE:
                continue
            rows.append(
                {
                    "teacher_id": t.id,
                    "teacher_name": t.name,
                    "class_id": t.class_id,
                    "class_name": labels.get(t.class_id, ""),
                    "phone": t.phone,
                    "phone_2": t.phone_2,
                    "checks": weeks,
                    "score": row["score"],
                    "avg": avg,
                    "last": _iso(row["last"]),
                    "reason": "low_score",
                }
            )
        rows.sort(
            key=lambda x: (x["reason"] != "low_score", x["avg"], x["teacher_name"])
        )
        return rows[:10]

    # -------------------------------------------------------------- rollups
    @staticmethod
    def _ranking(
        boys: list[_Member],
        by_boy: dict[int, list[FollowUp]],
        group_map: dict[int, int],
        servant_names: dict[int, str],
        labels: dict[int, str],
    ) -> list[dict]:
        """One row per boy: his responsible servant, count and a short history."""
        rows = []
        for b in boys:
            follows = by_boy.get(b.id, [])
            ordered = sorted(follows, key=lambda r: (r.action_date, r.id), reverse=True)
            last = ordered[0] if ordered else None
            owner_id = group_map.get(b.id)
            rows.append(
                {
                    "boy_id": b.id,
                    "boy_name": b.name,
                    "class_id": b.class_id,
                    "class_name": labels.get(b.class_id, ""),
                    "servant_id": owner_id,
                    "servant_name": servant_names.get(owner_id) if owner_id else None,
                    "count": len(follows),
                    "followed": bool(follows),
                    "first_date": _iso(
                        min((r.action_date for r in follows), default=None)
                    ),
                    "last_date": _iso(last.action_date) if last else None,
                    "last_status": last.status.value if last and last.status else None,
                    "last_note": last.note if last else None,
                    "last_by_id": last.teacher_assignment_id if last else None,
                    "last_by_name": servant_names.get(
                        last.teacher_assignment_id, "—"
                    )
                    if last
                    else None,
                    "history": [
                        {
                            "id": r.id,
                            "date": _iso(r.action_date),
                            "status": r.status.value if r.status else None,
                            "teacher_id": r.teacher_assignment_id,
                            "teacher_name": servant_names.get(
                                r.teacher_assignment_id, "—"
                            ),
                            "note": r.note,
                        }
                        for r in ordered[:6]
                    ],
                }
            )
        rows.sort(key=lambda x: (-x["count"], x["boy_name"]))
        return rows

    @staticmethod
    def _servants_report(
        servants: list[_Member],
        boys_by_id: dict[int, _Member],
        group_map: dict[int, int],
        follow_ups: list[FollowUp],
        labels: dict[int, str],
        servant_names: dict[int, str],
        group_servant_names: dict[int, str],
    ) -> list[dict]:
        """Per-servant: his group coverage and how many follow-ups he logged.

        Coverage is only the boys of *his own* group that he himself followed
        divided by his group size - a follow-up someone else logged does not
        count for him. He may also contact boys outside the group; both counts
        are returned with the boys behind them, so the screen can open a
        history card for either number.
        """
        logged_by: dict[int, list[FollowUp]] = {}
        for f in follow_ups:
            logged_by.setdefault(f.teacher_assignment_id, []).append(f)

        rows = []
        for t in servants:
            group_ids = {
                boy_id
                for boy_id, teacher_id in group_map.items()
                if teacher_id == t.id and boy_id in boys_by_id
            }
            logged = logged_by.get(t.id, [])
            logged_ids = {
                f.boy_assignment_id
                for f in logged
                if f.boy_assignment_id in boys_by_id
            }
            inside_ids = logged_ids & group_ids
            outside_ids = logged_ids - group_ids
            covered = len(inside_ids)
            # The card behind a count is about *this* servant's contacts, so the
            # history is narrowed to the rows he logged himself.
            logged_by_boy: dict[int, list[FollowUp]] = {}
            for f in logged:
                logged_by_boy.setdefault(f.boy_assignment_id, []).append(f)
            last = max((f.action_date for f in logged), default=None)
            rows.append(
                {
                    "teacher_id": t.id,
                    "teacher_name": t.name,
                    "class_id": t.class_id,
                    "class_name": labels.get(t.class_id, ""),
                    "phone": t.phone,
                    "phone_2": t.phone_2,
                    "group_size": len(group_ids),
                    "covered": covered,
                    "not_covered": len(group_ids) - covered,
                    "percent": _pct(covered, len(group_ids)),
                    "logged": len(logged),
                    "inside_count": len(inside_ids),
                    "outside_count": len(outside_ids),
                    "boys_inside": FollowUpPerformanceService._servant_boy_rows(
                        inside_ids,
                        boys_by_id,
                        logged_by_boy,
                        labels,
                        servant_names,
                        group_map,
                        group_servant_names,
                    ),
                    "boys_outside": FollowUpPerformanceService._servant_boy_rows(
                        outside_ids,
                        boys_by_id,
                        logged_by_boy,
                        labels,
                        servant_names,
                        group_map,
                        group_servant_names,
                    ),
                    "last": _iso(last),
                    "active": bool(logged),
                }
            )
        rows.sort(key=lambda s: (-s["percent"], s["teacher_name"]))
        return rows

    @staticmethod
    def _servant_boy_rows(
        boy_ids: set[int],
        boys_by_id: dict[int, _Member],
        by_boy: dict[int, list[FollowUp]],
        labels: dict[int, str],
        servant_names: dict[int, str],
        group_map: dict[int, int],
        group_servant_names: dict[int, str],
    ) -> list[dict]:
        """The boys behind one servant count, newest follow-up first.

        ``servant_name`` is the boy's own group servant (his responsible
        servant), which the outside-group card shows - not necessarily the
        servant who happened to record the follow-up.
        """
        rows = []
        for boy_id in boy_ids:
            boy = boys_by_id.get(boy_id)
            if boy is None:
                continue
            owner_id = group_map.get(boy.id)
            ordered = sorted(
                by_boy.get(boy_id, []),
                key=lambda r: (r.action_date, r.id),
                reverse=True,
            )
            last = ordered[0] if ordered else None
            rows.append(
                {
                    "id": boy.id,
                    "boy_id": boy.id,
                    "boy_name": boy.name,
                    "class_id": boy.class_id,
                    "class_name": labels.get(boy.class_id, ""),
                    "servant_id": owner_id,
                    "servant_name": group_servant_names.get(owner_id)
                    if owner_id
                    else None,
                    "last_date": _iso(last.action_date) if last else None,
                    "last_status": last.status.value if last and last.status else None,
                    "history": [
                        {
                            "id": r.id,
                            "date": _iso(r.action_date),
                            "status": r.status.value if r.status else None,
                            "teacher_id": r.teacher_assignment_id,
                            "teacher_name": servant_names.get(
                                r.teacher_assignment_id, "—"
                            ),
                            "note": r.note,
                        }
                        for r in ordered[:6]
                    ],
                }
            )
        rows.sort(key=lambda b: b["last_date"] or "", reverse=True)
        return rows

    @staticmethod
    def _by_class(
        classes: list[int],
        boys: list[_Member],
        by_boy: dict[int, list[FollowUp]],
        follow_ups: list[FollowUp],
        labels: dict[int, str],
    ) -> list[dict]:
        rows = []
        for c in classes:
            class_boys = [b for b in boys if b.class_id == c]
            followed = sum(1 for b in class_boys if by_boy.get(b.id))
            rows.append(
                {
                    "class_id": c,
                    "class_name": labels.get(c, ""),
                    "boys": len(class_boys),
                    "followed": followed,
                    "not_followed": len(class_boys) - followed,
                    "followups": sum(1 for f in follow_ups if f.class_id == c),
                    "percent": _pct(followed, len(class_boys)),
                }
            )
        return rows
