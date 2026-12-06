"""Replace the legacy owner check with the person-based account check.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-06

The pre-assignment schema constrained ``users`` through ``teacher_id`` /
``boy_id`` (``ck_users_role_owner``).  A login is now identified by its
``person_id`` and ``user_assigns`` rows, so that legacy constraint rejects any
new account created from the person directory without a legacy row.

This migration only swaps the check constraint.  The ``users.teacher_id`` /
``users.boy_id`` columns stay in place for the transition.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


NEW_CHECK = (
    "(role = 'super_admin' AND church_id IS NULL)"
    " OR (role <> 'super_admin' AND church_id IS NOT NULL AND person_id IS NOT NULL)"
)
OLD_CHECK = (
    "((role = ANY (ARRAY['teacher'::role_enum, 'admin'::role_enum]))"
    " AND teacher_id IS NOT NULL AND boy_id IS NULL AND church_id IS NOT NULL)"
    " OR (role = 'user'::role_enum AND boy_id IS NOT NULL AND teacher_id IS NULL"
    " AND church_id IS NOT NULL)"
    " OR (role = 'general_admin'::role_enum AND teacher_id IS NOT NULL"
    " AND boy_id IS NULL AND church_id IS NOT NULL)"
    " OR (role = 'abona'::role_enum AND boy_id IS NULL AND church_id IS NOT NULL)"
    " OR (role = 'super_admin'::role_enum AND boy_id IS NULL)"
)


def _constraint_exists(conn, name: str) -> bool:
    return (
        conn.execute(
            sa.text(
                "SELECT 1 FROM pg_constraint "
                "WHERE conrelid = 'users'::regclass AND conname = :name"
            ),
            {"name": name},
        ).scalar()
        is not None
    )


def upgrade() -> None:
    conn = op.get_bind()

    # Fail before touching the constraint if existing rows do not satisfy the
    # new identity rule.
    bad = conn.execute(
        sa.text(
            "SELECT count(*) FROM users WHERE NOT ("
            "(role = 'super_admin' AND church_id IS NULL) OR "
            "(role <> 'super_admin' AND church_id IS NOT NULL AND person_id IS NOT NULL))"
        )
    ).scalar()
    if bad:
        raise RuntimeError(
            f"0003: {bad} users do not satisfy ck_users_role_person; "
            "fill person_id/church_id before upgrading"
        )

    if _constraint_exists(conn, "ck_users_role_owner"):
        op.drop_constraint("ck_users_role_owner", "users", type_="check")
    if _constraint_exists(conn, "ck_users_role_person"):
        op.drop_constraint("ck_users_role_person", "users", type_="check")
    op.create_check_constraint("ck_users_role_person", "users", NEW_CHECK)


def downgrade() -> None:
    conn = op.get_bind()
    if _constraint_exists(conn, "ck_users_role_person"):
        op.drop_constraint("ck_users_role_person", "users", type_="check")
    # Best effort: accounts created from the person directory may have no
    # legacy teacher_id/boy_id, so this can fail once such rows exist.
    op.create_check_constraint("ck_users_role_owner", "users", OLD_CHECK)
