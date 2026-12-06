"""Add core identity, role, assignment, team, and trip_assigns schema.

Revision ID: 0001
Revises:
Create Date: 2026-12-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Composite unique keys on existing anchor tables so child tables can
    # enforce same-church integrity with composite foreign keys.
    op.create_unique_constraint("uq_classes_id_church", "school_classes", ["id", "church_id"])
    op.create_unique_constraint("uq_tasks_id_church", "tasks", ["id", "church_id"])
    op.create_unique_constraint("uq_trips_id_church", "trips", ["id", "church_id"])

    # 1. persons
    gender_enum = postgresql.ENUM("m", "f", name="gender_enum", create_type=False)
    father_enum = postgresql.ENUM(
        "ابونا كيرلس روماني",
        "ابونا ارسانيوس عزت",
        "ابونا فام عبدالمسيح",
        name="father_enum",
        create_type=False,
    )
    op.create_table(
        "persons",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "church_id",
            sa.Integer(),
            sa.ForeignKey("churches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("gender", gender_enum, nullable=True),
        sa.Column("birth_date", sa.Date(), nullable=True),
        sa.Column("phone", sa.String(length=50), nullable=True),
        sa.Column("phone_2", sa.String(length=50), nullable=True),
        sa.Column("zone", sa.String(length=255), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("father_name", father_enum, nullable=True),
        sa.Column("national_id", sa.String(length=20), nullable=True),
        sa.Column("skills", postgresql.ARRAY(sa.String(length=50)), nullable=True),
        sa.Column("last_visit_date", sa.Date(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "issue_flag",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("phone", name="uq_persons_phone"),
        sa.UniqueConstraint("id", "church_id", name="uq_persons_id_church"),
    )
    op.create_index("ix_persons_id", "persons", ["id"])
    op.create_index("ix_persons_church_id", "persons", ["church_id"])
    op.create_index("ix_persons_full_name", "persons", ["full_name"])
    op.create_index("ix_persons_phone", "persons", ["phone"])
    op.create_index("ix_persons_last_visit_date", "persons", ["last_visit_date"])
    op.create_index("ix_persons_issue_flag", "persons", ["issue_flag"])

    # 2. roles
    op.create_table(
        "roles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=50), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=True),
    )
    op.create_index("ix_roles_id", "roles", ["id"])
    op.execute(
        """
        INSERT INTO roles (id, name, description) VALUES
            (1, 'BOY', 'Boy / student member in a class'),
            (2, 'TEACHER', 'Servant / teacher in a class'),
            (3, 'ADMIN', 'Class amin'),
            (4, 'GENERAL_ADMIN', 'Stage amin over assigned classes'),
            (5, 'ABONA', 'Church amin (all classes in one church)'),
            (6, 'ASSEST', 'Assistant / helper role');
        SELECT setval(pg_get_serial_sequence('roles', 'id'), 6);
        """
    )

    # 3. user_assigns (church_id, role_id, person_id, is_active all NOT NULL)
    op.create_table(
        "user_assigns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "church_id",
            sa.Integer(),
            sa.ForeignKey("churches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("person_id", sa.Integer(), nullable=False),
        sa.Column(
            "role_id",
            sa.Integer(),
            sa.ForeignKey("roles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("class_id", sa.Integer(), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["person_id", "church_id"],
            ["persons.id", "persons.church_id"],
            name="fk_user_assigns_person_church",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_user_assigns_class_church",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("id", "church_id", name="uq_user_assigns_id_church"),
    )
    op.create_index("ix_user_assigns_id", "user_assigns", ["id"])
    op.create_index("ix_assigns_person", "user_assigns", ["person_id"])
    op.create_index("ix_assigns_class", "user_assigns", ["class_id"])
    op.create_index("ix_assigns_church", "user_assigns", ["church_id"])
    op.create_index("ix_assigns_role", "user_assigns", ["role_id"])
    op.execute(
        """
        CREATE UNIQUE INDEX uq_user_assigns_person_role_class
        ON user_assigns (person_id, role_id, church_id, COALESCE(class_id, 0))
        """
    )

    # 4. teams and team_assignments
    op.create_table(
        "teams",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "church_id",
            sa.Integer(),
            sa.ForeignKey("churches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("class_id", sa.Integer(), nullable=False),
        sa.Column("team_name", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_teams_class_church",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "church_id",
            "class_id",
            "team_name",
            name="uq_teams_church_id_class_id_team_name",
        ),
        sa.UniqueConstraint("id", "church_id", name="uq_teams_id_church"),
    )
    op.create_index("ix_teams_id", "teams", ["id"])
    op.create_index("ix_teams_church_id", "teams", ["church_id"])
    op.create_index("ix_teams_class_id", "teams", ["class_id"])
    op.create_index("ix_teams_team_name", "teams", ["team_name"])
    op.create_index("ix_teams_church_id_class_id", "teams", ["church_id", "class_id"])

    op.create_table(
        "team_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "church_id",
            sa.Integer(),
            sa.ForeignKey("churches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["team_id", "church_id"],
            ["teams.id", "teams.church_id"],
            name="fk_team_assignments_team_church",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_team_assignments_assignment_church",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "team_id", "assignment_id", name="uq_team_assignments_team_assignment"
        ),
    )
    op.create_index("ix_team_assignments_id", "team_assignments", ["id"])
    op.create_index(
        "ix_team_assignments_church_id", "team_assignments", ["church_id"]
    )
    op.create_index(
        "ix_team_assignments_assignment_id", "team_assignments", ["assignment_id"]
    )

    # 5. trip_assigns
    op.create_table(
        "trip_assigns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "church_id",
            sa.Integer(),
            sa.ForeignKey("churches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("trip_id", sa.Integer(), nullable=False),
        sa.Column("class_id", sa.Integer(), nullable=False),
        sa.Column("target_type", sa.String(length=20), nullable=False),
        sa.CheckConstraint(
            "target_type IN ('boy', 'teacher')",
            name="ck_trip_assigns_target_type",
        ),
        sa.ForeignKeyConstraint(
            ["trip_id", "church_id"],
            ["trips.id", "trips.church_id"],
            name="fk_trip_assigns_trip_church",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_trip_assigns_class_church",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "trip_id",
            "class_id",
            "target_type",
            name="uq_trip_assigns_trip_class_target",
        ),
    )
    op.create_index("ix_trip_assigns_id", "trip_assigns", ["id"])
    op.create_index("ix_trip_assigns_church_id", "trip_assigns", ["church_id"])
    op.create_index("ix_trip_assigns_trip_id", "trip_assigns", ["trip_id"])
    op.create_index("ix_trip_assigns_class", "trip_assigns", ["class_id"])

    # 6. Nullable transition columns on existing tables
    op.add_column("users", sa.Column("person_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_users_person",
        "users",
        "persons",
        ["person_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_users_person_id ON users(person_id) "
        "WHERE person_id IS NOT NULL"
    )

    op.add_column(
        "attends", sa.Column("user_assignment_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "fk_attends_user_assignment_church",
        "attends",
        "user_assigns",
        ["user_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_attends_user_assignment_id", "attends", ["user_assignment_id"]
    )

    op.add_column(
        "follow_ups", sa.Column("boy_assignment_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "follow_ups", sa.Column("teacher_assignment_id", sa.Integer(), nullable=True)
    )
    op.alter_column("follow_ups", "class_id", nullable=True)
    op.create_foreign_key(
        "fk_follow_ups_boy_assignment_church",
        "follow_ups",
        "user_assigns",
        ["boy_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_follow_ups_teacher_assignment_church",
        "follow_ups",
        "user_assigns",
        ["teacher_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_follow_ups_boy_assignment_id_action_date",
        "follow_ups",
        ["boy_assignment_id", "action_date"],
    )
    op.create_index(
        "ix_follow_ups_teacher_assignment_id_action_date",
        "follow_ups",
        ["teacher_assignment_id", "action_date"],
    )

    op.add_column(
        "groups", sa.Column("teacher_assignment_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "groups", sa.Column("boy_assignment_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "fk_groups_teacher_assignment_church",
        "groups",
        "user_assigns",
        ["teacher_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_groups_boy_assignment_church",
        "groups",
        "user_assigns",
        ["boy_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_groups_boy_assignment", "groups", ["boy_assignment_id"])
    op.create_index(
        "ix_groups_teacher_assignment", "groups", ["teacher_assignment_id"]
    )

    op.add_column(
        "task_values", sa.Column("boy_assignment_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "fk_task_values_boy_assignment_church",
        "task_values",
        "user_assigns",
        ["boy_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_task_values_boy_assignment", "task_values", ["boy_assignment_id"]
    )

    op.add_column(
        "teacher_checks",
        sa.Column("teacher_assignment_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_teacher_checks_assignment_church",
        "teacher_checks",
        "user_assigns",
        ["teacher_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_teacher_checks_assignment", "teacher_checks", ["teacher_assignment_id"]
    )

    op.add_column(
        "subscriptions", sa.Column("boy_assignment_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "subscriptions",
        sa.Column("teacher_assignment_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_subscriptions_boy_assignment_church",
        "subscriptions",
        "user_assigns",
        ["boy_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_subscriptions_teacher_assignment_church",
        "subscriptions",
        "user_assigns",
        ["teacher_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_subscriptions_boy_assignment", "subscriptions", ["boy_assignment_id"]
    )
    op.create_index(
        "ix_subscriptions_teacher_assignment",
        "subscriptions",
        ["teacher_assignment_id"],
    )

    op.add_column(
        "trip_attendances",
        sa.Column("boy_assignment_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "trip_attendances",
        sa.Column("teacher_assignment_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_trip_attendances_boy_assignment_church",
        "trip_attendances",
        "user_assigns",
        ["boy_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_trip_attendances_teacher_assignment_church",
        "trip_attendances",
        "user_assigns",
        ["teacher_assignment_id", "church_id"],
        ["id", "church_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_trip_attendances_boy_assignment",
        "trip_attendances",
        ["boy_assignment_id"],
    )
    op.create_index(
        "ix_trip_attendances_teacher_assignment",
        "trip_attendances",
        ["teacher_assignment_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_trip_attendances_teacher_assignment", "trip_attendances")
    op.drop_index("ix_trip_attendances_boy_assignment", "trip_attendances")
    op.drop_constraint(
        "fk_trip_attendances_teacher_assignment_church",
        "trip_attendances",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_trip_attendances_boy_assignment_church",
        "trip_attendances",
        type_="foreignkey",
    )
    op.drop_column("trip_attendances", "teacher_assignment_id")
    op.drop_column("trip_attendances", "boy_assignment_id")

    op.drop_index("ix_subscriptions_teacher_assignment", "subscriptions")
    op.drop_index("ix_subscriptions_boy_assignment", "subscriptions")
    op.drop_constraint(
        "fk_subscriptions_teacher_assignment_church",
        "subscriptions",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_subscriptions_boy_assignment_church",
        "subscriptions",
        type_="foreignkey",
    )
    op.drop_column("subscriptions", "teacher_assignment_id")
    op.drop_column("subscriptions", "boy_assignment_id")

    op.drop_index("ix_teacher_checks_assignment", "teacher_checks")
    op.drop_constraint(
        "fk_teacher_checks_assignment_church", "teacher_checks", type_="foreignkey"
    )
    op.drop_column("teacher_checks", "teacher_assignment_id")

    op.drop_index("ix_task_values_boy_assignment", "task_values")
    op.drop_constraint(
        "fk_task_values_boy_assignment_church", "task_values", type_="foreignkey"
    )
    op.drop_column("task_values", "boy_assignment_id")

    op.drop_index("ix_groups_teacher_assignment", "groups")
    op.drop_index("ix_groups_boy_assignment", "groups")
    op.drop_constraint(
        "fk_groups_boy_assignment_church", "groups", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_groups_teacher_assignment_church", "groups", type_="foreignkey"
    )
    op.drop_column("groups", "boy_assignment_id")
    op.drop_column("groups", "teacher_assignment_id")

    op.drop_index("ix_follow_ups_teacher_assignment_id_action_date", "follow_ups")
    op.drop_index("ix_follow_ups_boy_assignment_id_action_date", "follow_ups")
    op.drop_constraint(
        "fk_follow_ups_teacher_assignment_church", "follow_ups", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_follow_ups_boy_assignment_church", "follow_ups", type_="foreignkey"
    )
    op.alter_column("follow_ups", "class_id", nullable=False)
    op.drop_column("follow_ups", "teacher_assignment_id")
    op.drop_column("follow_ups", "boy_assignment_id")

    op.drop_index("ix_attends_user_assignment_id", "attends")
    op.drop_constraint(
        "fk_attends_user_assignment_church", "attends", type_="foreignkey"
    )
    op.drop_column("attends", "user_assignment_id")

    op.execute("DROP INDEX IF EXISTS uq_users_person_id")
    op.drop_constraint("fk_users_person", "users", type_="foreignkey")
    op.drop_column("users", "person_id")

    op.drop_table("trip_assigns")
    op.drop_table("team_assignments")
    op.drop_table("teams")
    op.execute("DROP INDEX IF EXISTS uq_user_assigns_person_role_class")
    op.drop_table("user_assigns")
    op.drop_table("roles")
    op.drop_table("persons")

    op.drop_constraint("uq_trips_id_church", "trips", type_="unique")
    op.drop_constraint("uq_tasks_id_church", "tasks", type_="unique")
    op.drop_constraint("uq_classes_id_church", "school_classes", type_="unique")
