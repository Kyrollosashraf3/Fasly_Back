"""النوافذ اللي أبونا بيقعد فيها للاعتراف في يوم معين."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Time,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "visit_time_sheet"


class VisitTimeSheet(Base):
    """يوم واحد × أب واحد × فترة (من/إلى).

    النافذة مالهاش صف كنيسة: الكنيسة بتتقرأ من تعيين الأب في ``user_assigns``،
    والتداخل بين نوافذ نفس الأب ممنوع بقيد ``exclusion`` في الميجريشن.
    """

    __tablename__ = TABLE
    __table_args__ = (
        CheckConstraint("time_to > time_from", name="ck_visit_time_sheet_range"),
        Index(
            "ix_visit_time_sheet_father_date",
            "father_assignment_id",
            "date",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    father_assignment_id = Column(
        Integer,
        ForeignKey("user_assigns.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    date = Column(Date, nullable=False, index=True)
    time_from = Column(Time, nullable=False)
    time_to = Column(Time, nullable=False)
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    father = relationship(
        "UserAssignment", foreign_keys=[father_assignment_id], viewonly=True
    )
    creator = relationship("User", foreign_keys=[created_by], viewonly=True)

    def __repr__(self) -> str:
        return (
            f"<VisitTimeSheet id={self.id} father={self.father_assignment_id} "
            f"{self.date} {self.time_from}-{self.time_to}>"
        )
