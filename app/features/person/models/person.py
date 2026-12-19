from datetime import date

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import relationship

from app.db.database import Base
from app.models.enums import FATHER_ENUM_NAME, GENDER_ENUM_NAME, FatherEnum, GenderEnum

TABLE = "persons"


class Person(Base):
    """Unified person directory for boys, servants, and admins inside a church."""

    __tablename__ = TABLE
    __table_args__ = (
        UniqueConstraint("phone", name="uq_persons_phone"),
        UniqueConstraint("id", "church_id", name="uq_persons_id_church"),
        Index(
            "uq_persons_national_id",
            "national_id",
            unique=True,
            postgresql_where=text("national_id IS NOT NULL AND national_id <> ''"),
            sqlite_where=text("national_id IS NOT NULL AND national_id <> ''"),
        ),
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
    last_visit_date = Column(Date, nullable=True, index=True)
    note = Column(Text, nullable=True)
    issue_flag = Column(Boolean, nullable=False, default=False, index=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    church = relationship("Church", viewonly=True)
    user = relationship("User", back_populates="person", uselist=False)
    assignments = relationship(
        "UserAssignment",
        back_populates="person",
        overlaps="church",
        cascade="none"
    )

    @property
    def age(self) -> int | None:
        if self.birth_date is None:
            return None
        today = date.today()
        return (
            today.year
            - self.birth_date.year
            - ((today.month, today.day) < (self.birth_date.month, self.birth_date.day))
        )

    def __repr__(self) -> str:
        return f"<Person id={self.id} name={self.full_name!r} church={self.church_id}>"
