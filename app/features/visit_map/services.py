"""The home-visit map: houses, contact shortcuts, and a walk route.

The server owns the permissions and the maths; the map library in the frontend
only draws ``polyline`` and puts markers on ``houses``. A house's pin is
``persons.latitude`` / ``persons.longitude``.

Every id exposed here (``boy_id``, ``teacher_id``, ``person_id`` on a house) is a
``user_assigns.id``: BOY assignments for boys, servant assignments for servants.
A visit to a servant is a ``follow_ups`` row whose ``boy_assignment_id`` is the
servant's assignment.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Query

from app.core.data.base import BaseService
from app.core.data.common import (
    STAFF,
    STAFF_ASSIGNMENT_ROLES,
    assignment_rows,
    ensure_my_class,
    ensure_teacher_access,
    group_boy_ids_for_teacher,
    has_role,
    is_manager,
    is_only_boy,
    my_class_ids,
    resolve_actor_assignment,
    resolve_assignment,
    scope_boys,
    scope_teachers,
    scoped_team,
)
from app.core.geo import haversine_m, nearest_neighbour, walk_minutes
from app.features.follow_up.models.follow_up import FollowUp
from app.features.group.models.group import Group
from app.features.location.schemas.location import (
    FOLLOW_UP_STATUS_OPTIONS,
    FollowUpPrefill,
    MapHouse,
    MapLeg,
    MapOrigin,
    MapPersonTypeEnum,
    MapRouteResponse,
    MapScopeEnum,
    MapSummary,
)
from app.features.person.models.person import Person
from app.features.school_class.models.school_class import SchoolClass
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import FollowEnum

SCOPE_LABELS = {
    MapScopeEnum.GROUP: "مجموعتي فقط",
    MapScopeEnum.CLASS: "الفصل كله",
    MapScopeEnum.ALL: "كل الفصول المسموحة",
}


def _digits(phone: str) -> str:
    """Turn ``0101...`` / ``+20 101...`` into ``20101...`` for deep links."""
    value = "".join(char for char in phone if char.isdigit())
    if value.startswith("00"):
        return value[2:]
    if value.startswith("0"):
        return "20" + value[1:]
    return value


class VisitMapService(BaseService):
    """read : the same boy scopes as the rest of the app (a boy: his own house)"""

    def route(
        self,
        *,
        latitude: float | None = None,
        longitude: float | None = None,
        scope: MapScopeEnum = MapScopeEnum.CLASS,
        teacher_id: int | None = None,
        class_id: int | None = None,
        team_id: int | None = None,
        name: str | None = None,
        zone: str | None = None,
        address: str | None = None,
        person_type: MapPersonTypeEnum = MapPersonTypeEnum.BOYS,
    ) -> MapRouteResponse:
        self._can_follow_up = has_role(self.user, *STAFF)
        self._actor_cache: dict[tuple[int, int | None], int | None] = {}

        team = scoped_team(self.db, self.user, team_id)
        if person_type == MapPersonTypeEnum.TEACHERS:
            if not is_manager(self.user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only an amin can map servant visits.",
                )
            rows = (
                self._teachers_query(
                    teacher_id,
                    class_id,
                    name,
                    zone,
                    address,
                    team.teacher_assignment_ids if team is not None else None,
                )
                .order_by(Person.full_name)
                .all()
            )
            stats, visited_today = self._follow_up_stats([a.id for a in rows])
            classes = self._class_names(rows)
            houses = [
                self._teacher_house(a, stats.get(a.id, {}), classes) for a in rows
            ]
        else:
            rows = (
                self._boys_query(
                    scope,
                    teacher_id,
                    class_id,
                    name,
                    zone,
                    address,
                    team.boy_assignment_ids if team is not None else None,
                )
                .order_by(Person.full_name)
                .all()
            )
            ids = [a.id for a in rows]
            stats, visited_today = self._follow_up_stats(ids)
            classes = self._class_names(rows)
            group_teachers = self._group_teachers(ids)
            houses = [
                self._house(a, stats.get(a.id, {}), teacher_id, classes, group_teachers)
                for a in rows
            ]

        located = [house for house in houses if house.has_coordinates]
        unlocated = [house for house in houses if not house.has_coordinates]

        origin, legs, ordered, polyline = self._route_points(
            latitude, longitude, located, person_type
        )

        located_count = len(located)
        summary = MapSummary(
            total_boys=len(houses) if person_type == MapPersonTypeEnum.BOYS else 0,
            total_people=len(houses),
            located=located_count,
            unlocated=len(unlocated),
            visited_today=visited_today,
            coverage_percent=round(100 * located_count / len(houses), 1) if houses else 0.0,
        )
        total_m = sum(leg.distance_m for leg in legs)

        return MapRouteResponse(
            scope=scope,
            scope_label=SCOPE_LABELS[scope],
            person_type=person_type,
            teacher_id=teacher_id or self._my_assignment_id(),
            class_ids=my_class_ids(self.db, self.user),
            origin=origin,
            houses=ordered,
            unlocated=unlocated,
            legs=legs,
            polyline=polyline,
            ordered_boy_ids=[h.boy_id for h in ordered if h.boy_id is not None],
            ordered_person_ids=[h.person_id for h in ordered if h.person_id is not None],
            total_distance_m=total_m,
            total_distance_km=round(total_m / 1000, 2),
            total_walk_minutes=sum(leg.walk_minutes for leg in legs),
            summary=summary,
            follow_up_status_options=FOLLOW_UP_STATUS_OPTIONS,
            generated_at=datetime.now(timezone.utc),
        )

    # ------------------------------------------------------------ actor helpers
    def _actor(self, church_id: int, class_id: int | None, required: bool = False):
        return resolve_actor_assignment(
            self.db,
            self.user,
            church_id=church_id,
            class_id=class_id,
            allowed_roles=STAFF_ASSIGNMENT_ROLES,
            required=required,
        )

    def _my_assignment_id(self) -> int | None:
        if self.user.church_id is None:
            return None
        actor = self._actor(self.user.church_id, None)
        return actor.id if actor is not None else None

    def _actor_id_for(self, assignment: UserAssignment) -> int | None:
        """The caller's own servant assignment for this house's church/class (cached)."""
        key = (assignment.church_id, assignment.class_id)
        if key not in self._actor_cache:
            actor = self._actor(*key)
            self._actor_cache[key] = actor.id if actor is not None else None
        return self._actor_cache[key]

    def _group_teacher(self, teacher_id: int | None) -> UserAssignment:
        """The servant assignment whose follow-up group scope=group shows."""
        if teacher_id is None:
            actor = (
                self._actor(self.user.church_id, None, required=True)
                if self.user.church_id is not None
                else None
            )
            if actor is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "No group is linked to this account. A servant log-in, "
                        "or the teacher_id query parameter, is required for scope=group."
                    ),
                )
            return actor
        assignment = resolve_assignment(
            self.db,
            teacher_id,
            allowed_roles=STAFF_ASSIGNMENT_ROLES,
            label="Servant",
        )
        ensure_teacher_access(self.db, self.user, assignment)
        return assignment

    # -------------------------------------------------------------- queries
    @staticmethod
    def _like(value: str) -> str:
        """Escape user-supplied LIKE metacharacters while keeping substring search."""
        escaped = value.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        return f"%{escaped}%"

    def _filter_people(self, query: Query, class_id, name, zone, address) -> Query:
        """Shared class / name / zone / address filters (query must join ``Person``)."""
        if class_id is not None:
            ensure_my_class(self.db, self.user, class_id)
            query = query.filter(UserAssignment.class_id == class_id)
        if name and name.strip():
            query = query.filter(
                Person.full_name.ilike(self._like(name.strip()), escape="!")
            )
        if zone and zone.strip():
            pattern = self._like(zone.strip())
            query = query.filter(
                or_(
                    Person.zone.ilike(pattern, escape="!"),
                    Person.address.ilike(pattern, escape="!"),
                )
            )
        if address and address.strip():
            query = query.filter(
                Person.address.ilike(self._like(address.strip()), escape="!")
            )
        return query

    def _teachers_query(
        self, teacher_id, class_id, name, zone, address, team_assignment_ids=None
    ) -> Query:
        query = scope_teachers(self.db, self.db.query(UserAssignment), self.user)
        query = query.join(Person, UserAssignment.person_id == Person.id)
        if teacher_id is not None:
            query = query.filter(UserAssignment.id == teacher_id)
        query = self._filter_people(query, class_id, name, zone, address)
        if team_assignment_ids is not None:
            query = query.filter(UserAssignment.id.in_(team_assignment_ids or [-1]))
        return query

    def _boys_query(
        self, scope, teacher_id, class_id, name, zone, address, team_assignment_ids=None
    ) -> Query:
        """BOY assignments in scope; scope-out never leaks another class's house."""
        query = scope_boys(self.db, self.db.query(UserAssignment), self.user)
        if scope == MapScopeEnum.GROUP and not is_only_boy(self.user):
            group_teacher = self._group_teacher(teacher_id)
            boy_ids = group_boy_ids_for_teacher(self.db, group_teacher.id)
            query = query.filter(UserAssignment.id.in_(list(boy_ids) or [-1]))
        query = query.join(Person, UserAssignment.person_id == Person.id)
        query = self._filter_people(query, class_id, name, zone, address)
        if team_assignment_ids is not None:
            query = query.filter(UserAssignment.id.in_(team_assignment_ids or [-1]))
        return query

    def _class_names(self, rows: list[UserAssignment]) -> dict[int, str]:
        ids = {a.class_id for a in rows if a.class_id is not None}
        if not ids:
            return {}
        return {
            cid: cname
            for cid, cname in self.db.query(SchoolClass.id, SchoolClass.name).filter(
                SchoolClass.id.in_(ids)
            )
        }

    def _group_teachers(self, boy_ids: list[int]) -> dict[int, tuple[int, str | None]]:
        """``boy_assignment_id -> (teacher_assignment_id, teacher_name)``."""
        if not boy_ids:
            return {}
        pairs = (
            self.db.query(Group.boy_assignment_id, Group.teacher_assignment_id)
            .filter(Group.boy_assignment_id.in_(boy_ids))
            .all()
        )
        teachers = assignment_rows(self.db, [t for _, t in pairs])
        out: dict[int, tuple[int, str | None]] = {}
        for boy_a, teacher_a in pairs:
            row = teachers.get(teacher_a)
            out[boy_a] = (
                teacher_a,
                row.person.full_name if row is not None and row.person else None,
            )
        return out

    def _follow_up_stats(self, assignment_ids: list[int]) -> tuple[dict[int, dict], int]:
        """Follow-ups whose subject (``boy_assignment_id``) is one of these assignments;
        covers boys and servants alike."""
        if not assignment_ids:
            return {}, 0
        rows = (
            self.db.query(FollowUp)
            .filter(FollowUp.boy_assignment_id.in_(assignment_ids))
            .order_by(FollowUp.action_date.desc(), FollowUp.id.desc())
            .all()
        )
        stats: dict[int, dict] = {}
        visited_today = 0
        today = date.today()
        for row in rows:
            item = stats.setdefault(
                row.boy_assignment_id, {"date": None, "status": None, "count": 0}
            )
            if item["date"] is None:
                item["date"], item["status"] = row.action_date, row.status
            item["count"] += 1
            if row.action_date == today and row.status == FollowEnum.VISIT:
                visited_today += 1
        return stats, visited_today

    # ---------------------------------------------------------------- houses
    def _house(self, assignment, stat, teacher_id, classes, group_teachers) -> MapHouse:
        person = assignment.person
        phones = [value for value in (person.phone, person.phone_2) if value]
        number = _digits(phones[0]) if phones else ""
        group_teacher_id, group_teacher_name = group_teachers.get(
            assignment.id, (None, None)
        )

        prefill_teacher = (
            teacher_id
            or (self._actor_id_for(assignment) if self._can_follow_up else None)
            or group_teacher_id
        )
        prefill = FollowUpPrefill(
            teacher_id=prefill_teacher,
            boy_id=assignment.id,
            status=FollowEnum.VISIT,
            action_date=date.today(),
        )

        return MapHouse(
            person_type=MapPersonTypeEnum.BOYS,
            person_id=assignment.id,
            person_name=person.full_name,
            boy_id=assignment.id,
            boy_name=person.full_name,
            gender=person.gender,
            class_id=assignment.class_id,
            class_name=classes.get(assignment.class_id, ""),
            teacher_id=group_teacher_id,
            teacher_name=group_teacher_name,
            latitude=person.latitude,
            longitude=person.longitude,
            has_coordinates=person.latitude is not None and person.longitude is not None,
            zone=person.zone,
            address=person.address,
            phone=person.phone,
            phone_2=person.phone_2,
            whatsapp_url=f"https://wa.me/{number}" if number else None,
            call_url=f"tel:+{number}" if number else None,
            last_follow_up_date=stat.get("date"),
            last_follow_up_status=stat.get("status"),
            follow_up_count=stat.get("count", 0),
            prefill=prefill,
            can_record_location=True,
            can_follow_up=self._can_follow_up,
        )

    def _teacher_house(self, assignment, stat, classes) -> MapHouse:
        person = assignment.person
        phones = [value for value in (person.phone, person.phone_2) if value]
        number = _digits(phones[0]) if phones else ""
        return MapHouse(
            person_type=MapPersonTypeEnum.TEACHERS,
            person_id=assignment.id,
            person_name=person.full_name,
            teacher_id=assignment.id,
            teacher_name=person.full_name,
            class_id=assignment.class_id,
            class_name=classes.get(assignment.class_id, ""),
            latitude=person.latitude,
            longitude=person.longitude,
            has_coordinates=person.latitude is not None and person.longitude is not None,
            zone=person.zone,
            address=person.address,
            phone=person.phone,
            phone_2=person.phone_2,
            whatsapp_url=f"https://wa.me/{number}" if number else None,
            call_url=f"tel:+{number}" if number else None,
            last_follow_up_date=stat.get("date"),
            last_follow_up_status=stat.get("status"),
            follow_up_count=stat.get("count", 0),
            can_record_location=True,
            can_follow_up=True,
        )

    # ----------------------------------------------------------------- route
    def _route_points(self, latitude, longitude, located, person_type):
        """Order the houses nearest-first and build the drawable line."""
        points = [
            (house.person_id, house.latitude, house.longitude) for house in located
        ]
        if latitude is None or longitude is None:
            if not points:
                return None, [], [], []
            start = (points[0][1], points[0][2])
            origin = MapOrigin(
                latitude=start[0], longitude=start[1], source="first_house"
            )
        else:
            start = (latitude, longitude)
            origin = MapOrigin(latitude=latitude, longitude=longitude, source="client")

        ordered_points = nearest_neighbour(start, points)
        by_id = {house.person_id: house for house in located}
        ordered = [by_id[pid] for pid, _, _ in ordered_points]

        legs = []
        previous = start
        previous_id = None
        for order, (pid, lat, lng) in enumerate(ordered_points, 1):
            distance = haversine_m(previous, (lat, lng))
            legs.append(
                MapLeg(
                    order=order,
                    from_boy_id=(
                        previous_id if person_type == MapPersonTypeEnum.BOYS else None
                    ),
                    from_person_id=previous_id,
                    from_latitude=previous[0],
                    from_longitude=previous[1],
                    to_boy_id=(pid if person_type == MapPersonTypeEnum.BOYS else None),
                    to_person_id=pid,
                    to_latitude=lat,
                    to_longitude=lng,
                    distance_m=round(distance),
                    distance_km=round(distance / 1000, 3),
                    walk_minutes=walk_minutes(distance),
                )
            )
            previous, previous_id = (lat, lng), pid

        polyline = [[start[0], start[1]]] + [[lat, lng] for _, lat, lng in ordered_points]
        return origin, legs, ordered, polyline