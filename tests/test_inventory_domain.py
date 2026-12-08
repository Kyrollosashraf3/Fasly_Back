import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import HTTPException
from pydantic import ValidationError

from app.main import app as _app
from app.features.inventory.services import InventoryService
from app.features.inventory.schemas.inventory import InventoryItemCreate
from app.models.enums import InvMovementType, InvRequestStatus, RoleEnum


class InventoryDomainTests(unittest.TestCase):
    def setUp(self):
        self.ledger = []
        self.service = InventoryService(
            SimpleNamespace(add=self.ledger.append),
            SimpleNamespace(id=10),
        )
        self.item = SimpleNamespace(
            id=3, church_id=2, name="سبورة", qty_on_hand=0
        )

    def test_request_is_completed_after_all_approved_units_are_issued(self):
        request = SimpleNamespace(
            status=InvRequestStatus.APPROVED,
            lines=[
                SimpleNamespace(qty_approved=12, qty_issued=12),
                SimpleNamespace(qty_approved=0, qty_issued=0),
            ],
        )

        InventoryService._complete_request_if_issued(request)

        self.assertEqual(request.status, InvRequestStatus.COMPLETED)

    def test_approval_returns_shortage_when_two_requests_compete_for_five_units(self):
        item = SimpleNamespace(id=1, name="قلم", qty_on_hand=5)

        shortages = InventoryService._availability_shortages(
            {1: item}, {1: 3}, {1: 3}
        )

        self.assertEqual(
            shortages,
            [
                {
                    "item_id": 1,
                    "item_name": "قلم",
                    "available": 2,
                    "requested_to_approve": 3,
                }
            ],
        )
        self.assertEqual(
            InventoryService._availability_shortages({1: item}, {1: 3}, {1: 2}),
            [],
        )

    def test_ledger_reverses_voided_issue_and_preserves_balance(self):
        self.service._apply_movement(self.item, InvMovementType.IN, 10)
        self.service._apply_movement(self.item, InvMovementType.OUT, -2)
        self.assertEqual(self.item.qty_on_hand, 8)

        self.service._apply_movement(self.item, InvMovementType.IN, 2)

        self.assertEqual(self.item.qty_on_hand, 10)
        self.assertEqual(sum(movement.qty for movement in self.ledger), 10)

    def test_issue_cannot_be_voided_after_any_return_or_loss(self):
        returned_line = SimpleNamespace(qty_returned=1, qty_lost=0)

        with self.assertRaises(HTTPException) as raised:
            InventoryService._assert_issue_voidable([returned_line])

        self.assertEqual(raised.exception.status_code, 409)

    def test_movement_ledger_keeps_on_hand_equal_to_sum_after_each_change(self):
        changes = (
            (InvMovementType.IN, 100),
            (InvMovementType.OUT, -12),
            (InvMovementType.RETURN, 1),
            (InvMovementType.ADJUST, -2),
            (InvMovementType.WRITE_OFF, -1),
        )
        for movement_type, qty in changes:
            self.service._apply_movement(self.item, movement_type, qty)
            self.assertEqual(
                self.item.qty_on_hand,
                sum(movement.qty for movement in self.ledger),
            )

    def test_movement_refuses_negative_stock(self):
        with self.assertRaises(HTTPException) as raised:
            self.service._apply_movement(self.item, InvMovementType.OUT, -1)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(self.item.qty_on_hand, 0)
        self.assertEqual(self.ledger, [])

    def test_item_rows_are_sorted_before_for_update_locking(self):
        events = []
        rows = [
            SimpleNamespace(id=3),
            SimpleNamespace(id=1),
        ]

        class FakeQuery:
            def filter(self, *args):
                return self

            def order_by(self, column):
                events.append("ordered")
                return self

            def with_for_update(self):
                events.append("locked")
                return self

            def all(self):
                return rows

        self.service.user = SimpleNamespace(
            id=10, church_id=2, role=RoleEnum.TEACHER
        )
        with patch(
            "app.features.inventory.services.scope_church",
            side_effect=lambda query, model, user: query,
        ):
            self.service.db = SimpleNamespace(query=lambda model: FakeQuery())
            found = self.service._lock_items([3, 1, 3])

        self.assertEqual(events, ["ordered", "locked"])
        self.assertEqual(set(found), {1, 3})

    def test_return_cannot_record_zero_units(self):
        from app.features.inventory.schemas.inventory import InventoryReturnLine

        with self.assertRaises(ValidationError):
            InventoryReturnLine(issue_line_id=1)

    def test_item_balance_cannot_be_set_in_create_payload(self):
        with self.assertRaises(ValidationError):
            InventoryItemCreate(name="كرة", qty_on_hand=20)


if __name__ == "__main__":
    unittest.main()
