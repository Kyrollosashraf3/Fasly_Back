"""Seeds the platform super admin, default classes, and church admins (abona)."""

import json
import re
from datetime import date

from app.config.logger import get_logger
from app.config.settings import settings
from app.core.auth.security import get_password_hash
from app.core.data.common import default_church_id, normalise_phone
from app.db.database import SessionLocal
from app.features.church.models.church import Church
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.school_class.schemas.school_class import CLASS_NAMES
from app.features.user.models.user import User
from app.features.user.schemas.user import PHONE_PATTERN
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum

logger = get_logger(__name__)

DEFAULT_CLASS_NAMES = CLASS_NAMES[:6]


def current_academic_year(today: date | None = None) -> str:
    """Current service year as a Coptic number (``1743``)."""
    today = today or date.today()
    return str(
        today.year - 283 if (today.month, today.day) >= (9, 11) else today.year - 284
    )


def ensure_default_classes() -> None:
    """Seed the six default classes once when the classes table is empty."""
    db = SessionLocal()
    try:
        if db.query(SchoolClass.id).first() is not None:
            return
        church_id = default_church_id(db)
        year = current_academic_year()
        for name in DEFAULT_CLASS_NAMES:
            db.add(SchoolClass(name=name, academic_year=year, church_id=church_id))
        db.commit()
        logger.info(
            "Seeded %d default classes for %s (church id=%d)",
            len(DEFAULT_CLASS_NAMES),
            year,
            church_id,
        )
    except Exception:
        db.rollback()
        logger.exception("Failed to seed default classes")
        raise
    finally:
        db.close()


def _bootstrap_phone() -> str | None:
    raw = settings.ADMIN_PHONE
    if not raw:
        return None
    phone = str(normalise_phone(str(raw).strip()))
    return phone if re.fullmatch(PHONE_PATTERN, phone) else None


def ensure_bootstrap_admin() -> None:
    """Create or restore the platform owner (super_admin) without fake assignments."""
    if not settings.ADMIN_PHONE:
        logger.info("Bootstrap admin skipped (ADMIN_PHONE not set)")
        return

    phone = _bootstrap_phone()
    if phone is None:
        logger.warning(
            "Bootstrap admin skipped (ADMIN_PHONE '%s' is not a phone)",
            settings.ADMIN_PHONE,
        )
        return

    db = SessionLocal()
    try:
        existing = db.query(User).filter(User.phone == phone).first()
        if existing is not None:
            changed = False
            if existing.role != RoleEnum.SUPER_ADMIN:
                existing.role = RoleEnum.SUPER_ADMIN
                changed = True
            if existing.church_id is not None:
                existing.church_id = None
                changed = True
            if changed:
                db.commit()
                logger.info(
                    "Bootstrap admin restored to super_admin: %s (id=%d)",
                    phone,
                    existing.id,
                )
            return

        if not settings.ADMIN_PASSWORD:
            logger.info("Bootstrap admin creation skipped (ADMIN_PASSWORD not set)")
            return

        admin = User(
            phone=phone,
            password_hash=get_password_hash(settings.ADMIN_PASSWORD),
            role=RoleEnum.SUPER_ADMIN,
            church_id=None,
            person_id=None,
        )
        db.add(admin)
        db.commit()
        db.refresh(admin)
        logger.info("Bootstrap super admin created: %s (id=%d)", phone, admin.id)
    except Exception:
        db.rollback()
        logger.exception("Failed to create bootstrap admin")
        raise
    finally:
        db.close()


def _seed_church_id(db, entry: dict) -> int:
    church_id = entry.get("church_id")
    if church_id is not None:
        return int(church_id)
    name = entry.get("church") or entry.get("church_name")
    if name:
        church = db.query(Church).filter(Church.name == str(name).strip()).first()
        if church is not None:
            return church.id
        logger.warning(
            "Church seed %r not found for %r; using the default church",
            name,
            entry.get("phone"),
        )
    return default_church_id(db)


def ensure_seeded_super_admins() -> None:
    """Create church admins (abona) as Person + ABONA UserAssignment + User."""
    raw = settings.SEED_SUPER_ADMINS_JSON
    if not raw:
        logger.info("Church-admin seed skipped (SEED_SUPER_ADMINS_JSON not set)")
        return
    try:
        entries = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning(
            "Church-admin seed skipped (SEED_SUPER_ADMINS_JSON is not valid JSON)"
        )
        return
    if not isinstance(entries, list) or not entries:
        logger.info("Church-admin seed skipped (empty list)")
        return

    db = SessionLocal()
    owner_phone = _bootstrap_phone()
    try:
        abona_role = db.query(Role).filter(Role.name == "ABONA").first()
        if abona_role is None:
            abona_role = Role(name="ABONA", description="Church amin")
            db.add(abona_role)
            db.flush()

        for entry in entries:
            name = str(entry.get("name") or "").strip()
            phone = entry.get("phone")
            if not name or not phone:
                continue
            phone = str(normalise_phone(phone))
            if not re.fullmatch(PHONE_PATTERN, phone):
                continue
            if owner_phone is not None and phone == owner_phone:
                continue

            church_id = _seed_church_id(db, entry)

            person = db.query(Person).filter(Person.phone == phone).first()
            if person is None:
                person = Person(
                    church_id=church_id,
                    full_name=name,
                    phone=phone,
                )
                db.add(person)
                db.flush()

            assignment = (
                db.query(UserAssignment)
                .filter(
                    UserAssignment.person_id == person.id,
                    UserAssignment.role_id == abona_role.id,
                    UserAssignment.church_id == person.church_id,
                    UserAssignment.class_id.is_(None),
                )
                .first()
            )
            if assignment is None:
                db.add(
                    UserAssignment(
                        church_id=person.church_id,
                        person_id=person.id,
                        role_id=abona_role.id,
                        class_id=None,
                        is_active=True,
                    )
                )
            elif not assignment.is_active:
                assignment.is_active = True

            user = db.query(User).filter(User.phone == phone).first()
            if user is None:
                db.add(
                    User(
                        phone=phone,
                        role=RoleEnum.ABONA,
                        church_id=person.church_id,
                        person_id=person.id,
                    )
                )
            else:
                if user.role == RoleEnum.SUPER_ADMIN and user.person_id is not None:
                    user.role = RoleEnum.ABONA
                    user.church_id = person.church_id
                if user.person_id is None:
                    user.person_id = person.id
                if user.church_id is None and user.role != RoleEnum.SUPER_ADMIN:
                    user.church_id = person.church_id

        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to seed church admins")
        raise
    finally:
        db.close()


ensure_seeded_church_admins = ensure_seeded_super_admins
