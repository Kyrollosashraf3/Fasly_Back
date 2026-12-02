from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY

from app.db.database import Base
from app.models.enums import FATHER_ENUM_NAME, GENDER_ENUM_NAME, FatherEnum, GenderEnum

TABLE = "persons"


class Person(Base):
    """One person (boy or servant) with the shared columns of both directories.

    This table lives next to ``boys`` and ``teachers``; it is intentionally not
    linked to either one. A login may point at one row through
    ``users.person_id``. Every row belongs to one church, and the phone is the
    one global handle - the same rule as every other person lookup in the app.
    """

    __tablename__ = TABLE
    __table_args__ = (
        UniqueConstraint("phone", name="uq_persons_phone"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    full_name = Column(String(255), nullable=False, index=True)
    gender = Column(
        Enum(
            GenderEnum,
            name=GENDER_ENUM_NAME,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=True,
    )
    birth_date = Column(Date, nullable=True)
    phone = Column(String(50), nullable=True, index=True)
    phone_2 = Column(String(50), nullable=True)
    zone = Column(String(255), nullable=True)
    address = Column(Text, nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    father_name = Column(
        Enum(
            FatherEnum,
            name=FATHER_ENUM_NAME,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=True,
    )
    national_id = Column(String(20), nullable=True)
    skills = Column(ARRAY(String(50)), nullable=True)
    note = Column(Text, nullable=True)
    issue_flag = Column(Boolean, nullable=True, default=False)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    def __repr__(self) -> str:
        return f"<Person id={self.id} name={self.full_name!r} church={self.church_id}>"
