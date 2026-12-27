"""Database layer: engine, session factory, declarative Base, and baseline seed."""

from datetime import date

from sqlalchemy import create_engine, inspect as sa_inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config.logger import get_logger
from app.config.settings import settings

logger = get_logger(__name__)

logger.info("Creating SQLAlchemy engine for the configured database")
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

Base = declarative_base()


def get_db():
    """Yield one DB session per request (FastAPI dependency)."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


TENANT_TABLES = (
    "users",
    "persons",
    "user_assigns",
    "school_classes",
    "groups",
    "attends",
    "follow_ups",
    "teacher_checks",
    "tasks",
    "task_values",
    "trips",
    "trip_assigns",
    "trip_attendances",
    "teams",
    "team_assignments",
    "subscriptions",
    "notification_logs",
    "notification_inbox",
    "push_devices",
    "images",
    "reference_folders",
    "reference_folder_classes",
    "boy_wallets",
    "wallet_transactions",
    "class_token_budgets",
    "team_token_entries",
    "person_faces",
)

_ROLE_SEED = (
    (1, "BOY", "Boy / student member in a class"),
    (2, "TEACHER", "Servant / teacher in a class"),
    (3, "ADMIN", "Class amin"),
    (4, "GENERAL_ADMIN", "Stage amin over assigned classes"),
    (5, "ABONA", "Church amin (all classes in one church)"),
    (6, "SUPER_ADMIN", "developer"),
    (7, "ASSEST", "Assistant / helper role"),
    (8, "inventory_assistant", "خادم وسائل الإيضاح"),
)



def _ensure_role_enum_values() -> None:
    """Add role values the Python enum gained after the PG type was created.

    ``create_all`` never changes an existing enum type, so upgrading the app
    used to fail with ``invalid input value for enum role_enum`` on the first
    account saved with a newly added role (e.g. inventory_assistant).
    ``ALTER TYPE ... ADD VALUE`` runs outside a transaction, and
    ``IF NOT EXISTS`` keeps the startup idempotent.
    """
    if engine.dialect.name != "postgresql":
        return
    values = ("assistant", "inventory_assistant")
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for value in values:
            conn.execute(
                text(f"ALTER TYPE role_enum ADD VALUE IF NOT EXISTS '{value}'")
            )


def _seed_roles() -> None:
    """Insert baseline roles and migrate the former duplicate assistant row."""
    with engine.begin() as conn:
        for role_id, name, desc in _ROLE_SEED[:-1]:
            exists = conn.execute(
                text("SELECT 1 FROM roles WHERE id = :id OR name = :name"),
                {"id": role_id, "name": name},
            ).first()
            if exists is None:
                conn.execute(
                    text(
                        "INSERT INTO roles (id, name, description) "
                        "VALUES (:id, :name, :desc)"
                    ),
                    {"id": role_id, "name": name, "desc": desc},
                )
        legacy_assistant = conn.execute(
            text("SELECT id FROM roles WHERE name = 'ASSISTANT'")
        ).scalar()
        secretary = conn.execute(
            text("SELECT id FROM roles WHERE name = 'ASSEST'")
        ).scalar()
        if legacy_assistant is not None and secretary is not None:
            conn.execute(
                text(
                    "UPDATE user_assigns AS current SET is_active = "
                    "(current.is_active OR legacy.is_active) "
                    "FROM user_assigns AS legacy "
                    "WHERE legacy.role_id = :legacy_role "
                    "AND current.role_id = :secretary_role "
                    "AND legacy.person_id = current.person_id "
                    "AND legacy.church_id = current.church_id "
                    "AND legacy.class_id IS NOT DISTINCT FROM current.class_id"
                ),
                {
                    "legacy_role": legacy_assistant,
                    "secretary_role": secretary,
                },
            )
            conn.execute(
                text(
                    "DELETE FROM user_assigns AS legacy "
                    "USING user_assigns AS current "
                    "WHERE legacy.role_id = :legacy_role "
                    "AND current.role_id = :secretary_role "
                    "AND legacy.person_id = current.person_id "
                    "AND legacy.church_id = current.church_id "
                    "AND legacy.class_id IS NOT DISTINCT FROM current.class_id"
                ),
                {
                    "legacy_role": legacy_assistant,
                    "secretary_role": secretary,
                },
            )
            conn.execute(
                text(
                    "UPDATE user_assigns SET role_id = :secretary_role "
                    "WHERE role_id = :legacy_role"
                ),
                {
                    "legacy_role": legacy_assistant,
                    "secretary_role": secretary,
                },
            )
            conn.execute(
                text("DELETE FROM roles WHERE id = :legacy_role"),
                {"legacy_role": legacy_assistant},
            )
        inventory_role = conn.execute(
            text("SELECT id FROM roles WHERE name = 'inventory_assistant'")
        ).scalar()
        if inventory_role is None:
            desired_id, name, desc = _ROLE_SEED[-1]
            id_taken = conn.execute(
                text("SELECT 1 FROM roles WHERE id = :id"), {"id": desired_id}
            ).first()
            if id_taken is None:
                conn.execute(
                    text(
                        "INSERT INTO roles (id, name, description) "
                        "VALUES (:id, :name, :desc)"
                    ),
                    {"id": desired_id, "name": name, "desc": desc},
                )
            else:
                conn.execute(
                    text(
                        "INSERT INTO roles (name, description) "
                        "VALUES (:name, :desc)"
                    ),
                    {"name": name, "desc": desc},
                )
        if engine.dialect.name == "postgresql":
            conn.execute(
                text(
                    "SELECT setval("
                    "pg_get_serial_sequence('roles', 'id'), "
                    "COALESCE((SELECT MAX(id) FROM roles), 1))"
                )
            )


def _ensure_default_church() -> int:
    """Create the configured default tenant if it is not there yet."""
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT id FROM churches WHERE name = :n ORDER BY id LIMIT 1"),
            {"n": settings.DEFAULT_CHURCH_NAME},
        ).first()
        if row is not None:
            return int(row[0])
        result = conn.execute(
            text(
                "INSERT INTO churches "
                "(name, region, address, phone, phone_2, is_active) "
                "VALUES (:n, :r, :a, :p, :p2, TRUE) RETURNING id"
            ),
            {
                "n": settings.DEFAULT_CHURCH_NAME,
                "r": settings.DEFAULT_CHURCH_REGION,
                "a": settings.DEFAULT_CHURCH_ADDRESS,
                "p": settings.DEFAULT_CHURCH_PHONE,
                "p2": settings.DEFAULT_CHURCH_PHONE_2,
            },
        )
        church_id = int(result.scalar_one())
    logger.info("Default church ready (id=%d)", church_id)
    return church_id


#: The weekly sheets keep TRUE or NULL only. These are the columns that were
#: created NOT NULL while a "false" tick was still stored.
_NULLABLE_SHEET_FLAGS = (
    ("attends", ("present", "liturgy")),
    (
        "teacher_checks",
        ("attend", "prepare", "liturgy", "follow", "teachers_meeting"),
    ),
)


def _normalise_sheet_flags() -> None:
    """Let the weekly sheets store TRUE or NULL, never FALSE.

    A row now keeps a tick only when the fact happened, and an absent person
    keeps no row at all, so the column has to accept NULL and the old ``false``
    ticks (same meaning as "no fact") are folded into it. Both statements are
    idempotent: running them on every boot changes nothing after the first.
    """
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        for table, columns in _NULLABLE_SHEET_FLAGS:
            for column in columns:
                conn.execute(
                    text(f"ALTER TABLE {table} ALTER COLUMN {column} DROP NOT NULL")
                )
                conn.execute(
                    text(f"UPDATE {table} SET {column} = NULL WHERE {column} IS FALSE")
                )
    logger.info("Weekly sheet flags normalised to TRUE/NULL")


def _ensure_trip_assign_church_id() -> None:
    """Give an older ``trip_assigns`` the ``church_id`` the model expects.

    A trip's classes/participant types live in ``trip_assigns``, each row tied
    to its church by a composite foreign key. A database created before that
    column existed keeps the old table: ``create_all`` adds missing *tables*,
    never missing *columns*. Every read of a trip's assignments then dies with
    ``UndefinedColumn: trip_assigns.church_id`` and the whole رحلتي screen
    answers 500 (which the browser reports as a lost connection).

    Backfill from the parent trip and make the column NOT NULL as the model
    declares it. Idempotent: after the first boot it is a no-op.
    """
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.execute(
            text("ALTER TABLE trip_assigns ADD COLUMN IF NOT EXISTS church_id INTEGER")
        )
        conn.execute(
            text(
                "UPDATE trip_assigns AS a SET church_id = t.church_id "
                "FROM trips AS t "
                "WHERE a.trip_id = t.id AND a.church_id IS NULL"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_trip_assigns_church_id "
                "ON trip_assigns (church_id)"
            )
        )
        # A row whose trip is gone cannot be backfilled; leave it NULL there and
        # keep the column nullable instead of failing every boot over dead data.
        missing = conn.execute(
            text("SELECT count(*) FROM trip_assigns WHERE church_id IS NULL")
        ).scalar_one()
        if missing:
            logger.warning(
                "trip_assigns: %d row(s) without a parent trip - church_id left NULL",
                missing,
            )
        else:
            conn.execute(
                text("ALTER TABLE trip_assigns ALTER COLUMN church_id SET NOT NULL")
            )
    logger.info("trip_assigns.church_id ready")


def _ensure_inventory_columns() -> None:
    """Give an older inventory schema the columns the models now expect.

    ``create_all`` adds the new ``inv_locations`` table but never a missing
    column, so an existing database keeps ``inv_items.location_id``,
    ``inv_movements.location_id`` and the free-text request lines missing and
    every read answers 500. Idempotent: a no-op after the first boot.
    """
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE inv_items ADD COLUMN IF NOT EXISTS location_id INTEGER "
                "REFERENCES inv_locations(id) ON DELETE SET NULL"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_inv_items_location_id "
                "ON inv_items (location_id)"
            )
        )
        conn.execute(
            text(
                "ALTER TABLE inv_movements ADD COLUMN IF NOT EXISTS location_id INTEGER "
                "REFERENCES inv_locations(id) ON DELETE SET NULL"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_inv_movements_location_id "
                "ON inv_movements (location_id)"
            )
        )
        # سطور الطلب بقت تقبل صنف مش موجود في المخزن (الطالب بيكتب اسمه).
        conn.execute(
            text("ALTER TABLE inv_request_lines ALTER COLUMN item_id DROP NOT NULL")
        )
        conn.execute(
            text("ALTER TABLE inv_request_lines ADD COLUMN IF NOT EXISTS requested_name TEXT")
        )
        conn.execute(
            text(
                "ALTER TABLE inv_request_lines ADD COLUMN IF NOT EXISTS "
                "requested_unit VARCHAR(80)"
            )
        )
        conn.execute(
            text(
                "ALTER TABLE inv_request_lines ADD COLUMN IF NOT EXISTS "
                "requested_category_id INTEGER REFERENCES inv_categories(id) "
                "ON DELETE SET NULL"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_inv_request_lines_requested_category_id "
                "ON inv_request_lines (requested_category_id)"
            )
        )
    logger.info("inventory columns ready (locations + free-text request lines)")


def _has_column(conn, table: str, column: str) -> bool:
    """Does ``table`` already have ``column``? (PostgreSQL only.)"""
    return (
        conn.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        ).first()
        is not None
    )


def _ensure_task_schema() -> None:
    """Give older ``tasks`` / ``task_values`` tables the columns the models expect.

    The first release of المسابقات created ``task_values`` with a ``boy_id``
    column and no ``church_id``; the current model reads ``church_id`` and
    ``boy_assignment_id``. ``create_all`` adds missing *tables* only, so such a
    database answers every ``/task-values`` read with
    ``UndefinedColumn: task_values.church_id`` - a bare 500 that the browser
    shows as a CORS failure, which breaks تسجيل التسميع and المستحقات.

    Add the missing columns, backfill them from the data already there, and
    keep the legacy ``boy_id`` untouched. Idempotent: a no-op after the first
    boot.
    """
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        # --- tasks: the tenant column the scoped reads filter on.
        conn.execute(text("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS church_id INTEGER"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_tasks_church_id ON tasks (church_id)"
            )
        )
        conn.execute(
            text(
                "UPDATE tasks AS t SET church_id = c.church_id "
                "FROM school_classes AS c "
                "WHERE t.class_id = c.id AND t.church_id IS NULL"
            )
        )

        # --- task_values: the unit the whole feature is keyed by.
        conn.execute(
            text("ALTER TABLE task_values ADD COLUMN IF NOT EXISTS church_id INTEGER")
        )
        conn.execute(
            text(
                "ALTER TABLE task_values ADD COLUMN IF NOT EXISTS boy_assignment_id INTEGER"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_task_values_church_id "
                "ON task_values (church_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_task_values_boy_assignment_id "
                "ON task_values (boy_assignment_id)"
            )
        )
        conn.execute(
            text(
                "UPDATE task_values AS v SET church_id = c.church_id "
                "FROM school_classes AS c "
                "WHERE v.class_id = c.id AND v.church_id IS NULL"
            )
        )

        # A recitation saved by the old screen points at a boy, not at a boy
        # assignment. Resolve it through the person (same id unless the legacy
        # ``boys`` table kept its own ``person_id``), same class first.
        if _has_column(conn, "task_values", "boy_id"):
            if _has_column(conn, "boys", "person_id"):
                conn.execute(
                    text(
                                                "UPDATE task_values AS v SET boy_assignment_id = a.id "
                        "FROM boys AS b, user_assigns AS a, roles AS r "
                        "WHERE a.person_id = b.person_id "
                        "AND r.id = a.role_id AND r.name = 'BOY' "
                        "AND v.boy_id = b.id "
                        "AND v.boy_assignment_id IS NULL "
                        "AND (a.class_id = v.class_id OR a.class_id IS NULL)"
                    )
                )
            conn.execute(
                text(
                    "UPDATE task_values AS v SET boy_assignment_id = a.id "
                    "FROM user_assigns AS a, roles AS r "
                    "WHERE r.id = a.role_id AND r.name = 'BOY' "
                    "AND v.boy_id = a.person_id "
                    "AND v.boy_assignment_id IS NULL "
                    "AND (a.class_id = v.class_id OR a.class_id IS NULL)"
                )
            )

        orphan_values = conn.execute(
            text(
                "SELECT count(*) FROM task_values "
                "WHERE boy_assignment_id IS NULL OR church_id IS NULL"
            )
        ).scalar_one()
        if orphan_values:
            logger.warning(
                "task_values: %d row(s) still missing a boy assignment or church",
                orphan_values,
            )
    logger.info("tasks / task_values columns ready")


def _ensure_image_folder_target() -> None:
    """Let ``images`` point at a «مراجع» folder too (older DBs only had two
    targets). Idempotent: a no-op after the first boot."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE images ADD COLUMN IF NOT EXISTS reference_folder_id "
                "INTEGER REFERENCES reference_folders(id) ON DELETE CASCADE"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_images_reference_folder_id "
                "ON images (reference_folder_id)"
            )
        )
        conn.execute(
            text("ALTER TABLE images DROP CONSTRAINT IF EXISTS ck_images_one_target")
        )
        conn.execute(
            text(
                "ALTER TABLE images ADD CONSTRAINT ck_images_one_target CHECK ("
                "(CASE WHEN person_id IS NOT NULL THEN 1 ELSE 0 END"
                " + CASE WHEN lesson_assign_id IS NOT NULL THEN 1 ELSE 0 END"
                " + CASE WHEN reference_folder_id IS NOT NULL THEN 1 ELSE 0 END) = 1)"
            )
        )
    logger.info("images reference_folder_id ready")


#: Default progression order used when classes are first upgraded.
_CLASS_ORDER = (
    "أولي ابتدائي",
    "تانية ابتدائي",
    "تالتة ابتدائي",
    "رابعة ابتدائي",
    "خامسة ابتدائي",
    "سادسة ابتدائي",
    "أولي اعدادي",
    "تانية اعدادي",
    "تالتة اعدادي",
    "أولي ثانوي",
    "تانية ثانوي",
    "تالتة ثانوي",
    "شباب",
)


def _ensure_progression_schema() -> None:
    """Upgrade an older database for service years, promotions and history.

    Adds the progression columns on ``school_classes``, the service-year
    columns on ``user_assigns``, the partial unique index on active
    assignments, the national-id unique index, and fixes the Milad Adel seed
    account (stage amin only, never ABONA). Idempotent: a no-op after the
    first boot.
    """
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        # 1) school_classes: progression path.
        conn.execute(
            text("ALTER TABLE school_classes ADD COLUMN IF NOT EXISTS sort_order INTEGER")
        )
        conn.execute(
            text(
                "ALTER TABLE school_classes ADD COLUMN IF NOT EXISTS next_class_id INTEGER "
                "REFERENCES school_classes(id) ON DELETE SET NULL"
            )
        )
        conn.execute(
            text(
                "ALTER TABLE school_classes ADD COLUMN IF NOT EXISTS is_terminal "
                "BOOLEAN NOT NULL DEFAULT FALSE"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_school_classes_sort_order "
                "ON school_classes (sort_order)"
            )
        )

        # 2) user_assigns: service year + closure history.
        conn.execute(
            text(
                "ALTER TABLE user_assigns ADD COLUMN IF NOT EXISTS service_year_id INTEGER "
                "REFERENCES service_years(id) ON DELETE SET NULL"
            )
        )
        conn.execute(
            text("ALTER TABLE user_assigns ADD COLUMN IF NOT EXISTS ended_at DATE")
        )
        conn.execute(
            text(
                "ALTER TABLE user_assigns ADD COLUMN IF NOT EXISTS end_reason VARCHAR(32)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_user_assigns_service_year_id "
                "ON user_assigns (service_year_id)"
            )
        )

        # 3) persons.national_id unique (empty strings become NULL first).
        conn.execute(
            text(
                "UPDATE persons SET national_id = NULL "
                "WHERE national_id IS NOT NULL AND btrim(national_id) = ''"
            )
        )
        try:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_persons_national_id "
                    "ON persons (national_id) "
                    "WHERE national_id IS NOT NULL AND national_id <> ''"
                )
            )
        except SQLAlchemyError:
            logger.warning(
                "persons.national_id has duplicates - unique index not created"
            )

        # 4) Service years: one current year per church.
        today = date.today()
        coptic = today.year - 283 if (today.month, today.day) >= (9, 11) else today.year - 284
        year_name = str(coptic)
        churches = [row[0] for row in conn.execute(text("SELECT id FROM churches"))]
        for church_id in churches:
            current = conn.execute(
                text(
                    "SELECT id FROM service_years "
                    "WHERE church_id = :c AND is_current"
                ),
                {"c": church_id},
            ).first()
            if current is not None:
                continue
            existing = conn.execute(
                text(
                    "SELECT id FROM service_years WHERE church_id = :c "
                    "ORDER BY starts_on DESC, id DESC LIMIT 1"
                ),
                {"c": church_id},
            ).first()
            if existing is not None:
                conn.execute(
                    text("UPDATE service_years SET is_current = TRUE WHERE id = :id"),
                    {"id": existing[0]},
                )
            else:
                conn.execute(
                    text(
                        "INSERT INTO service_years "
                        "(church_id, name, starts_on, ends_on, is_current) "
                        "VALUES (:c, :n, :s, :e, TRUE)"
                    ),
                    {
                        "c": church_id,
                        "n": year_name,
                        "s": date(coptic + 283, 9, 11),
                        "e": date(coptic + 284, 9, 10),
                    },
                )

        # 5) Backfill active assignments with their church's current year.
        conn.execute(
            text(
                "UPDATE user_assigns AS a SET service_year_id = sy.id "
                "FROM service_years AS sy "
                "WHERE a.service_year_id IS NULL AND a.is_active "
                "AND sy.church_id = a.church_id AND sy.is_current"
            )
        )

        # 5b) Backfill inactive (historical) assignments from their class year.
        conn.execute(
            text(
                "UPDATE user_assigns AS a SET service_year_id = sy.id "
                "FROM school_classes AS c, service_years AS sy "
                "WHERE a.service_year_id IS NULL AND NOT a.is_active "
                "AND a.class_id = c.id "
                "AND sy.church_id = a.church_id "
                "AND (sy.name = c.academic_year)"
            )
        )

        # 6) Unique active assignment index (history rows stay free).
        conn.execute(
            text("DROP INDEX IF EXISTS uq_user_assigns_person_role_class")
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_user_assigns_active_person_role_class_year "
                "ON user_assigns (person_id, role_id, church_id, "
                "COALESCE(class_id, 0), COALESCE(service_year_id, 0)) "
                "WHERE is_active"
            )
        )

        # 7) Default class order + chain for known church class names.
        for rank, name in enumerate(_CLASS_ORDER, start=1):
            conn.execute(
                text(
                    "UPDATE school_classes SET sort_order = :r "
                    "WHERE sort_order IS NULL AND name = :n"
                ),
                {"r": rank, "n": name},
            )
        conn.execute(
            text(
                "UPDATE school_classes SET is_terminal = TRUE "
                "WHERE name = 'شباب' AND next_class_id IS NULL"
            )
        )
        rows = conn.execute(
            text(
                "SELECT id, church_id, name, next_class_id, is_terminal "
                "FROM school_classes ORDER BY church_id, sort_order NULLS LAST, id"
            )
        ).all()
        by_church: dict[int, list] = {}
        for row in rows:
            by_church.setdefault(row.church_id, []).append(row)
        for church_rows in by_church.values():
            by_name = {}
            for row in church_rows:
                by_name.setdefault(row.name, row)
            for name, next_name in zip(_CLASS_ORDER, _CLASS_ORDER[1:]):
                row = by_name.get(name)
                nxt = by_name.get(next_name)
                if row is None or nxt is None:
                    continue
                if row.next_class_id is None and not row.is_terminal and row.id != nxt.id:
                    conn.execute(
                        text(
                            "UPDATE school_classes SET next_class_id = :nid "
                            "WHERE id = :id AND next_class_id IS NULL"
                        ),
                        {"nid": nxt.id, "id": row.id},
                    )

        # 8) Milad Adel: stage amin only for grades 3-6, never ABONA.
        person = conn.execute(
            text(
                "SELECT id, church_id FROM persons "
                "WHERE phone = :p OR full_name = :n "
                "ORDER BY (phone = :p) DESC, id LIMIT 1"
            ),
            {"p": "01227282162", "n": "ميلاد عادل"},
        ).first()
        if person is not None:
            person_id, church_id = int(person[0]), int(person[1])
            abona_id = conn.execute(
                text("SELECT id FROM roles WHERE name = 'ABONA'")
            ).scalar()
            general_id = conn.execute(
                text("SELECT id FROM roles WHERE name = 'GENERAL_ADMIN'")
            ).scalar()
            account_role = conn.execute(
                text(
                    "SELECT role::text FROM users WHERE person_id = :p LIMIT 1"
                ),
                {"p": person_id},
            ).scalar()
            abona_active = (
                conn.execute(
                    text(
                        "SELECT 1 FROM user_assigns WHERE person_id = :p "
                        "AND role_id = :r AND is_active LIMIT 1"
                    ),
                    {"p": person_id, "r": abona_id},
                ).first()
                is not None
                if abona_id is not None
                else False
            )
            general_active = (
                conn.execute(
                    text(
                        "SELECT 1 FROM user_assigns WHERE person_id = :p "
                        "AND role_id = :r AND is_active LIMIT 1"
                    ),
                    {"p": person_id, "r": general_id},
                ).first()
                is not None
                if general_id is not None
                else False
            )
            if account_role == "abona" or (abona_active and not general_active):
                conn.execute(
                    text(
                        "UPDATE users SET role = 'general_admin' "
                        "WHERE person_id = :p AND role::text = 'abona'"
                    ),
                    {"p": person_id},
                )
                if abona_id is not None:
                    conn.execute(
                        text(
                            "UPDATE user_assigns SET is_active = FALSE, "
                            "ended_at = COALESCE(ended_at, CURRENT_DATE), "
                            "end_reason = COALESCE(end_reason, 'moved') "
                            "WHERE person_id = :p AND role_id = :r AND is_active"
                        ),
                        {"p": person_id, "r": abona_id},
                    )
                if general_id is not None:
                    year_id = conn.execute(
                        text(
                            "SELECT id FROM service_years "
                            "WHERE church_id = :c AND is_current LIMIT 1"
                        ),
                        {"c": church_id},
                    ).scalar()
                    for class_name in (
                        "تالتة ابتدائي",
                        "رابعة ابتدائي",
                        "خامسة ابتدائي",
                        "سادسة ابتدائي",
                    ):
                        class_id = conn.execute(
                            text(
                                "SELECT id FROM school_classes "
                                "WHERE church_id = :c AND name = :n "
                                "ORDER BY id LIMIT 1"
                            ),
                            {"c": church_id, "n": class_name},
                        ).scalar()
                        if class_id is None:
                            continue
                        exists = conn.execute(
                            text(
                                "SELECT 1 FROM user_assigns WHERE person_id = :p "
                                "AND role_id = :r AND church_id = :c "
                                "AND class_id = :cl AND is_active LIMIT 1"
                            ),
                            {
                                "p": person_id,
                                "r": general_id,
                                "c": church_id,
                                "cl": class_id,
                            },
                        ).first()
                        if exists is None:
                            conn.execute(
                                text(
                                    "INSERT INTO user_assigns "
                                    "(church_id, person_id, role_id, class_id, "
                                    "service_year_id, is_active, created_at) "
                                    "VALUES (:c, :p, :r, :cl, :y, TRUE, NOW())"
                                ),
                                {
                                    "c": church_id,
                                    "p": person_id,
                                    "r": general_id,
                                    "cl": class_id,
                                    "y": year_id,
                                },
                            )
            elif account_role == "general_admin":
                # Account already fixed; make sure no stale ABONA row lingers
                # and the four stage classes are active.
                if abona_id is not None:
                    conn.execute(
                        text(
                            "UPDATE user_assigns SET is_active = FALSE, "
                            "ended_at = COALESCE(ended_at, CURRENT_DATE), "
                            "end_reason = COALESCE(end_reason, 'moved') "
                            "WHERE person_id = :p AND role_id = :r AND is_active"
                        ),
                        {"p": person_id, "r": abona_id},
                    )
    logger.info("progression / service years schema ready")


def _ensure_wallet_schema() -> None:
    """Give older ``subscriptions`` the payment type column (money / tokens).

    New wallet/team-token/budget tables are created by ``create_all``; only the
    new column on the existing subscriptions table needs an explicit ALTER.
    Idempotent: a no-op after the first boot.
    """
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE subscriptions ADD COLUMN IF NOT EXISTS "
                "payment_type VARCHAR(16) NOT NULL DEFAULT 'money'"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_subscriptions_payment_type "
                "ON subscriptions (payment_type)"
            )
        )
    logger.info("wallet / subscription payment_type schema ready")


def _ensure_saas_schema(bind=None) -> None:
    """Give older ``churches`` the SaaS package columns on every boot.

    ``create_all`` adds the new ``plans`` table but never a missing column, so
    an existing database would answer every church read with
    ``UndefinedColumn: churches.plan_id``. This runs from ``create_tables`` (the
    lifespan), so a normal Run fixes the schema with no manual SQL. It reads the
    live columns first, therefore it is idempotent and works on any dialect.
    """
    target = bind or engine
    inspector = sa_inspect(target)
    if "churches" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("churches")}
    is_postgres = target.dialect.name == "postgresql"
    with target.begin() as conn:
        if "plan_id" not in columns:
            conn.execute(
                text(
                    "ALTER TABLE churches ADD COLUMN plan_id INTEGER"
                    + (
                        " REFERENCES plans(id) ON DELETE SET NULL"
                        if is_postgres
                        else ""
                    )
                )
            )
        if "plan_started_at" not in columns:
            conn.execute(
                text("ALTER TABLE churches ADD COLUMN plan_started_at DATE")
            )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_churches_plan_id "
                "ON churches (plan_id)"
            )
        )
    logger.info("SaaS plan columns ready on churches")


def create_tables() -> None:
    """Ensure all ORM tables exist on fresh DBs and baseline roles/church are seeded.

    Schema evolution on existing databases is managed by Alembic migrations.
    """
    from app.features.attendance.models.attend import Attend  # noqa: F401
    from app.features.church.models.church import Church  # noqa: F401
    from app.features.follow_up.models.follow_up import FollowUp  # noqa: F401
    from app.features.group.models.group import Group  # noqa: F401
    from app.features.notification.models.notification_inbox import (
        NotificationInbox,  # noqa: F401
    )
    from app.features.notification.models.notification_log import (
        NotificationLog,  # noqa: F401
    )
    from app.features.notification.models.push_device import PushDevice  # noqa: F401
    from app.features.person.models.person import Person  # noqa: F401
    from app.features.role.models.role import Role  # noqa: F401
    from app.features.school_class.models.school_class import SchoolClass  # noqa: F401
    from app.features.school_class.models.general_admin_class import (  # noqa: F401
        GeneralAdminClass,
    )
    from app.features.promotion.models import (  # noqa: F401
        PromotionBatch,
        ServiceYear,
    )
    from app.features.subscription.models.subscription import Subscription  # noqa: F401
    from app.features.task.models.task import Task  # noqa: F401
    from app.features.task_value.models.task_value import TaskValue  # noqa: F401
    from app.features.teacher_check.models.teacher_check import TeacherCheck  # noqa: F401
    from app.features.team.models.team import Team  # noqa: F401
    from app.features.team.models.team_assignment import TeamAssignment  # noqa: F401
    from app.features.trip.models.trip import Trip  # noqa: F401
    from app.features.trip.models.trip_assignment import TripAssignment  # noqa: F401
    from app.features.trip_attendance.models.trip_attendance import (
        TripAttendance,  # noqa: F401
    )
    from app.features.image.models.image import Image  # noqa: F401
    from app.features.reference.models.reference import (  # noqa: F401
        ReferenceFolder,
        ReferenceFolderClass,
    )
    from app.features.visits.models import Visit, VisitReq, VisitTimeSheet
    from app.features.wallet.models import (  # noqa: F401
        BoyWallet,
        ClassTokenBudget,
        TeamTokenEntry,
        WalletTransaction,
    )
    from app.features.face.models.face import PersonFace  # noqa: F401

    from app.features.lessons.models import (  # noqa: F401
        Lesson,
        LessonAssign,
        Mission,
    )
    from app.features.inventory.models import (  # noqa: F401
        InventoryCategory,
        InventoryIssue,
        InventoryIssueLine,
        InventoryItem,
        InventoryLocation,
        InventoryMovement,
        InventoryRequest,
        InventoryRequestLine,
    )
    from app.features.user.models.user import User  # noqa: F401
    from app.features.user_assignment.models.user_assignment import (  # noqa: F401
        UserAssignment,
    )
    from app.features.saas.models.plan import Plan  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _ensure_role_enum_values()
    _normalise_sheet_flags()
    _ensure_trip_assign_church_id()
    _ensure_inventory_columns()
    _ensure_task_schema()
    _ensure_image_folder_target()
    _ensure_progression_schema()
    _ensure_wallet_schema()
    _ensure_saas_schema()
    _seed_roles()
    _ensure_default_church()

    logger.info(
        "Database tables ready: %s", ", ".join(sorted(Base.metadata.tables))
    )
