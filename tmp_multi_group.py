"""Temporary: check the checks list and multi-group membership."""

import os

from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import text

load_dotenv()

from app.db.database import engine  # noqa: E402
from app.main import app  # noqa: E402

with engine.begin() as conn:
    conn.execute(
        text("ALTER TABLE groups DROP CONSTRAINT IF EXISTS uq_groups_boy_assignment")
    )
    left = conn.execute(
        text(
            "select conname from pg_constraint where conrelid = 'groups'::regclass"
        )
    ).scalars().all()
print("constraints", left)

client = TestClient(app)
token = client.post(
    "/auth/login",
    data={"username": os.environ["ADMIN_PHONE"], "password": os.environ["ADMIN_PASSWORD"]},
).json()["access_token"]
h = {"Authorization": f"Bearer {token}"}

checks = client.get("/teacher-checks", headers=h)
print("checks", checks.status_code, len(checks.json() or []))
if checks.status_code == 200:
    print("first", {k: checks.json()[0][k] for k in ("teacher_id", "teacher_assignment_id", "class_id")})

# boys + servants of class 1, read off the group board itself
board = client.get("/groups", headers=h, params={"class_id": 1}).json()
boys = [row["boy_id"] for g in board["groups"] for row in g["boys"]] + [
    row["boy_id"] for row in board["unassigned"]
]
servants = board["groups"]
print("boys", len(boys), "servants", [s["teacher_id"] for s in servants])
if boys and len(servants) >= 2:
    a, b = servants[0]["teacher_id"], servants[1]["teacher_id"]
    boy = boys[0]
    for teacher in (a, b):
        r = client.post("/groups/assign", headers=h, json={"teacher_id": teacher, "boy_ids": [boy]})
        print("assign", teacher, r.status_code, r.json())
    mine = [
        s for s in client.get("/groups", headers=h, params={"class_id": 1}).json()["groups"]
        if any(x["boy_id"] == boy for x in s["boys"])
    ]
    print("groups holding the boy", [s["teacher_id"] for s in mine])
    r = client.post("/groups/unassign", headers=h, json={"boy_ids": [boy], "teacher_id": a})
    print("unassign one", r.status_code, r.json())
    still = [
        s["teacher_id"] for s in client.get("/groups", headers=h, params={"class_id": 1}).json()["groups"]
        if any(x["boy_id"] == boy for x in s["boys"])
    ]
    print("still in", still)
    r = client.post("/groups/unassign", headers=h, json={"boy_ids": [boy], "teacher_id": b})
    print("unassign rest", r.status_code, r.json())
