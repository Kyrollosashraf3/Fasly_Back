"""سجل الاعتراف الفعلي - أبونا بس اللي بيكتبه."""

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "visits"


class Visit(Base):
    """زيارة اعتراف واحدة.

    ``note`` حساس: مفيش في أي schema بيترد لغير الأب اللي كتب السجل.
    ``request_id`` فريد: الاعتراف المرتبط بحجز بيتسجل مرة واحدة بس، والاعتراف
    من غير حجز بيخليها ``NULL``.
    """

    __tablename__ = TABLE
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_visits_request_id"),
        Index("ix_visits_person_date", "person_id", "visit_date"),
        Index("ix_visits_father_date", "father_assignment_id", "visit_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    father_assignment_id = Column(
        Integer,
        ForeignKey("user_assigns.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    person_id = Column(
        Integer,
        ForeignKey("persons.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    visit_date = Column(Date, nullable=False, index=True)
    note = Column(Text, nullable=True)
    next_visit_date = Column(Date, nullable=True)
    request_id = Column(
        Integer,
        ForeignKey("visit_req.id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    father = relationship(
        "UserAssignment", foreign_keys=[father_assignment_id], viewonly=True
    )
    person = relationship("Person", foreign_keys=[person_id], viewonly=True)
    request = relationship("VisitReq", foreign_keys=[request_id], viewonly=True)

    def __repr__(self) -> str:
        return (
            f"<Visit id={self.id} father={self.father_assignment_id} "
            f"person={self.person_id} {self.visit_date}>"
        )
