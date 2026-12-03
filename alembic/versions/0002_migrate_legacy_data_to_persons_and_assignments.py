"""Migrate legacy boys, teachers, users, and historical records to persons and user_assigns.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # Temporary in-transaction mapping tables so we never rely on hardcoded
    # ID offsets (such as boy.id + 1000) or phone heuristics.
    conn.execute(
        sa.text(
            """
            CREATE TEMP TABLE _mig_teacher_person (
                teacher_id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL UNIQUE,
                church_id INTEGER NOT NULL
            ) ON COMMIT DROP;

            CREATE TEMP TABLE _mig_boy_person (
                boy_id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL UNIQUE,
                church_id INTEGER NOT NULL
            ) ON COMMIT DROP;
            """
        )
    )

    # 1. Migrate teachers -> persons
    conn.execute(
        sa.text(
            """
            WITH inserted AS (
                INSERT INTO persons (
                    church_id, full_name, gender, birth_date, phone, phone_2,
                    zone, address, latitude, longitude, father_name,
                    national_id, skills, last_visit_date, note, issue_flag,
                    created_at, updated_at
                )
                SELECT
                    t.church_id, t.teacher_name, NULL, t.birth_date, t.phone, t.phone_2,
                    t.zone, t.address, t.latitude, t.longitude, t.father_name,
                    NULL, t.skills, t.last_visit_date, t.note, FALSE,
                    t.created_at, t.updated_at
                FROM teachers t
                ORDER BY t.id
                RETURNING id, church_id, phone, full_name
            ),
            matched AS (
                SELECT t.id AS teacher_id, i.id AS person_id, t.church_id
                FROM teachers t
                JOIN inserted i
                  ON i.church_id = t.church_id
                 AND i.full_name = t.teacher_name
                 AND i.phone IS NOT DISTINCT FROM t.phone
            )
            INSERT INTO _mig_teacher_person (teacher_id, person_id, church_id)
            SELECT teacher_id, person_id, church_id FROM matched;
            """
        )
    )

    # 2. Migrate boys -> persons
    conn.execute(
        sa.text(
            """
            WITH inserted AS (
                INSERT INTO persons (
                    church_id, full_name, gender, birth_date, phone, phone_2,
                    zone, address, latitude, longitude, father_name,
                    national_id, skills, last_visit_date, note, issue_flag,
                    created_at, updated_at
                )
                SELECT
                    b.church_id, b.boy_name, b.gender, b.birth_date, b.phone, b.phone_2,
                    b.zone, b.address, b.latitude, b.longitude, b.father_name,
                    b.national_id, b.skills, b.last_visit_date, b.note, b.issue_flag,
                    b.created_at, b.updated_at
                FROM boys b
                ORDER BY b.id
                RETURNING id, church_id, phone, full_name
            ),
            matched AS (
                SELECT b.id AS boy_id, i.id AS person_id, b.church_id
                FROM boys b
                JOIN inserted i
                  ON i.church_id = b.church_id
                 AND i.full_name = b.boy_name
                 AND i.phone IS NOT DISTINCT FROM b.phone
            )
            INSERT INTO _mig_boy_person (boy_id, person_id, church_id)
            SELECT boy_id, person_id, church_id FROM matched;
            """
        )
    )

    # 3. Map users.person_id from both teacher_id and boy_id (keep super_admin NULL)
    conn.execute(
        sa.text(
            """
            UPDATE users u
            SET person_id = mt.person_id
            FROM _mig_teacher_person mt
            WHERE u.teacher_id = mt.teacher_id AND u.person_id IS NULL;

            UPDATE users u
            SET person_id = mb.person_id
            FROM _mig_boy_person mb
            WHERE u.boy_id = mb.boy_id AND u.person_id IS NULL;
            """
        )
    )

    # 4. Create active assignments in user_assigns
    # 4a. Boys -> BOY (role_id = 1)
    conn.execute(
        sa.text(
            """
            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT b.church_id, mb.person_id, 1, b.class_id, TRUE
            FROM boys b
            JOIN _mig_boy_person mb ON mb.boy_id = b.id
            ON CONFLICT DO NOTHING;
            """
        )
    )

    # 4b. Teachers -> ADMIN (3) or TEACHER (2) or ABONA (5) or GENERAL_ADMIN (4)
    conn.execute(
        sa.text(
            """
            -- abona users (church-wide, class_id may be NULL)
            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT t.church_id, mt.person_id, 5, t.class_id, TRUE
            FROM teachers t
            JOIN _mig_teacher_person mt ON mt.teacher_id = t.id
            JOIN users u ON u.teacher_id = t.id
            WHERE u.role = 'abona'
            ON CONFLICT DO NOTHING;

            -- admin users (class amin)
            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT t.church_id, mt.person_id, 3, t.class_id, TRUE
            FROM teachers t
            JOIN _mig_teacher_person mt ON mt.teacher_id = t.id
            JOIN users u ON u.teacher_id = t.id
            WHERE u.role = 'admin'
            ON CONFLICT DO NOTHING;

            -- general_admin classes from general_admin_classes
            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT gac.church_id, mt.person_id, 4, gac.class_id, TRUE
            FROM general_admin_classes gac
            JOIN _mig_teacher_person mt ON mt.teacher_id = gac.teacher_id
            ON CONFLICT DO NOTHING;

            -- general_admin fallback if teacher had class_id and no general_admin_classes row
            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT t.church_id, mt.person_id, 4, t.class_id, TRUE
            FROM teachers t
            JOIN _mig_teacher_person mt ON mt.teacher_id = t.id
            JOIN users u ON u.teacher_id = t.id
            WHERE u.role = 'general_admin' AND t.class_id IS NOT NULL
            ON CONFLICT DO NOTHING;

            -- regular teachers (or teachers without a user account yet)
            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT t.church_id, mt.person_id, 2, t.class_id, TRUE
            FROM teachers t
            JOIN _mig_teacher_person mt ON mt.teacher_id = t.id
            LEFT JOIN users u ON u.teacher_id = t.id
            WHERE u.id IS NULL OR u.role = 'teacher'
            ON CONFLICT DO NOTHING;
            """
        )
    )

    # 5. Ensure historical inactive BOY / TEACHER assignments exist if any
    # historical record has a class_id different from the person's current class.
    conn.execute(
        sa.text(
            """
            -- Historical BOY assignments from attends, follow_ups, task_values
            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT DISTINCT a.church_id, mb.person_id, 1, a.class_id, FALSE
            FROM attends a
            JOIN _mig_boy_person mb ON mb.boy_id = a.boy_id
            ON CONFLICT DO NOTHING;

            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT DISTINCT f.church_id, mb.person_id, 1, f.class_id, FALSE
            FROM follow_ups f
            JOIN _mig_boy_person mb ON mb.boy_id = f.boy_id
            WHERE f.class_id IS NOT NULL
            ON CONFLICT DO NOTHING;

            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT DISTINCT tv.church_id, mb.person_id, 1, tv.class_id, FALSE
            FROM task_values tv
            JOIN _mig_boy_person mb ON mb.boy_id = tv.boy_id
            ON CONFLICT DO NOTHING;

            -- Historical TEACHER assignments from teacher_checks
            INSERT INTO user_assigns (church_id, person_id, role_id, class_id, is_active)
            SELECT DISTINCT tc.church_id, mt.person_id, 2, tc.class_id, FALSE
            FROM teacher_checks tc
            JOIN _mig_teacher_person mt ON mt.teacher_id = tc.teacher_id
            ON CONFLICT DO NOTHING;
            """
        )
    )

    # 6. Populate trip_assigns from trips.class_id
    conn.execute(
        sa.text(
            """
            INSERT INTO trip_assigns (church_id, trip_id, class_id, target_type)
            SELECT t.church_id, t.id, t.class_id, 'boy'
            FROM trips t
            ON CONFLICT DO NOTHING;
            """
        )
    )

    # 7. Backfill attends.user_assignment_id using historical class_id
    conn.execute(
        sa.text(
            """
            UPDATE attends a
            SET user_assignment_id = ua.id
            FROM _mig_boy_person mb
            JOIN user_assigns ua
              ON ua.person_id = mb.person_id
             AND ua.role_id = 1
            WHERE a.boy_id = mb.boy_id
              AND ua.church_id = a.church_id
              AND ua.class_id = a.class_id;
            """
        )
    )

    # 8. Backfill follow_ups (boy_assignment_id & teacher_assignment_id)
    conn.execute(
        sa.text(
            """
            UPDATE follow_ups f
            SET boy_assignment_id = ua.id
            FROM _mig_boy_person mb
            JOIN user_assigns ua
              ON ua.person_id = mb.person_id
             AND ua.role_id = 1
            WHERE f.boy_id = mb.boy_id
              AND ua.church_id = f.church_id
              AND ua.class_id IS NOT DISTINCT FROM f.class_id;

            UPDATE follow_ups f
            SET teacher_assignment_id = (
                SELECT ua.id
                FROM _mig_teacher_person mt
                JOIN user_assigns ua
                  ON ua.person_id = mt.person_id
                 AND ua.church_id = f.church_id
                 AND ua.role_id IN (2, 3, 4, 5)
                WHERE mt.teacher_id = f.teacher_id
                ORDER BY (ua.class_id IS NOT DISTINCT FROM f.class_id) DESC,
                         ua.is_active DESC,
                         ua.id ASC
                LIMIT 1
            );

            -- Merge any teacher_follow_ups rows if present
            INSERT INTO follow_ups (
                church_id, teacher_assignment_id, boy_assignment_id,
                class_id, action_date, status, note, recorded_by, created_at
            )
            SELECT
                tf.church_id,
                (
                    SELECT ua.id
                    FROM users u
                    JOIN user_assigns ua ON ua.person_id = u.person_id AND ua.church_id = tf.church_id
                    WHERE u.id = tf.recorded_by
                    ORDER BY (ua.class_id IS NOT DISTINCT FROM tf.class_id) DESC, ua.id ASC
                    LIMIT 1
                ),
                (
                    SELECT ua.id
                    FROM _mig_teacher_person mt
                    JOIN user_assigns ua ON ua.person_id = mt.person_id AND ua.church_id = tf.church_id
                    WHERE mt.teacher_id = tf.teacher_id
                    ORDER BY (ua.class_id IS NOT DISTINCT FROM tf.class_id) DESC, ua.id ASC
                    LIMIT 1
                ),
                tf.class_id,
                tf.action_date,
                tf.status,
                tf.note,
                tf.recorded_by,
                tf.created_at
            FROM teacher_follow_ups tf;
            """
        )
    )

    # 9. Backfill groups (boy_assignment_id & teacher_assignment_id)
    conn.execute(
        sa.text(
            """
            UPDATE groups g
            SET boy_assignment_id = (
                    SELECT ua.id
                    FROM boys b
                    JOIN _mig_boy_person mb ON mb.boy_id = b.id
                    JOIN user_assigns ua
                      ON ua.person_id = mb.person_id
                     AND ua.role_id = 1
                     AND ua.church_id = g.church_id
                     AND ua.class_id = b.class_id
                    WHERE b.id = g.boy_id
                    ORDER BY ua.is_active DESC, ua.id ASC
                    LIMIT 1
                ),
                teacher_assignment_id = (
                    SELECT ua.id
                    FROM teachers t
                    JOIN _mig_teacher_person mt ON mt.teacher_id = t.id
                    JOIN user_assigns ua
                      ON ua.person_id = mt.person_id
                     AND ua.church_id = g.church_id
                     AND ua.role_id IN (2, 3)
                    WHERE t.id = g.teacher_id
                    ORDER BY (ua.class_id IS NOT DISTINCT FROM t.class_id) DESC,
                             ua.is_active DESC,
                             ua.id ASC
                    LIMIT 1
                );
            """
        )
    )

    # 10. Backfill task_values (boy_assignment_id + created_by teacher_id -> users.id)
    conn.execute(
        sa.text(
            """
            UPDATE task_values tv
            SET boy_assignment_id = ua.id
            FROM _mig_boy_person mb
            JOIN user_assigns ua
              ON ua.person_id = mb.person_id
             AND ua.role_id = 1
            WHERE tv.boy_id = mb.boy_id
              AND ua.church_id = tv.church_id
              AND ua.class_id = tv.class_id;
            """
        )
    )
    op.drop_constraint("task_values_created_by_fkey", "task_values", type_="foreignkey")
    conn.execute(
        sa.text(
            """
            UPDATE task_values tv
            SET created_by = u.id
            FROM users u
            WHERE tv.created_by IS NOT NULL
              AND u.teacher_id = tv.created_by;

            -- Null out only if a legacy teacher had no user account
            UPDATE task_values tv
            SET created_by = NULL
            WHERE created_by IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = tv.created_by);
            """
        )
    )
    op.create_foreign_key(
        "task_values_created_by_fkey",
        "task_values",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )

    # 11. Backfill teacher_checks.teacher_assignment_id
    conn.execute(
        sa.text(
            """
            UPDATE teacher_checks tc
            SET teacher_assignment_id = (
                SELECT ua.id
                FROM _mig_teacher_person mt
                JOIN user_assigns ua
                  ON ua.person_id = mt.person_id
                 AND ua.church_id = tc.church_id
                 AND ua.role_id IN (2, 3)
                WHERE mt.teacher_id = tc.teacher_id
                  AND ua.class_id = tc.class_id
                ORDER BY ua.is_active DESC, ua.id ASC
                LIMIT 1
            );
            """
        )
    )

    # 12. Backfill subscriptions (boy_assignment_id + teacher_assignment_id)
    conn.execute(
        sa.text(
            """
            UPDATE subscriptions s
            SET boy_assignment_id = (
                    SELECT ua.id
                    FROM _mig_boy_person mb
                    JOIN trips tr ON tr.id = s.trip_id
                    JOIN user_assigns ua
                      ON ua.person_id = mb.person_id
                     AND ua.role_id = 1
                     AND ua.church_id = s.church_id
                    WHERE mb.boy_id = s.boy_id
                    ORDER BY (ua.class_id = tr.class_id) DESC,
                             ua.is_active DESC,
                             ua.id ASC
                    LIMIT 1
                ),
                teacher_assignment_id = (
                    SELECT ua.id
                    FROM users u
                    JOIN trips tr ON tr.id = s.trip_id
                    JOIN user_assigns ua
                      ON ua.person_id = u.person_id
                     AND ua.church_id = s.church_id
                     AND ua.role_id IN (2, 3, 4, 5)
                    WHERE u.id = s.created_by
                    ORDER BY (ua.class_id = tr.class_id) DESC,
                             ua.is_active DESC,
                             ua.id ASC
                    LIMIT 1
                );
            """
        )
    )

    # 13. Backfill trip_attendances (boy_assignment_id + teacher_assignment_id)
    conn.execute(
        sa.text(
            """
            UPDATE trip_attendances ta
            SET boy_assignment_id = (
                    SELECT ua.id
                    FROM _mig_boy_person mb
                    JOIN trips tr ON tr.id = ta.trip_id
                    JOIN user_assigns ua
                      ON ua.person_id = mb.person_id
                     AND ua.role_id = 1
                     AND ua.church_id = ta.church_id
                    WHERE mb.boy_id = ta.boy_id
                    ORDER BY (ua.class_id = tr.class_id) DESC,
                             ua.is_active DESC,
                             ua.id ASC
                    LIMIT 1
                ),
                teacher_assignment_id = (
                    SELECT ua.id
                    FROM _mig_teacher_person mt
                    JOIN trips tr ON tr.id = ta.trip_id
                    JOIN user_assigns ua
                      ON ua.person_id = mt.person_id
                     AND ua.church_id = ta.church_id
                     AND ua.role_id IN (2, 3, 4, 5)
                    WHERE mt.teacher_id = ta.teacher_id
                    ORDER BY (ua.class_id = tr.class_id) DESC,
                             ua.is_active DESC,
                             ua.id ASC
                    LIMIT 1
                );
            """
        )
    )

    # 14. Validate zero missing mappings before committing
    assertions = [
        ("persons_teachers", "SELECT count(*) FROM teachers", "SELECT count(*) FROM _mig_teacher_person"),
        ("persons_boys", "SELECT count(*) FROM boys", "SELECT count(*) FROM _mig_boy_person"),
        ("users_mapped", "SELECT count(*) FROM users WHERE role <> 'super_admin' AND person_id IS NULL"),
        ("attends_mapped", "SELECT count(*) FROM attends WHERE user_assignment_id IS NULL"),
        ("follow_ups_mapped", "SELECT count(*) FROM follow_ups WHERE boy_assignment_id IS NULL OR teacher_assignment_id IS NULL"),
        ("groups_mapped", "SELECT count(*) FROM groups WHERE boy_assignment_id IS NULL OR teacher_assignment_id IS NULL"),
        ("task_values_mapped", "SELECT count(*) FROM task_values WHERE boy_assignment_id IS NULL"),
        ("teacher_checks_mapped", "SELECT count(*) FROM teacher_checks WHERE teacher_assignment_id IS NULL"),
        ("subscriptions_mapped", "SELECT count(*) FROM subscriptions WHERE boy_assignment_id IS NULL"),
        ("trip_attendances_mapped", "SELECT count(*) FROM trip_attendances WHERE boy_assignment_id IS NULL"),
    ]
    for item in assertions:
        if len(item) == 3:
            name, q1, q2 = item
            v1 = conn.execute(sa.text(q1)).scalar()
            v2 = conn.execute(sa.text(q2)).scalar()
            if v1 != v2:
                raise RuntimeError(f"Migration verification failed for {name}: {v1} != {v2}")
        else:
            name, q = item
            bad = conn.execute(sa.text(q)).scalar()
            if bad:
                raise RuntimeError(f"Migration verification failed for {name}: {bad} invalid rows")


def downgrade() -> None:
    conn = op.get_bind()
    op.drop_constraint("task_values_created_by_fkey", "task_values", type_="foreignkey")
    conn.execute(
        sa.text(
            """
            UPDATE task_values tv
            SET created_by = u.teacher_id
            FROM users u
            WHERE tv.created_by = u.id;
            """
        )
    )
    op.create_foreign_key(
        "task_values_created_by_fkey",
        "task_values",
        "teachers",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )
    conn.execute(
        sa.text(
            """
            UPDATE trip_attendances SET boy_assignment_id = NULL, teacher_assignment_id = NULL;
            UPDATE subscriptions SET boy_assignment_id = NULL, teacher_assignment_id = NULL;
            UPDATE teacher_checks SET teacher_assignment_id = NULL;
            UPDATE task_values SET boy_assignment_id = NULL;
            UPDATE groups SET boy_assignment_id = NULL, teacher_assignment_id = NULL;
            UPDATE follow_ups SET boy_assignment_id = NULL, teacher_assignment_id = NULL;
            UPDATE attends SET user_assignment_id = NULL;
            UPDATE users SET person_id = NULL;
            DELETE FROM trip_assigns;
            DELETE FROM team_assignments;
            DELETE FROM teams;
            DELETE FROM user_assigns;
            DELETE FROM persons;
            """
        )
    )
