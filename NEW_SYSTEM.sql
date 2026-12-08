-- Apply once after the application has run create_all() for the visit tables.

CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TYPE role_enum ADD VALUE IF NOT EXISTS 'assistant';
ALTER TYPE role_enum ADD VALUE IF NOT EXISTS 'inventory_assistant';

SELECT setval(
    pg_get_serial_sequence('roles', 'id'),
    GREATEST(COALESCE((SELECT MAX(id) FROM roles), 1), 1)
);

ALTER TABLE visit_time_sheet
    ADD CONSTRAINT ex_visit_slots_no_overlap
    EXCLUDE USING gist (
        father_assignment_id WITH =,
        tsrange(date + time_from, date + time_to, '[)') WITH &&
    );

ALTER TABLE visit_req
    ADD CONSTRAINT ex_visit_req_no_overlap
    EXCLUDE USING gist (
        father_assignment_id WITH =,
        tsrange(
            visit_date + visit_time,
            visit_date + visit_time + make_interval(mins => minutes),
            '[)'
        ) WITH &&
    )
    WHERE (status IN ('pending', 'approved'));
