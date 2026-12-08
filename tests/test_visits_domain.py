import os
import unittest
from datetime import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import HTTPException
from pydantic import ValidationError

from app.features.visits.schemas import VisitCreate, VisitOut, VisitRequestCreate
from app.features.visits.services import VisitService

# ``my_father_assignment`` joins UserAssignment with its configured
# relationships, so every mapped model has to be registered before a query is
# built (the app imports these through its routes).
import app.core.app  # noqa: E402,F401
from app.core.data.common import is_assistant, my_father_assignment
from app.models.enums import RoleEnum


class VisitDomainTests(unittest.TestCase):
    def test_adjacent_appointments_do_not_overlap(self):
        self.assertFalse(
            VisitService._overlaps(time(16, 0), time(16, 25), time(16, 25), time(16, 50))
        )
        self.assertTrue(
            VisitService._overlaps(time(16, 0), time(16, 26), time(16, 25), time(16, 50))
        )

    def test_booking_duration_ends_at_expected_time(self):
        self.assertEqual(
            VisitService._time_end(time(16, 0), 25),
            time(16, 25),
        )

    def test_booking_duration_cannot_roll_into_next_day(self):
        with self.assertRaises(HTTPException) as raised:
            VisitService._time_end(time(23, 50), 20)
        self.assertEqual(raised.exception.status_code, 422)

    def test_request_duration_is_limited_to_five_through_thirty_minutes(self):
        with self.assertRaises(ValidationError):
            VisitRequestCreate(
                father_id=1,
                person_id=2,
                visit_date="2026-12-10",
                visit_time="16:00",
                minutes=31,
            )

    def test_next_visit_cannot_precede_recorded_visit(self):
        with self.assertRaises(ValidationError):
            VisitCreate(
                person_id=2,
                visit_date="2026-12-10",
                next_visit_date="2026-12-09",
            )

    def test_non_author_visit_shape_omits_note(self):
        service = VisitService(None, SimpleNamespace(id=1))
        visit = SimpleNamespace(
            id=3,
            father_assignment_id=4,
            # The ORM relationship is `Visit.father` (the assignment row).
            father=SimpleNamespace(person=SimpleNamespace(full_name="Abouna")),
            person_id=5,
            person=SimpleNamespace(full_name="Person"),
            visit_date="2026-12-10",
            next_visit_date=None,
            request_id=None,
            note="private",
        )
        self.assertNotIn("note", service._visit_out(visit, include_note=False))
        self.assertEqual(service._visit_out(visit, include_note=True)["note"], "private")
        self.assertNotIn("note", VisitOut.model_fields)

    def test_only_the_recording_father_can_receive_note(self):
        visit = SimpleNamespace(father_assignment_id=4)
        father = SimpleNamespace(
            id=3, person_id=1, church_id=2, role=RoleEnum.ABONA
        )
        assistant = SimpleNamespace(
            id=2, person_id=1, church_id=2, role=RoleEnum.ASSISTANT
        )
        person = SimpleNamespace(
            id=4, person_id=5, church_id=2, role=RoleEnum.USER
        )
        super_admin = SimpleNamespace(
            id=5,
            person_id=None,
            church_id=None,
            selected_church_id=2,
            role=RoleEnum.SUPER_ADMIN,
        )
        with patch(
            "app.features.visits.services.base.my_father_assignment",
            return_value=SimpleNamespace(id=4),
        ):
            self.assertTrue(VisitService(None, father)._may_view_note(visit))
        with patch(
            "app.features.visits.services.base.my_father_assignment",
            return_value=None,
        ):
            self.assertFalse(VisitService(None, person)._may_view_note(visit))
            self.assertFalse(VisitService(None, assistant)._may_view_note(visit))
        self.assertFalse(VisitService(None, super_admin)._may_view_note(visit))

    def test_visit_privileges_follow_active_assignments_not_account_role(self):
        user = SimpleNamespace(
            id=1,
            person_id=4,
            church_id=2,
            role=RoleEnum.TEACHER,
        )
        query = MagicMock()
        query.options.return_value = query
        query.join.return_value = query
        query.filter.return_value = query
        query.order_by.return_value = query
        assignment = SimpleNamespace(id=9)
        query.first.return_value = assignment
        # ``my_father_assignment`` now reads through ``user_active_assignments``.
        query.all.return_value = [assignment]
        db = SimpleNamespace(query=lambda model: query)
        self.assertIs(my_father_assignment(db, user), assignment)
        self.assertTrue(is_assistant(db, user, 2))


if __name__ == "__main__":
    unittest.main()
