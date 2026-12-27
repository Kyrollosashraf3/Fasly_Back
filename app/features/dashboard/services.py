"""dashboard.py - Aggregated analytics for the Dashboard module.

Each source table is read once (scoped to what the login may see) and
aggregated in Python - data size is small (hundreds of boys/checks).
Two endpoints serve the whole dashboard: one summary and one boy drill-down.

Score (servant performance) = sum of trues per teacher-check:
    attend + prepare + liturgy + follow + teachers_meeting  (max 5/check)

Everything is grouped by ``class_id`` - a class name never enters an
aggregation, so historical rows keep counting for the class they were
recorded in even after boys are promoted.

A "boy" here is an active BOY ``user_assigns`` row and a "servant" an active
TEACHER/ADMIN one. Every ``boy_id`` / ``teacher_id`` in the payloads is that
assignment id (the response keys are unchanged so the frontend keeps working).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import joinedload

from app.config.logger import get_logger
from app.core.data.base import BaseService
from app.core.data.common import (
    annotate_follow_ups,
    assignment_ids_for_person,
    assignment_rows,
    ensure_boy_access,
    ensure_my_church,
    effective_role_enums,
    ensure_staff,
    get_or_404,
    group_boy_ids_for_teacher,
    group_owner_map,
    has_role,
    is_manager,
    is_only_boy,
    is_unrestricted,
    is_past_friday,
    my_class_ids,
    normalise,
    resolve_assignment,
    scope_attendance,
    scope_boys,
    scope_checks,
    scope_church,
    scope_follow_ups,
    scope_teachers,
)
from app.features.attendance.models.attend import Attend
from app.features.follow_up.models.follow_up import FollowUp
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.task.models.task import Task
from app.features.task_value.models.task_value import TaskValue
from app.features.trip_attendance.models.trip_attendance import TripAttendance
from app.features.teacher_check.models.teacher_check import TeacherCheck
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import GenderEnum, RoleEnum

logger = get_logger(__name__)

# First Friday of the church service year: fixed around 18 Sep
# (the Friday after Nayrouz feast).
SEASON_MONTH, SEASON_DAY = 9, 18


def _pct(present: int, total: int) -> float:
    return round(present * 100 / total, 1) if total else 0.0


def _attend_boy_id(attend: Attend) -> int | None:
    """The boy (BOY assignment) an attendance row belongs to."""
    return attend.user_assignment_id


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _age(birth_date: date | None) -> int | None:
    if birth_date is None:
        return None
    today = date.today()
    return today.year - birth_date.year - (
        (today.month, today.day) < (birth_date.month, birth_date.day)
    )


@dataclass(frozen=True)
class _Member:
    """A boy or a servant as the arithmetic below sees him.

    ``id`` is the assignment id; the personal columns come from ``persons``.
    """

    id: int
    person_id: int
    class_id: int | None
    name: str
    birth_date: date | None
    phone: str | None
    phone_2: str | None
    last_visit_date: date | None
    gender: str | None = None

    @classmethod
    def of(cls, assignment: UserAssignment) -> "_Member":
        person = assignment.person
        gender = getattr(person.gender, "value", person.gender)
        return cls(
            id=assignment.id,
            person_id=person.id,
            class_id=assignment.class_id,
            name=person.full_name or "",
            birth_date=person.birth_date,
            phone=person.phone,
            phone_2=person.phone_2,
            last_visit_date=person.last_visit_date,
            gender=gender,
        )

    @property
    def age(self) -> int | None:
        return _age(self.birth_date)


def current_year_class_ids(db, user, rows) -> list[int]:
    """Class ids that belong to the effective current academic year.

    Every class filter in the app lists the current year's classes only, so a
    page with no class selected must scope itself to the same year: the one
    pinned by the admin, else the year of the latest attendance, else newest.
    Church-wide logins with no class in that year fall back to all their classes.
    """
    from app.features.school_class.services import ClassService

    rows = list(rows)
    ids = [row.id for row in rows]
    if not ids:
        return []
    try:
        current = (ClassService(db, user).years().current_year or "").strip()
    except HTTPException:
        current = ""
    if not current:
        return ids
    in_year = [
        row.id
        for row in rows
        if str(getattr(row, "academic_year", "") or "").strip() == current
    ]
    return in_year or ids


def _season_start() -> date:
    """First Friday of the church service year.

    Fixed around 18 Sep; if that day isn't a Friday take the next one.
    If this year's hasn't come yet, use last year's.
    """
    today = date.today()
    start = date(today.year, SEASON_MONTH, SEASON_DAY)
    if today < start:
        start = date(today.year - 1, SEASON_MONTH, SEASON_DAY)
    while start.weekday() != 4:  # advance to Friday
        start += timedelta(days=1)
    return start


def _last_friday_passed() -> date:
    """Most recent Friday on or before today."""
    d = date.today()
    while d.weekday() != 4:
        d -= timedelta(days=1)
    return d


def _fridays_between(start: date, end: date) -> list[date]:
    """Every Friday from start to end (inclusive)."""
    out = []
    d = start
    while d <= end:
        out.append(d)
        d += timedelta(days=7)
    return out


def _completed_sessions(attends: list, class_ids: set | None = None) -> set[date]:
    """Set of Friday dates where at least one attendance row exists.

    A session is considered "completed" when at least one boy's attendance was
    recorded for that date (optionally filtered to ``class_ids``). Only completed
    sessions count for absence: a Friday with no records was simply not taken yet.
    """
    dates: set[date] = set()
    for a in attends:
        if a.date is None:
            continue
        if class_ids is not None and a.class_id not in class_ids:
            continue
        dates.add(a.date)
    return dates


def _trailing_streak(
    history: list, last_date: date | None, session_dates: set[date] | None = None
) -> int:
    """Consecutive presences counting BACKWARD from the last completed session.

    A boy is counted as absent on a completed session where he has no record.
    The streak stops at the first absence (explicit or implicit).
    """
    if not history or last_date is None:
        return 0

    if session_dates is None:
        # Legacy: only look at recorded rows
        if history[-1].date != last_date:
            return 0
        n = 0
        for r in reversed(history):
            if r.present:
                n += 1
            else:
                break
        return n

    by_date: dict[date, bool] = {r.date: r.present for r in history}
    # Walk completed sessions backwards, anchored at the most recent session
    # completed for this boy's own class (not a global Friday).
    ordered = sorted(session_dates, reverse=True)
    if not ordered:
        return 0
    n = 0
    for d in ordered:
        present = by_date.get(d, False)  # missing record = absent
        if present:
            n += 1
        else:
            break
    return n


def _per_date(recs: list, last_n: int, counters: dict) -> list[dict]:
    """One row per recorded day for the last N days (ascending).

    ``counters`` maps a field name to the predicate that counts it that day, so
    the boys' trend can carry both ``present`` and ``liturgy`` in one series.
    ``absent`` is derived from ``present`` when that key is present.
    """
    last_n = max(1, last_n)
    days = sorted({r.date for r in recs if r.date})
    out = []
    for d in days[-last_n:]:
        day = [r for r in recs if r.date == d]
        row = {"date": d.isoformat(), "total": len(day)}
        for key, fn in counters.items():
            row[key] = sum(1 for r in day if fn(r))
        if "present" in row:
            row["absent"] = len(day) - row["present"]
        out.append(row)
    return out


def _top_with_ties(ranked: list[dict], n: int) -> list[dict]:
    """First N of a score-sorted list, plus everyone tied with the Nth."""
    n = max(1, n)
    if len(ranked) <= n:
        return ranked
    cutoff = ranked[n - 1]["score"]
    return [s for s in ranked if s["score"] >= cutoff]


class DashboardService(BaseService):
    """Dashboard analytics. Read-only: the same scope the CRUD routes use.

    Everything below the ``---`` is pure arithmetic over rows already loaded
    (the dataset is hundreds of boys, not millions), so it never touches the
    database again.
    """

    # ----------------------------------------------------------------- scope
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

    def _classes(self):
        """The class catalogue this login may see.

        The filter is on ``SchoolClass.id`` (its own PK) - there is no
        ``classes.class_id`` column.
        """
        query = scope_church(self.db.query(SchoolClass), SchoolClass, self.user)
        class_ids = my_class_ids(self.db, self.user)
        return query if class_ids is None else query.filter(SchoolClass.id.in_(class_ids))

    def _class_labels(self) -> dict[int, str]:
        return {row.id: row.name for row in self._classes()}

    @staticmethod
    def _date_range(date_mode: str) -> tuple[date | None, date | None]:
        """Turn the date filter selection into a ``(from, to)`` window.

        * ``last_friday`` -> that single day (the latest Friday on/before today)
        * ``season``      -> the church service year start until today
        * ``all``         -> no bounds (every recorded day)
        """
        if date_mode == "last_friday":
            day = _last_friday_passed()
            return day, day
        if date_mode == "season":
            return _season_start(), date.today()
        return None, None

    @staticmethod
    def _streak_window(streak_from, streak_to) -> tuple | None:
        """The explicit Friday range the "المواظبون" list is measured over.

        ``None`` keeps the trailing-streak behaviour. A half range is treated as
        that single Friday, and a reversed pair is a client mistake.
        """
        if streak_from is None and streak_to is None:
            return None
        lo = streak_from or streak_to
        hi = streak_to or streak_from
        if lo > hi:
            raise HTTPException(
                status_code=422, detail="streak_from must be on or before streak_to"
            )
        return lo, hi

    # --------------------------------------------------------------- sources
    def _boys(self) -> list[_Member]:
        """Active BOY assignments this login may see."""
        rows = (
            scope_boys(self.db, self.db.query(UserAssignment), self.user)
            .order_by(UserAssignment.id)
            .all()
        )
        return [_Member.of(a) for a in rows if a.person is not None]

    def _teachers(self) -> list[_Member]:
        """Servant assignments this login may see (a boy's login never gets here)."""
        if is_only_boy(self.user):
            return []
        try:
            query = scope_teachers(self.db, self.db.query(UserAssignment), self.user)
        except HTTPException:
            return []
        return [_Member.of(a) for a in query.all() if a.person is not None]

    def _teachers_by_id(self) -> dict[int, str]:
        return {t.id: t.name for t in self._teachers()}

    def _attends(self) -> list[Attend]:
        """Past-Friday attendance rows of BOY assignments in this view."""
        return [
            row
            for row in scope_attendance(
                self.db, self.db.query(Attend), self.user
            ).all()
            if is_past_friday(row.date)
            and row.user_assignment is not None
            and row.user_assignment.role is not None
            and row.user_assignment.role.name == "BOY"
        ]

    def _checks(self) -> list[TeacherCheck]:
        """A boy's login never reaches the servant review sheet."""
        if is_only_boy(self.user):
            return []
        try:
            query = scope_checks(self.db, self.db.query(TeacherCheck), self.user)
        except HTTPException:
            return []
        return [row for row in query.all() if is_past_friday(row.date)]

    def _follow_ups(self) -> list[FollowUp]:
        """Follow-up contacts this login may see (a boy's login never gets here)."""
        if is_only_boy(self.user):
            return []
        try:
            query = scope_follow_ups(self.db, self.db.query(FollowUp), self.user)
        except HTTPException:
            return []
        return annotate_follow_ups(self.db, query.all())

    # ---------------- main summary ----------------
    def summary(
        self,
        class_id: int | None = None,
        class_ids: list[int] | None = None,
        streak_n: int = 4,
        absent_n: int = 4,
        top_n: int = 5,
        trend_n: int = 8,
        teacher_trend_n: int = 8,
        period_days: int = 30,
        date_mode: str = "all",
        streak_from=None,
        streak_to=None,
        my_group: bool = False,
        gender: str | None = None,
    ) -> dict:
        classes = self._scope_classes(class_id, class_ids)
        labels = self._class_labels()
        class_set = set(classes)

        # The date filter drives the WHOLE page: a specific Friday, the whole
        # period or the church year so far (see ``_date_range``).
        date_from, date_to = self._date_range(date_mode)

        def in_range(value) -> bool:
            if value is None:
                return False
            if date_from is not None and value < date_from:
                return False
            if date_to is not None and value > date_to:
                return False
            return True

        # Narrow every source row to the classes in scope first, so the class
        # picker really drives the whole page.
        boys = [b for b in self._boys() if b.class_id in class_set]
        if my_group:
            teacher_ids = assignment_ids_for_person(
                self.db,
                self.user.person_id,
                church_id=self.user.church_id,
                role_names=("TEACHER",),
                active_only=True,
            )
            group_ids = self._group_boy_ids(teacher_ids)
            boys = [b for b in boys if b.id in group_ids]
        if gender in ("m", "f"):
            boys = [b for b in boys if b.gender == gender]
        boy_ids = {b.id for b in boys}
        scoped_attends = [
            a
            for a in self._attends()
            if a.class_id in class_set and _attend_boy_id(a) in boy_ids
        ]
        attends = [a for a in scoped_attends if in_range(a.date)]
        checks = [
            c for c in self._checks() if c.class_id in class_set and in_range(c.date)
        ]
        teachers = [t for t in self._teachers() if t.class_id in class_set]
        follow_ups = [
            f
            for f in self._follow_ups()
            if f.class_id in class_set
            and in_range(f.action_date)
            and (f.boy_assignment_id is None or f.boy_assignment_id in boy_ids)
        ]

        boys_by_id = {b.id: b for b in boys}
        histories = self._histories(attends)

        # The streak list can be measured over its own Friday range, so it keeps
        # working even when the page filter is narrowed to a single Friday.
        window = self._streak_window(streak_from, streak_to)
        streak_rows = scoped_attends if window is not None else attends
        streak_sessions = self._class_sessions(streak_rows, classes, window)
        streak_histories = (
            histories if window is None else self._histories(streak_rows)
        )

        dates = sorted({a.date for a in attends if a.date})
        last_date = dates[-1] if dates else None
        servant_list = self._servant_scores(checks, teachers)

        period_days = max(1, period_days)
        period_start = date_from or (date.today() - timedelta(days=period_days))

        result = {
            "scope": {
                "classes": classes,
                "class_labels": labels,
                "single_class": len(classes) == 1,
                "streak_n": streak_n,
                "absent_n": absent_n,
                "top_n": max(1, top_n),
                "trend_n": max(1, trend_n),
                "teacher_trend_n": max(1, teacher_trend_n),
                "period_days": period_days,
                "period_start": period_start.isoformat(),
                "date_mode": date_mode,
                "date_from": _iso(date_from),
                "date_to": _iso(date_to),
                "my_group": bool(my_group),
                "gender": gender,
            },
            "counts": {
                "boys": len(boys),
                "fridays": len(dates),
                "teachers": len(teachers),
                "follow_ups": len(follow_ups),
            },
            "boys_trend": _per_date(
                attends,
                trend_n,
                {"present": lambda r: r.present, "liturgy": lambda r: r.liturgy},
            ),
            "teachers_trend": _per_date(
                checks, teacher_trend_n, {"present": lambda r: r.attend}
            ),
            "attendance": self._attendance_stats(attends, classes, boys),
            "servants": servant_list,
            "top_servants": _top_with_ties(servant_list, top_n),
            "streaks": self._streaks(
                streak_histories, boys_by_id, classes, streak_n, streak_sessions, window
            ),
            "streak_window": {
                "from": _iso(window[0]) if window else None,
                "to": _iso(window[1]) if window else None,
                "by_class": {
                    c: len(sessions) for c, sessions in streak_sessions.items()
                },
            },
            "streak_options": [
                d.isoformat()
                for d in sorted(
                    {a.date for a in scoped_attends if a.date}, reverse=True
                )
            ],
            # Both lists are about the *recorded* sessions, not about the date
            # filter: inside one Friday nobody can be absent twice, and a class
            # that did not record that very Friday still has its own last one.
            "last_friday": self._last_friday(
                scoped_attends, boys_by_id, boys, classes, last_date
            ),
            "frequent_absent": self._frequent_absent(
                histories, boys_by_id, boys, classes, absent_n, scoped_attends
            ),
            "follow": {
                "period_days": period_days,
                "period_start": period_start.isoformat(),
                "boys": self._follow_coverage(boys, follow_ups, classes, period_start, "boy"),
                "servants": self._follow_coverage(
                    teachers, follow_ups, classes, period_start, "teacher"
                ),
            },
            "confession": {
                "period_days": period_days,
                "period_start": period_start.isoformat(),
                "boys": self._late_confession(boys, classes, period_start, "boy"),
                "servants": self._late_confession(
                    teachers, classes, period_start, "teacher"
                ),
            },
        }
        logger.info(
            "Dashboard summary classes=%s attends=%d boys=%d teachers=%d",
            classes,
            len(attends),
            len(boys),
            len(teachers),
        )
        return result

    # ---------------- home dashboard ----------------
    def _group_boy_ids(self, teacher_assignment_ids: list[int]) -> set[int]:
        """The boys in the follow-up groups of a servant's assignments."""
        return group_boy_ids_for_teacher(self.db, teacher_assignment_ids)

    def my_performance(self) -> dict:
        """The numbers the home screen is built on, for whoever is looking.

        A servant is measured on his own group and his own reviews; a class
        amin on his whole class; the general amin on every class. Two windows
        come back from one read - the last 7 days and the church year so far -
        so the screen never asks twice.

        Denominators are the honest ones: a servant's season ratios come from
        his own review sheet - ticks over the Fridays that have one - while an
        amin's attendance ratio is boys times the Fridays that actually have
        records, and coverage is the boys reached at least once.
        """
        classes = self._scope_classes(None)
        class_set = set(classes)

        # A plain servant is measured on his own group; managers on their scope.
        is_servant_view = has_role(self.user, RoleEnum.TEACHER) and not is_manager(
            self.user
        )
        teacher_assignment_ids = (
            assignment_ids_for_person(
                self.db,
                self.user.person_id,
                church_id=self.user.church_id,
                role_names=("TEACHER",),
                active_only=True,
            )
            if is_servant_view
            else []
        )
        group_ids = (
            self._group_boy_ids(teacher_assignment_ids) if is_servant_view else None
        )

        boys = [
            b
            for b in self._boys()
            if b.class_id in class_set and (group_ids is None or b.id in group_ids)
        ]
        boy_ids = {b.id for b in boys}
        attends = [a for a in self._attends() if _attend_boy_id(a) in boy_ids]
        checks = [c for c in self._checks() if c.class_id in class_set]
        follow_ups = [
            f
            for f in self._follow_ups()
            if f.class_id in class_set
            and (not is_servant_view or f.teacher_assignment_id in teacher_assignment_ids)
        ]
        servants = [t for t in self._teachers() if t.class_id in class_set]

        season_from = _season_start()
        week_from = date.today() - timedelta(days=7)

        # A check row exists only when something was ticked, so a servant who
        # did nothing has no row. The denominator of his card is the Fridays
        # his class sheet was actually taken, not his own row count.
        season_check_weeks = (
            len(self._check_session_dates(classes, season_from))
            if is_servant_view
            else 0
        )

        week = self._window_stats(boys, attends, checks, follow_ups, week_from)
        season = (
            # A servant's season card is his own Friday sheet, not his boys'
            # attendance rows: the home screen then reads exactly what the
            # servants' performance table reads for him.
            self._own_scorecard(checks, follow_ups, season_from, season_check_weeks)
            if is_servant_view
            # An amin's card is the boys performance page's own arithmetic -
            # per-class completed Fridays, session-aware absence - so the two
            # screens cannot disagree about the same church year.
            else self._amin_scorecard(boys, attends, follow_ups, classes, season_from)
        )

        # The set behind the week coverage ratio is bookkeeping, not payload.
        week.pop("reached")

        if is_servant_view:
            kind = "group"
        elif len(classes) == 1:
            kind = "class"
        else:
            kind = "all"

        return {
            "scope": {
                "kind": kind,
                "class_id": classes[0] if len(classes) == 1 else None,
                "teacher_id": (
                    teacher_assignment_ids[0]
                    if len(teacher_assignment_ids) == 1
                    else None
                ),
                "teacher_assignment_ids": teacher_assignment_ids,
                "boys": len(boys),
                "servants": len(servants),
                "season_from": _iso(season_from),
                "week_from": _iso(week_from),
            },
            "week": week,
            "season": season,
        }

    @staticmethod
    def _window_stats(
        boys: list,
        attends: list,
        checks: list,
        follow_ups: list,
        date_from: date,
    ) -> dict:
        """One window of the six home ratios, plus the counts behind them."""
        today = date.today()

        def inside(value) -> bool:
            """Rows from ``date_from`` up to today, inclusive."""
            return value is not None and date_from <= value <= today

        sessions = {a.date for a in attends if inside(a.date)}
        recs = {(_attend_boy_id(a), a.date): a for a in attends if inside(a.date)}
        total = len(boys) * len(sessions)
        present = sum(
            1
            for b in boys
            for d in sessions
            if getattr(recs.get((b.id, d)), "present", False)
        )
        liturgy = sum(
            1
            for b in boys
            for d in sessions
            if getattr(recs.get((b.id, d)), "liturgy", False)
        )

        filled = [c for c in checks if inside(c.date)]
        prepare = sum(1 for c in filled if c.prepare)
        meeting = sum(1 for c in filled if c.teachers_meeting)

        logged = [
            f
            for f in follow_ups
            if inside(f.action_date) and f.boy_assignment_id is not None
        ]
        reached = {f.boy_assignment_id for f in logged}
        followed = sum(1 for b in boys if b.id in reached)

        return {
            "sessions": len(sessions),
            "checks": len(filled),
            "present": present,
            "absent": total - present,
            "total": total,
            "liturgy_present": liturgy,
            "attendance": _pct(present, total),
            "liturgy": _pct(liturgy, total),
            "prepare": _pct(prepare, len(filled)),
            "teachers_meeting": _pct(meeting, len(filled)),
            "follow": _pct(followed, len(boys)),
            "follow_ups": len(logged),
            "followed_boys": followed,
            "pending_boys": len(boys) - followed,
            "reached": reached,
        }

    def _check_session_dates(
        self, class_ids: list[int], date_from: date | None = None
    ) -> set[date]:
        """The Fridays a class's servant-review sheet was recorded (any servant).

        A check row only exists for a fact that happened, so this - not the
        number of rows - is what a ratio per Friday is measured against.
        """
        query = self.db.query(TeacherCheck.date).filter(
            TeacherCheck.class_id.in_(class_ids)
        )
        if date_from is not None:
            query = query.filter(TeacherCheck.date >= date_from)
        return {row[0] for row in query.distinct().all() if row[0] is not None}

    @staticmethod
    def _own_scorecard(
        checks: list, follow_ups: list, date_from: date, sessions: int
    ) -> dict:
        """One servant's season, counted the way the servants' table counts it.

        The Friday review sheet is the only source: the denominator is the
        number of Fridays his class sheet was taken (``sessions``), and each
        ratio is that column's ticks over them - the same ``_servant_scores``
        arithmetic the amin sees. Missing a Friday means no row and no tick.
        """
        today = date.today()

        def inside(value) -> bool:
            return value is not None and date_from <= value <= today

        filled = [c for c in checks if inside(c.date)]
        # ``sessions`` is the class's real denominator; if it is unknown (rows
        # recorded under an older class), fall back to the servant's own dates.
        weeks = sessions or len({c.date for c in filled})
        ticks = {
            flag: sum(1 for c in filled if getattr(c, flag))
            for flag in DashboardService.SERVANT_FLAGS
        }
        return {
            "sessions": weeks,
            "checks": weeks,
            "total": weeks,
            "present": ticks["attend"],
            "absent": weeks - ticks["attend"],
            "liturgy_present": ticks["liturgy"],
            "prepare_present": ticks["prepare"],
            "meeting_present": ticks["teachers_meeting"],
            "follow_present": ticks["follow"],
            "attendance": _pct(ticks["attend"], weeks),
            "liturgy": _pct(ticks["liturgy"], weeks),
            "prepare": _pct(ticks["prepare"], weeks),
            "teachers_meeting": _pct(ticks["teachers_meeting"], weeks),
            "follow": _pct(ticks["follow"], weeks),
            "follow_ups": sum(
                1
                for f in follow_ups
                if inside(f.action_date) and f.boy_assignment_id is not None
            ),
        }

    def _amin_scorecard(
        self,
        boys: list,
        attends: list,
        follow_ups: list,
        classes: list[int],
        season_from: date,
    ) -> dict:
        """The general amin's season scorecard.

        Uses the exact arithmetic of the boys performance page:
        per-class completed Fridays, average attendance and liturgy ratios out of
        total registered boys (not summing counts over fridays), and follow-up
        coverage metrics.
        """
        today = date.today()
        season_attends = [
            a for a in attends if a.date is not None and season_from <= a.date <= today
        ]
        stats = self._attendance_stats(season_attends, classes, boys)

        season_follow = [
            f
            for f in follow_ups
            if f.action_date is not None
            and season_from <= f.action_date <= today
            and f.boy_assignment_id is not None
        ]
        reached = {f.boy_assignment_id for f in season_follow}
        followed_boys = sum(1 for b in boys if b.id in reached)
        pending_boys = max(0, len(boys) - followed_boys)

        return {
            "sessions": stats["fridays"],
            "checks": stats["fridays"],
            "total": stats["total"],
            "present": stats["present"],
            "absent": stats["absent"],
            "attendance": stats["percent"],
            "liturgy": stats["liturgy_percent"],
            "avg_present": stats["avg_present"],
            "avg_liturgy": stats["avg_liturgy"],
            "boys": len(boys),
            "follow_ups": len(season_follow),
            "followed_boys": followed_boys,
            "pending_boys": pending_boys,
            "follow": _pct(followed_boys, len(boys)),
            "by_class": stats["by_class"],
        }

    # ---------------- today check ----------------
    def today_check_tasks(self, class_id: int) -> list[dict]:
        ensure_staff(self.user)
        school_class = get_or_404(self.db, SchoolClass, class_id, "Class")
        ensure_my_church(self.db, self.user, school_class.church_id)
        tasks = (
            self.db.query(Task)
            .filter(Task.class_id == class_id, Task.status == "active")
            .order_by(Task.task_name)
            .all()
        )
        return [
            {"task_id": task.id, "task_name": task.task_name, "value": task.value}
            for task in tasks
        ]

    def today_check(
        self,
        class_id: int,
        task_id: int,
        status: str = "all",
        gender: GenderEnum = GenderEnum.MALE,
        search: str = "",
    ) -> dict:
        """Every boy of one gender in the class, complete only when all three pass.

        Attendance is *this week's* service, i.e. the most recent Friday: today
        when today is Friday, otherwise the Friday already past. The sheet is
        read on any day of the week, so "today" would show an empty service.

        The recitation carries no date on purpose - a boy who said this task's
        portion has said it, whichever Friday it was.

        ``search`` keeps the names that contain it once spelling is folded, so
        the downloaded sheet holds the same rows the page's search bar shows.

        This read-only page intentionally lets every servant inspect every class;
        the rest of the dashboard keeps its usual class scope.
        """
        ensure_staff(self.user)
        school_class = get_or_404(self.db, SchoolClass, class_id, "Class")
        ensure_my_church(self.db, self.user, school_class.church_id)
        task = get_or_404(self.db, Task, task_id, "Task")
        if task.class_id != class_id:
            raise HTTPException(status_code=400, detail="Task does not belong to this class.")

        check_date = _last_friday_passed()
        boys = (
            self.db.query(UserAssignment)
            .join(Person, Person.id == UserAssignment.person_id)
            .join(Role, Role.id == UserAssignment.role_id)
            .options(joinedload(UserAssignment.person))
            .filter(
                UserAssignment.class_id == class_id,
                UserAssignment.is_active.is_(True),
                Role.name == "BOY",
                Person.gender == gender,
            )
            .order_by(Person.full_name)
            .all()
        )
        attends = (
            self.db.query(Attend)
            .join(UserAssignment, Attend.user_assignment_id == UserAssignment.id)
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(
                Attend.class_id == class_id,
                Attend.date == check_date,
                Role.name == "BOY",
            )
            .all()
        )
        attendance_by_boy = {a.user_assignment_id: a for a in attends}
        recited_boy_ids = {
            int(row[0])
            for row in self.db.query(TaskValue.boy_assignment_id)
            .filter(TaskValue.task_id == task_id)
            .all()
        }

        rows = []
        for boy in boys:
            attend = attendance_by_boy.get(boy.id)
            present = bool(attend and attend.present)
            liturgy = bool(attend and attend.liturgy)
            recited = boy.id in recited_boy_ids
            rows.append(
                {
                    "boy_id": boy.id,
                    "boy_name": boy.person.full_name,
                    "complete": present and liturgy and recited,
                    "present": present,
                    "liturgy": liturgy,
                    "recited": recited,
                }
            )

        if search.strip():
            needle = normalise(search)
            rows = [row for row in rows if needle in normalise(row["boy_name"])]

        if status != "all":
            wanted = status == "complete"
            rows = [row for row in rows if row["complete"] is wanted]

        return {
            "date": _iso(check_date),
            "class_id": school_class.id,
            "class_name": school_class.name,
            "task_id": task.id,
            "task_name": task.task_name,
            "boys": rows,
        }

    # ---------------- arithmetic helpers ----------------
    @staticmethod
    def _histories(attends: list) -> dict:
        """Per-boy records sorted by date (ascending)."""
        histories: dict = {}
        for a in attends:
            histories.setdefault(_attend_boy_id(a), []).append(a)
        for h in histories.values():
            h.sort(key=lambda r: r.date)
        return histories

    @staticmethod
    def _class_sessions(rows: list, classes: list[int], window=None) -> dict:
        """Completed Fridays per class, optionally narrowed to a Friday range."""
        out: dict[int, set] = {}
        for c in classes:
            dates = _completed_sessions(rows, {c})
            if window is not None:
                lo, hi = window
                dates = {d for d in dates if lo <= d <= hi}
            out[c] = dates
        return out

    @staticmethod
    def _empty_groups(classes: list[int]) -> dict:
        return {c: [] for c in classes}

    def _follow_coverage(
        self, people: list, follow_ups: list, classes: list[int], period_start, kind: str
    ) -> dict:
        """Who logged / received a follow-up inside the period, grouped by class.

        ``kind`` is ``"boy"`` (people are boys, keyed by their BOY assignment)
        or ``"teacher"`` (people are servants, keyed by the servant assignment
        that recorded the follow-up).
        """
        person_fk = "boy_id" if kind == "boy" else "teacher_id"
        name_key = "boy_name" if kind == "boy" else "teacher_name"
        follow_attr = "boy_assignment_id" if kind == "boy" else "teacher_assignment_id"
        recent = [
            f
            for f in follow_ups
            if f.action_date and f.action_date >= period_start
        ]
        by_person: dict = {}
        for f in recent:
            key = getattr(f, follow_attr)
            if key is None:
                continue
            by_person.setdefault(key, []).append(f)

        done = self._empty_groups(classes)
        todo = self._empty_groups(classes)
        for p in people:
            rows = by_person.get(p.id, [])
            entry = {
                person_fk: p.id,
                name_key: p.name,
                "class_id": p.class_id,
                "gender": p.gender,
                "phone": p.phone,
                "phone_2": p.phone_2,
            }
            if rows:
                entry["count"] = len(rows)
                entry["last"] = max(r.action_date for r in rows).isoformat()
                done.setdefault(p.class_id, []).append(entry)
            else:
                todo.setdefault(p.class_id, []).append(entry)

        for groups in (done, todo):
            for rows in groups.values():
                rows.sort(key=lambda x: x[name_key])
        return {
            "done": done,
            "todo": todo,
            "done_count": sum(len(v) for v in done.values()),
            "todo_count": sum(len(v) for v in todo.values()),
        }

    def _late_confession(
        self, people: list, classes: list[int], period_start, kind: str
    ) -> dict:
        """People whose last confession/visit is missing or older than the period."""
        person_fk = "boy_id" if kind == "boy" else "teacher_id"
        name_key = "boy_name" if kind == "boy" else "teacher_name"
        late = self._empty_groups(classes)
        ok = 0
        for p in people:
            last = p.last_visit_date
            if last is None or last < period_start:
                late.setdefault(p.class_id, []).append(
                    {
                        person_fk: p.id,
                        name_key: p.name,
                        "class_id": p.class_id,
                        "last_visit_date": _iso(last),
                        "days": (date.today() - last).days if last else None,
                        "gender": p.gender,
                        "phone": p.phone,
                        "phone_2": p.phone_2,
                    }
                )
            else:
                ok += 1
        for rows in late.values():
            rows.sort(
                key=lambda x: (x["last_visit_date"] is not None, x["last_visit_date"] or "")
            )
        return {
            "late": late,
            "late_count": sum(len(v) for v in late.values()),
            "ok_count": ok,
        }

    def _attendance_stats(self, attends: list, classes: list[int], boys: list) -> dict:
        """Overall and per-class attendance stats with session-aware absence.

        Missing record on a completed session = absent. Sessions with no records
        are ignored.

        The headline ratios read as an average Friday, not a sum of the year:
        the boys who were present on a typical recorded Friday out of the boys
        registered in the classes that have records. «٣٠٠ من ٥٠٠ ولد» عبر ٤ جمع
        says more honestly than «١٢٠٠ من ٤٠٠٠ سجل».
        """
        boys_by_class: dict[int, list] = {}
        for b in boys:
            boys_by_class.setdefault(b.class_id, []).append(b)

        session_dates_by_class: dict[int, set[date]] = {}
        for a in attends:
            if a.date:
                session_dates_by_class.setdefault(a.class_id, set()).add(a.date)

        present_total = 0
        liturgy_total = 0
        total_total = 0
        absent_total = 0
        # Average present per recorded Friday, and the boys it is measured on.
        avg_present = 0.0
        avg_liturgy = 0.0
        counted_boys = 0
        by_class = {}
        for c in classes:
            class_boys = boys_by_class.get(c, [])
            sessions = session_dates_by_class.get(c, set())
            n_sessions = len(sessions)
            # Build a lookup: (boy_id, date) -> record
            recs_map: dict[tuple, object] = {}
            for a in attends:
                if a.class_id == c:
                    recs_map[(_attend_boy_id(a), a.date)] = a

            p = 0
            l = 0
            total = len(class_boys) * n_sessions
            for b in class_boys:
                for d in sessions:
                    rec = recs_map.get((b.id, d))
                    if rec and rec.present:
                        p += 1
                    if rec and rec.liturgy:
                        l += 1
            absent = total - p
            by_class[c] = {
                "present": p,
                "absent": absent,
                "total": total,
                "percent": _pct(p, total),
                "liturgy": l,
                "liturgy_percent": _pct(l, total),
                "sessions": n_sessions,
                "boys": len(class_boys),
                "avg_present": round(p / n_sessions) if n_sessions else 0,
                "avg_liturgy": round(l / n_sessions) if n_sessions else 0,
            }
            present_total += p
            liturgy_total += l
            total_total += total
            absent_total += absent
            if n_sessions:
                avg_present += p / n_sessions
                avg_liturgy += l / n_sessions
                counted_boys += len(class_boys)
        return {
            "present": present_total,
            "absent": absent_total,
            "total": total_total,
            "percent": _pct(avg_present, counted_boys),
            "liturgy_present": liturgy_total,
            "liturgy_percent": _pct(avg_liturgy, counted_boys),
            "boys": counted_boys,
            "avg_present": round(avg_present),
            "avg_liturgy": round(avg_liturgy),
            "fridays": len({a.date for a in attends if a.date}),
            "by_class": by_class,
        }

    @staticmethod
    def _boy_name(boys_by_id: dict, boy_id) -> str:
        boy = boys_by_id.get(boy_id)
        return boy.name if boy is not None and boy.name else "—"

    def _boy_class(self, boys_by_id: dict, boy_id, fallback: int | None = None):
        boy = boys_by_id.get(boy_id)
        if boy is not None:
            return boy.class_id
        return fallback

    def _streaks(
        self, histories, boys_by_id, classes, streak_n, class_sessions, window=None
    ) -> dict:
        """The «المواظبون على الحضور» list, either a trailing streak or a range.

        Without ``window``: boys present N consecutive fridays up to their
        class's last session. With one (an explicit ``from`` / ``to`` pair):
        boys present on EVERY session of that range, so a single absence inside
        the chosen period drops them.

        ``class_sessions`` is the per-class set of Fridays that counts (see
        ``_class_sessions``): a Friday another class recorded is not a session
        for this class, so it must neither count nor break anything.
        """
        groups = {c: [] for c in classes}
        for boy_id, h in histories.items():
            c = self._boy_class(boys_by_id, boy_id, h[0].class_id)
            if c not in groups:
                continue
            sessions = class_sessions.get(c, set())
            s = _trailing_streak(h, max(sessions) if sessions else None, sessions)
            wanted = len(sessions) if window is not None else streak_n
            if sessions and s >= wanted:
                boy = boys_by_id.get(boy_id)
                groups[c].append(
                    {
                        "boy_id": boy_id,
                        "boy_name": self._boy_name(boys_by_id, boy_id),
                        "streak": s,
                        "class_id": boy.class_id if boy else c,
                        "gender": boy.gender if boy else None,
                        "phone": boy.phone if boy else None,
                        "phone_2": boy.phone_2 if boy else None,
                    }
                )
        for lst in groups.values():
            lst.sort(key=lambda x: (-x["streak"], x["boy_name"]))
        return groups

    def _last_friday(
        self, attends, boys_by_id, boys: list, classes, last_date
    ) -> dict:
        """Absentees of the last session completed for each boy's class.

        A session is completed per class: a Friday another class recorded is not
        a session for this class, so its boys are neither present nor absent.
        A boy with NO record on his class's last session counts as absent
        (Solution B: only-true recording, missing = absent on completed session).
        """
        class_set = set(classes)
        class_last: dict[int, date] = {}
        for a in attends:
            if a.date is None or a.class_id not in class_set:
                continue
            if a.class_id not in class_last or a.date > class_last[a.class_id]:
                class_last[a.class_id] = a.date

        recs = {(_attend_boy_id(a), a.date): a for a in attends}
        absent: list[dict] = []
        present_n = 0
        for b in boys:
            session = class_last.get(b.class_id)
            if session is None:
                # No completed session for this class yet - not "absent".
                continue
            rec = recs.get((b.id, session))
            if rec is not None and rec.present:
                present_n += 1
                continue
            absent.append(
                {
                    "boy_id": b.id,
                    "boy_name": b.name or "—",
                    "class_id": b.class_id,
                    "date": _iso(session),
                    "gender": b.gender,
                    "phone": b.phone,
                    "phone_2": b.phone_2,
                }
            )
        absent.sort(key=lambda x: x["boy_name"])
        by_class = {c: [] for c in classes}
        for row in absent:
            if row["class_id"] in by_class:
                by_class[row["class_id"]].append(row)
        return {
            "date": _iso(max(class_last.values())) if class_last else None,
            "dates": {c: _iso(d) for c, d in class_last.items()},
            "present_count": present_n,
            "absent_count": len(absent),
            "absent": absent,
            "by_class": by_class,
        }

    def _frequent_absent(
        self, histories, boys_by_id, boys: list, classes, absent_n, all_attends: list
    ) -> dict:
        """Boys absent on more than N completed sessions, grouped by class.

        Missing record on a completed session = absent (Solution B).
        """
        groups = {c: [] for c in classes}
        # per-class session sets
        class_sessions: dict[int, set[date]] = {}
        for a in all_attends:
            if a.date:
                class_sessions.setdefault(a.class_id, set()).add(a.date)

        # build presence map: boy_id -> {date -> present}
        presence: dict[int, dict[date, bool]] = {}
        for a in all_attends:
            if a.date:
                presence.setdefault(_attend_boy_id(a), {})[a.date] = a.present

        for b in boys:
            c = b.class_id
            if c not in groups:
                continue
            sessions = class_sessions.get(c, set())
            n_sessions = len(sessions)
            if not n_sessions:
                continue
            boy_map = presence.get(b.id, {})
            n_present = sum(1 for d in sessions if boy_map.get(d, False))
            n_abs = n_sessions - n_present
            if n_abs > absent_n:
                groups[c].append(
                    {
                        "boy_id": b.id,
                        "boy_name": b.name or "—",
                        "absent_count": n_abs,
                        "present_count": n_present,
                        "percent": _pct(n_present, n_sessions),
                        "gender": b.gender,
                        "phone": b.phone,
                        "phone_2": b.phone_2,
                    }
                )
        for lst in groups.values():
            lst.sort(key=lambda x: (-x["absent_count"], x["boy_name"]))
        return groups

    #: The five ticks the amin records per servant each Friday (max score 5).
    SERVANT_FLAGS = ("attend", "prepare", "liturgy", "follow", "teachers_meeting")

    @staticmethod
    def _servant_scores(checks: list, teachers: list) -> list[dict]:
        """Per-servant true-counts, sorted by score desc then name.

        Score = attend + prepare + liturgy + follow + teachers_meeting (max 5).
        ``teacher_id`` in the payload is the servant's assignment id.

        A check row exists only when something was ticked, so ``checks`` is the
        number of Fridays the class sheet was taken - never the servant's own
        row count. That way a servant who did nothing still shows up with 0
        ticks against the same denominator as everyone else.
        """
        weeks_by_class: dict = {}
        for r in checks:
            if r.date is not None:
                weeks_by_class.setdefault(r.class_id, set()).add(r.date)

        servants: dict = {}
        for t in teachers:
            servants[t.id] = {
                "teacher_id": t.id,
                "teacher_name": t.name,
                "class_id": t.class_id,
                "score": 0,
                "checks": len(weeks_by_class.get(t.class_id, ())),
                **{flag: 0 for flag in DashboardService.SERVANT_FLAGS},
            }
        for r in checks:
            s = servants.get(r.teacher_assignment_id)
            if s is None:
                continue
            for flag in DashboardService.SERVANT_FLAGS:
                if getattr(r, flag):
                    s[flag] += 1
                    s["score"] += 1
        return sorted(
            servants.values(), key=lambda s: (-s["score"], s["teacher_name"])
        )

    # ---------------- birthdays ----------------
    @staticmethod
    def _birthday_occurrence(birth_date: date, year: int) -> date:
        try:
            return birth_date.replace(year=year)
        except ValueError:  # 29 Feb on a non-leap year
            return date(year, 2, 28)

    @classmethod
    def _birthday_offset(cls, birth_date: date, today: date) -> int:
        """Signed days from today to the nearest birthday occurrence."""
        offsets = [
            (cls._birthday_occurrence(birth_date, year) - today).days
            for year in (today.year - 1, today.year, today.year + 1)
        ]
        return min(offsets, key=abs)

    @classmethod
    def _in_birthday_window(
        cls, birth_date: date, window: str, today: date, month: int | None = None
    ) -> bool:
        """A chosen month replaces the quick window."""
        if month is not None:
            return birth_date.month == month
        if window == "month":
            return birth_date.month == today.month
        return abs(cls._birthday_offset(birth_date, today)) <= 7

    def _servant_names_for_boys(self, boys: list[_Member]) -> dict[int, str]:
        """``boy assignment id -> his group servant's name``."""
        owners = group_owner_map(self.db)
        wanted = {owners[b.id] for b in boys if b.id in owners}
        rows = assignment_rows(self.db, wanted)
        return {
            boy_id: rows[teacher_id].person.full_name
            for boy_id, teacher_id in owners.items()
            if teacher_id in rows and rows[teacher_id].person is not None
        }

    def birthdays(
        self,
        kind: str = "boys",
        window: str = "twoweeks",
        class_id: int | None = None,
        month: int | None = None,
    ) -> dict:
        """Upcoming birthdays for boys and/or servants, scoped to the login.

        A teacher only ever sees boys. Every row carries the contact phones,
        attendance %, mass % and - for a boy - his responsible servant.
        """
        ensure_staff(self.user)

        classes = self._scope_classes(class_id)
        class_set = set(classes)
        labels = self._class_labels()
        today = date.today()

        want_boys = kind in ("boys", "all")
        want_teachers = kind in ("teachers", "all")
        if not is_manager(self.user):
            # A servant only sees boys, whatever he asked for.
            want_teachers = False

        items: list[dict] = []

        if want_boys:
            attends_by_boy: dict[int, list] = {}
            for a in self._attends():
                if a.class_id in class_set:
                    attends_by_boy.setdefault(_attend_boy_id(a), []).append(a)
            boys = [
                b
                for b in self._boys()
                if b.class_id in class_set and b.birth_date is not None
            ]
            servant_names = self._servant_names_for_boys(boys)
            for b in boys:
                if not self._in_birthday_window(b.birth_date, window, today, month):
                    continue
                recs = attends_by_boy.get(b.id, [])
                present = sum(1 for r in recs if r.present)
                liturgy = sum(1 for r in recs if r.liturgy)
                items.append(
                    {
                        "kind": "boy",
                        "id": b.id,
                        "name": b.name,
                        "birth_date": _iso(b.birth_date),
                        "next_birthday": self._birthday_occurrence(
                            b.birth_date, today.year
                        ).isoformat(),
                        "days_until": self._birthday_offset(b.birth_date, today),
                        "age": b.age,
                        "phone": b.phone,
                        "phone_2": b.phone_2,
                        "class_id": b.class_id,
                        "class_name": labels.get(b.class_id),
                        "servant_name": servant_names.get(b.id),
                        "attendance_percent": _pct(present, len(recs)),
                        "liturgy_percent": _pct(liturgy, len(recs)),
                    }
                )

        if want_teachers:
            checks_by_teacher: dict[int, list] = {}
            for c in self._checks():
                if c.class_id in class_set:
                    checks_by_teacher.setdefault(c.teacher_assignment_id, []).append(c)
            for t in self._teachers():
                if (
                    t.class_id is None
                    or t.class_id not in class_set
                    or t.birth_date is None
                ):
                    continue
                if not self._in_birthday_window(t.birth_date, window, today, month):
                    continue
                recs = checks_by_teacher.get(t.id, [])
                present = sum(1 for r in recs if r.attend)
                liturgy = sum(1 for r in recs if r.liturgy)
                items.append(
                    {
                        "kind": "teacher",
                        "id": t.id,
                        "name": t.name,
                        "birth_date": _iso(t.birth_date),
                        "next_birthday": self._birthday_occurrence(
                            t.birth_date, today.year
                        ).isoformat(),
                        "days_until": self._birthday_offset(t.birth_date, today),
                        "age": t.age,
                        "phone": t.phone,
                        "phone_2": t.phone_2,
                        "class_id": t.class_id,
                        "class_name": labels.get(t.class_id),
                        "servant_name": None,
                        "attendance_percent": _pct(present, len(recs)),
                        "liturgy_percent": _pct(liturgy, len(recs)),
                    }
                )

        # Inside a chosen month the servant walks the list by day, not by distance.
        if month is None:
            items.sort(key=lambda x: (x["days_until"], x["name"]))
        else:
            items.sort(key=lambda x: (int(x["birth_date"].split("-")[2]), x["name"]))
        return {
            "kind": kind,
            "window": window,
            "month": month,
            "today": today.isoformat(),
            "count": len(items),
            "items": items,
        }

    # ---------------- create competition from a list ----------------
    def create_competition(self, data) -> dict:
        """Create a class competition and auto-register the selected boys.

        Called from «المواظبون على الحضور» and «أعياد الميلاد»: the dashboard
        already knows which boys belong in the list, so it sends their ids and
        this method writes the task then one recitation row per boy (which also
        credits each boy's reward from the class budget, like a normal recitation).
        """
        from app.features.promotion.services import ensure_current_service_year
        from app.features.task.schemas.task import TaskCreate
        from app.features.task.services import TaskService
        from app.features.task_value.schemas.task_value import TaskValueCreate
        from app.features.task_value.services import TaskValueService
        from app.features.wallet.services import _budget_used, _get_budget

        ids = list(dict.fromkeys(int(i) for i in data.boy_ids))
        valid = {
            int(row[0])
            for row in self.db.query(UserAssignment.id)
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(
                UserAssignment.id.in_(ids),
                UserAssignment.class_id == data.class_id,
                UserAssignment.is_active.is_(True),
                Role.name == "BOY",
            )
            .all()
        }
        ordered = [bid for bid in ids if bid in valid]
        if not ordered:
            raise HTTPException(
                status_code=400,
                detail="مفيش أولاد في الفصل ده لتسجيلهم في المسابقة.",
            )

        school_class = get_or_404(self.db, SchoolClass, data.class_id, "Class")
        if data.value > 0:
            year = ensure_current_service_year(self.db, school_class.church_id)
            budget = _get_budget(
                self.db, school_class.church_id, data.class_id, year.id
            )
            if budget is None and not (
                is_unrestricted(self.user)
                or RoleEnum.ABONA in effective_role_enums(self.user)
            ):
                raise HTTPException(
                    status_code=400,
                    detail="لا يوجد حد طايو لهذا الفصل في السنة الحالية. أمين المرحلة يحدده أولًا.",
                )
            if budget is not None:
                remaining = budget.limit_amount - _budget_used(self.db, budget.id)
                needed = data.value * len(ordered)
                if needed > remaining:
                    raise HTTPException(
                        status_code=400,
                        detail=f"الحد المتبقي للفصل {remaining} طايو فقط، والمطلوب {needed}.",
                    )

        tasks = TaskService(self.db, self.user)
        task = tasks.create(
            TaskCreate(
                task_name=data.task_name.strip(),
                value=data.value,
                class_id=data.class_id,
                created_at=data.created_at,
            )
        )
        if task.class_id != data.class_id:
            tasks.delete(task.id)
            raise HTTPException(
                status_code=403,
                detail="المسابقة لازم تكون في نفس الفصل.",
            )

        values = TaskValueService(self.db, self.user)
        action_date = data.action_date or date.today()
        registered = 0
        for bid in ordered:
            values.create(
                TaskValueCreate(
                    task_id=task.id,
                    boy_assignment_id=bid,
                    action_date=action_date,
                    received=False,
                )
            )
            registered += 1
        return {
            "task_id": task.id,
            "task_name": task.task_name,
            "class_id": task.class_id,
            "value": task.value,
            "registered": registered,
        }

    # ---------------- boy drill-down ----------------
    def boy_profile(self, boy_id: int) -> dict:
        """One boy's file. ``boy_id`` is the boy's BOY assignment id."""
        assignment = resolve_assignment(
            self.db,
            boy_id,
            allowed_roles=("BOY",),
            require_active=False,
            label="Boy",
        )
        ensure_boy_access(self.db, self.user, assignment)
        person = assignment.person

        recs = (
            self.db.query(Attend)
            .join(UserAssignment, Attend.user_assignment_id == UserAssignment.id)
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(
                UserAssignment.person_id == assignment.person_id,
                Role.name == "BOY",
            )
            .order_by(Attend.date)
            .all()
        )
        # Completed sessions come from every class this boy has records in, so a
        # promoted boy keeps the sessions taken while he was in his old class.
        # A session only counts for the class that actually recorded it.
        boy_class_ids = {r.class_id for r in recs if r.class_id is not None}
        if assignment.class_id is not None:
            boy_class_ids.add(assignment.class_id)
        class_attends = (
            self.db.query(Attend)
            .join(UserAssignment, Attend.user_assignment_id == UserAssignment.id)
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(
                Attend.class_id.in_(boy_class_ids),
                Role.name == "BOY",
            )
            .all()
        )
        session_dates = _completed_sessions(class_attends, boy_class_ids)
        by_date_rec = {r.date: r for r in recs}
        present_sessions = sum(
            1
            for d in session_dates
            if by_date_rec.get(d) and by_date_rec[d].present
        )
        total_sessions = len(session_dates)

        notes = [r.note for r in recs if r.note]
        if person.note:
            notes.insert(0, f"boy master note: {person.note}")
        season = self._season_table(recs, session_dates)
        gender = person.gender
        # The servant responsible for the boy's group (not only the class teacher).
        servant_name = None
        owner_id = group_owner_map(self.db).get(assignment.id)
        if owner_id is not None:
            owner_row = assignment_rows(self.db, [owner_id]).get(owner_id)
            if owner_row is not None and owner_row.person is not None:
                servant_name = owner_row.person.full_name
        return {
            "boy": {
                "id": assignment.id,
                "person_id": person.id,
                "boy_name": person.full_name,
                "gender": getattr(gender, "value", gender),
                "birth_date": _iso(person.birth_date),
                "age": _age(person.birth_date),
                "phone": person.phone,
                "phone_2": person.phone_2,
                "zone": person.zone,
                "address": person.address,
                "latitude": person.latitude,
                "longitude": person.longitude,
                "class_id": assignment.class_id,
                "note": person.note,
                "issue_flag": person.issue_flag,
                "servant_name": servant_name,
            },
            "servant_name": servant_name,
            "history": [
                {
                    "id": r.id,
                    "date": _iso(r.date),
                    "present": r.present,
                    "note": r.note,
                }
                for r in recs
            ],
            # session-aware totals: missing record on completed session = absent
            "present": present_sessions,
            "absent": total_sessions - present_sessions,
            "total": total_sessions,
            "percent": _pct(present_sessions, total_sessions),
            "notes": notes,
            "season": season,
            "session_dates": sorted(d.isoformat() for d in session_dates),
            "followups": self._boy_followups(assignment.person_id),
            "tasks": self._boy_tasks(assignment.person_id),
            "trips": self._boy_trips(assignment.person_id),
        }

    @staticmethod
    def _season_table(
        recs: list, session_dates: set[date] | None = None
    ) -> dict:
        """Every Friday since season start -> present/absent.

        When ``session_dates`` is provided, only those Fridays are treated as
        completed sessions (missing record = absent). Fridays before the first
        recorded session and with no records are omitted from the grid so the
        frontend can render them as "not taken yet".

        Without ``session_dates`` every Friday since season start is shown,
        and missing record = absent (legacy / single-boy view already correct).
        """
        season_start = _season_start()
        by_date = {r.date: r for r in recs}
        all_season_fridays = _fridays_between(season_start, _last_friday_passed())
        fridays = []
        for d in all_season_fridays:
            # ``id`` rides along so the file can offer the two writes a Friday
            # accepts: delete the row (he was not there after all) or create one
            # for a session that was taken without him.
            record = by_date.get(d)
            if session_dates is not None and d not in session_dates:
                # Not a completed session - show as "pending", not absent
                fridays.append(
                    {
                        "id": record.id if record else None,
                        "date": d.isoformat(),
                        "present": None,  # None = session not taken yet
                        "note": record.note if record else None,
                    }
                )
            else:
                fridays.append(
                    {
                        "id": record.id if record else None,
                        "date": d.isoformat(),
                        "present": record.present if record else False,
                        "note": record.note if record else None,
                    }
                )
        completed = [f for f in fridays if f["present"] is not None]
        present = sum(1 for f in completed if f["present"])
        total_completed = len(completed)
        return {
            "start": season_start.isoformat(),
            "present": present,
            "total": total_completed,
            "percent": _pct(present, total_completed),
            "fridays": fridays,
        }

    def _boy_tasks(self, person_id: int) -> list[dict]:
        """Competitions this boy recited, across every year and class."""
        assignment_ids = assignment_ids_for_person(
            self.db, person_id, role_names=("BOY",)
        )
        if not assignment_ids:
            return []
        rows = (
            self.db.query(TaskValue)
            .options(joinedload(TaskValue.task))
            .filter(TaskValue.boy_assignment_id.in_(assignment_ids))
            .order_by(TaskValue.action_date.desc(), TaskValue.id.desc())
            .all()
        )
        return [
            {
                "id": row.id,
                "task_id": row.task_id,
                "task_name": row.task.task_name if row.task else None,
                "date": _iso(row.action_date),
                "value": int(row.task.value) if row.task else 0,
                "received": bool(row.received),
            }
            for row in rows
        ]

    def _boy_trips(self, person_id: int) -> list[dict]:
        """Trips this boy attended (attend_flag), across every year."""
        assignment_ids = assignment_ids_for_person(
            self.db, person_id, role_names=("BOY",)
        )
        if not assignment_ids:
            return []
        rows = (
            self.db.query(TripAttendance)
            .options(joinedload(TripAttendance.trip))
            .filter(
                TripAttendance.boy_assignment_id.in_(assignment_ids),
                TripAttendance.attend_flag.is_(True),
            )
            .order_by(TripAttendance.id.desc())
            .all()
        )
        return [
            {
                "id": row.id,
                "trip_id": row.trip_id,
                "trip_name": row.trip.name if row.trip else None,
                "date": _iso(row.trip.created_at) if row.trip else None,
            }
            for row in rows
        ]

    def _boy_followups(self, person_id: int) -> list[dict]:
        """Follow-up log for one boy (all his BOY assignments), newest first.

        Every servant's rows are in here, not only the reader's - this is the
        boy's own history - and ``teacher_name`` says who wrote each line. A boy
        login gets the date and the kind, never which servant came to his house.
        """
        assignment_ids = assignment_ids_for_person(
            self.db, person_id, role_names=("BOY",)
        )
        if not assignment_ids:
            return []
        recs = (
            self.db.query(FollowUp)
            .filter(FollowUp.boy_assignment_id.in_(assignment_ids))
            .order_by(FollowUp.action_date.desc(), FollowUp.id.desc())
            .all()
        )
        annotate_follow_ups(self.db, recs)
        tell_who = not is_only_boy(self.user)

        def servant_name(record: FollowUp) -> str | None:
            teacher = record.teacher_assignment
            if not tell_who or teacher is None or teacher.person is None:
                return None
            return teacher.person.full_name

        return [
            {
                "id": r.id,
                "action_date": _iso(r.action_date),
                "teacher_id": r.teacher_assignment_id,
                "teacher_name": servant_name(r),
                "status": r.status.value,
                "note": r.note,
            }
            for r in recs
        ]