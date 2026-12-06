# Fasly backend — assignment-based identity refactor

Date: 2026-12-06
Branch: `feature/person` (all work uncommitted)
Database: PostgreSQL `fasly_db`, alembic head `0003`

## 1. Summary

`back_fasly` now derives identity and authorization from `persons` + `user_assigns`
instead of treating `users.role` / `users.teacher_id` / `users.boy_id` as the
source of truth.

- Every non-super-admin login is linked to a `Person` (`users.person_id`).
- Roles and class scope are read from active `user_assigns` rows.
- Inactive assignments grant nothing: no roles, no class scope, no staff data.
- Multiple assignments per person are supported (teacher + admin, multi-class
  `GENERAL_ADMIN`, servant who is also a trip participant, etc.).
- Cross-church isolation is enforced through `church_id` on persons,
  assignments, groups, trips and all scoped queries.
- All existing feature areas were preserved: boys, servants, groups,
  attendance, follow-ups, subscriptions, trips, tasks, dashboards, visit map,
  locations, notifications, Excel import/export, seeding.
- Endpoint paths were preserved. Legacy `/boys` and `/teachers` routers were
  rebuilt as compatibility views over the person/assignment model.
- Schema is migration-only. App startup no longer calls `create_all()`.
- Legacy `users.teacher_id` / `users.boy_id` and `groups.teacher_id` /
  `groups.boy_id` remain as transition columns and stay populated; they are no
  longer the authorization source.

## 2. Modified / added files

### Identity, assignment and shared data layer
- `app/core/data/common.py` — persons/assignments bridge, role resolution,
  assignment creation/deactivation, legacy person↔boy/teacher mapping, group
  owner maps, assignment-first `scope_boys` / `scope_teachers` /
  `ensure_boy_access` / `ensure_teacher_access` / `ensure_staff`.
- `app/core/auth/deps.py` — eager-loads `Person.assignments`,
  `assignment.role`, `assignment.class_`, `User.teacher`, `User.boy`; header
  church selection for the super admin.
- `app/core/auth/bootstrap.py` — super-admin bootstrap keeps the person-based
  identity check satisfied.
- `app/core/app.py` — router registration; removed `create_tables()` from the
  lifespan (migration-only startup).
- `app/routes/__init__.py` — registers `/boys`, `/teachers`, `/persons`.

### Models
- `app/features/user/models/user.py` — `person_id`, legacy transition columns,
  `assignments` / `active_assignments` / `accessible_class_ids` /
  `available_roles` properties, `ck_users_role_person`.
- `app/features/user_assignment/models/user_assignment.py` — assignment model
  (`person_id`, `role_id`, `class_id`, `church_id`, `is_active`, dates);
  branch baseline from the refactor.
- `app/features/person/models/person.py` — identity model and relationships;
  branch baseline from the refactor.
- `app/features/role/models/role.py` — role table; branch baseline.
- `app/features/group/models/group.py` — assignment-based group membership
  with composite church foreign keys plus legacy ids.
- `app/features/boy/models/boy.py` — legacy boy view over persons; stale
  relationships to assignment-based tables removed.
- `app/features/teacher/models/teacher.py` — legacy servant view over persons;
  stale relationships removed.
- `app/features/school_class/models/school_class.py` — restored
  `boys` / `teachers` back-populated relationships required by the mappers.
- `app/features/trip_attendance/models/*`, `app/features/subscription/models/*`
  — assignment ids for participant/actor and trip validation by
  `trip_assigns.target_type` (branch baseline).

### Services and routes
- `app/features/boy/services.py`, `app/features/boy/routes.py` (new) —
  legacy boy CRUD/import/export/template, Person + `BOY` assignment sync,
  group legacy ids.
- `app/features/teacher/services.py`, `app/features/teacher/routes.py` (new) —
  servant CRUD/me/import/export/template, Person + `TEACHER` assignment sync,
  login person link.
- `app/features/group/services.py` — assignment-based assign/read, teacher
  roster through person assignments, legacy ids kept in sync.
- `app/features/user/services.py` — person resolution before account flush,
  role assignment creation/sync, multi-class `GENERAL_ADMIN`,
  `GeneralAdminClass` + `user_assigns`, role-change retirement of old
  assignment, eager-loaded list responses.
- `app/features/user/schemas/user.py` — person/assignment fields, owner checks
  aligned with `ck_users_role_person`.
- `app/features/person/routes.py`, `services.py`, `schemas/person.py` —
  `/persons` CRUD, `/persons/directory`, `last_visit_date`.
- `app/features/seed/services.py` — demo seeding through persons/assignments,
  including church-admin (`ABONA`) person + assignment.
- `app/features/dashboard/services.py`,
  `app/features/dashboard/follow_up_performance.py` — person/scoped reads.
- `app/features/follow_up/services.py` — assignment-scoped follow-ups.
- `app/features/task_value/services.py` — assignment-scoped task values.
- `app/features/visit_map/services.py` — assignment-scoped visit map.
- `app/core/notifications/vapid.py`, `sender.py` — lazy imports so the API
  boots without `cryptography` / `pywebpush` installed.

### Migrations
- `alembic/versions/0001_add_core_identity_and_assignment_schema.py` — creates
  `roles`, `persons`, `user_assigns`, `teams`, `team_assigns`,
  `trip_assigns`; composite unique keys; role seed.
- `alembic/versions/0002_migrate_legacy_data_to_persons_and_assignments.py` —
  backfills persons, user assignments, group/subscription/trip assignment ids;
  validates counts; reversible downgrade.
- `alembic/versions/0003_users_person_check_constraint.py` — replaces
  `ck_users_role_owner` with `ck_users_role_person` (super admin has no church;
  every other user has `church_id` and `person_id`), with a pre-upgrade
  violation check.

## 3. Migration instructions

Prerequisites: backup the database, then run from `back_fasly` with the
project virtual environment and `DATABASE_URL` pointing at the target database.

```powershell
# 0. Backup first (example)
pg_dump -U postgres -Fc fasly_db > fasly_db_before_person.dump

# 1. Apply all migrations (0001 -> 0002 -> 0003)
python -m alembic upgrade head

# 2. Confirm
python -m alembic current
# expected: 0003 (head)
```

Notes:

- `python -m alembic` may return exit code 1 in PowerShell because INFO logs go
  to stderr; inspect the printed revision to judge success.
- `0002` keeps the legacy `users.teacher_id` / `users.boy_id` and
  `groups.teacher_id` / `groups.boy_id` columns. Do not drop them until every
  client/report is confirmed assignment-based.
- Downgrade is supported (`python -m alembic downgrade 0002` restores
  `ck_users_role_owner`), but it will fail once person-only accounts exist
  that have no legacy `teacher_id` / `boy_id`. Plan downgrades before creating
  such accounts.
- App startup no longer creates tables. Any fresh environment must run
  `alembic upgrade head` before starting the API.

## 4. API contract changes

Preserved:

- All existing endpoint paths, including `/boys`, `/teachers` and the Excel
  import/template/export routes.
- `teacher_id` / `boy_id` in `/auth/me` and user responses, because the
  frontend still reads them.
- Legacy role value in `users.role` / `UserResponse.role`.

Added:

- `GET /persons/directory` — compact picker payload (`id`, `church_id`,
  `full_name`, `phone`, `gender`, `roles`, `class_ids`).
- `UserResponse` / `/auth/me` fields:
  - `assignments` (active + inactive assignment rows with role/class),
  - `available_roles` (effective assignment role names),
  - `accessible_class_ids` (derived from active assignments).
- `PersonResponse.last_visit_date`.

Behavioral changes:

- Authorization uses active assignments. When the last active assignment is
  deactivated, the login loses its roles; staff endpoints return `403` and
  boy scope is empty.
- `GENERAL_ADMIN` scope comes from all assigned classes, not a single
  teacher row.
- A person may hold several assignments (e.g. `TEACHER` + `ADMIN`) without
  duplicating the person.
- Groups/subscriptions/trips are validated through assignment ids and
  `trip_assigns.target_type`; frontend-supplied `assignment_id` is never
  trusted without ownership/church/class/active checks.
- Roles in `user_assigns` are uppercase (`BOY`, `TEACHER`, `ADMIN`,
  `GENERAL_ADMIN`, `ABONA`); `RoleEnum` / `users.role` stay lowercase.

Breaking (documented, not removed):

- Any consumer that expected `users.role` alone to grant access will now be
  denied when the matching assignment is inactive.
- Any consumer that wrote assignment ids directly must send/expect the
  assignment-based fields; legacy ids remain accepted through the
  compatibility routers.

## 5. Test results

Environment: live local PostgreSQL, alembic `0003 (head)`. There is no
project test suite in the repository; verification used manual smoke scripts
(FastAPI `TestClient` + direct SQL checks).

- `python -m compileall -q app alembic` — OK.
- App boot — 172 routes, 106 OpenAPI paths.
- Unauthenticated: `/health` 200, `/` 200, `/openapi.json` 200,
  `/auth/me` 401.
- Super admin login — `/auth/me` 200, `/auth/users` 94 rows,
  `/persons` 93 rows, `/persons/directory` 93 rows, `/boys` / `/teachers` /
  `/groups` 200.
- Teacher login — `/auth/me` roles `['TEACHER']`, classes `[7]`;
  `/boys` 20 rows all in class 7; `/teachers` only own row.
- Church admin (`ABONA`) — `/boys` 40 rows and `/teachers` 4 rows, all within
  own church.
- Boy login — `/auth/me` roles `['BOY']`; `/boys` returns only own boy;
  `/teachers` returns an empty list; `/persons` returns own person.
- Inactive assignment — after deactivating the teacher assignment:
  `/auth/me` roles `[]`, `/boys` 403, `/teachers` 403; after reactivating:
  roles `['TEACHER']` and access restored.
- DB integrity at `0003`:
  - users 94, super admins 1, non-super users missing `person_id` 0,
  - persons 93, assignments 93, active assignments 93,
  - teacher users without teacher assignment 0,
  - groups / follow-ups / subscriptions / trips missing assignment ids 0,
  - no user missing `church_id`, no orphan/duplicate assignment,
  - no duplicate person phone.
- `ck_users_role_person` present; legacy `ck_users_role_owner` removed.

## 6. Remaining issues / risks

1. **Uncommitted work.** Everything is on `feature/person`; nothing is
   committed or pushed.
2. **Notification audience is transitional.** `app/core/notifications/jobs.py`
   still filters `users.role` and `users.teacher_id` to resolve push
   recipients. Legacy columns are kept in sync, so current behavior works, but
   recipient resolution is not fully assignment-driven yet.
3. **Some services still branch on `self.user.role`.** Central authorization
   (`scope_*`, `ensure_*`, `effective_role_enums`) is assignment-first, but
   presentation/scoping branches in subscription, follow-up, dashboard, task,
   trip, trip attendance, attendance, location and visit map still read
   `users.role` directly. Deactivating an assignment revokes list/detail
   access through the central layer; these branches should be migrated next
   for complete consistency.
4. **Push dependencies missing in `.venv`.** `cryptography` / `pywebpush` are
   not installed; imports are lazy so the API boots, but actually sending push
   notifications requires installing them.
5. **No automated regression suite.** Only manual smoke verification exists.
6. **Downgrade limit.** `0003 -> 0002` can fail after person-only accounts are
   created, because the old constraint expects legacy owner ids.

## 7. Suggested next step

Commit the refactor on `feature/person`, then migrate notification recipient
queries and the remaining direct `self.user.role` branches to
`effective_role_enums` / assignment joins, and add regression tests for:

- inactive assignment revokes access,
- multi-class `GENERAL_ADMIN`,
- teacher + admin dual assignment,
- servant-as-trip-participant (`boy_assignment_id` + `teacher_assignment_id`),
- cross-church rejection,
- group assign/unassign legacy id sync.
