"""طلبات حجز ميعاد الاعتراف (pending / approved / rejected / cancelled)."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base
from app.models.enums import VISIT_REQ_STATUS_ENUM_NAME, VisitReqStatus

TABLE = "visit_req"


class VisitReq(Base):
    """حجز واحد: شخص × أب × يوم × وقت × مدة.

    ``pending`` بيحجز الميعاد فورًا (يختفي من المتاح)، و``rejected``/``cancelled``
    بيرجّعوه. منع التداخل مضمون بقيد ``exclusion`` في الميجريشن، والخدمة بتلقط
    ``IntegrityError`` وترجّع 409 «الميعاد اتحجز».
    """

    __tablename__ = TABLE
    __table_args__ = (
        CheckConstraint(
            "minutes BETWEEN 5 AND 30", name="ck_visit_req_minutes"
        ),
        Index(
            "ix_visit_req_father_date_status",
            "father_assignment_id",
            "visit_date",
            "status",
        ),
        Index("ix_visit_req_person_date", "person_id", "visit_date"),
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
    requested_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    visit_date = Column(Date, nullable=False, index=True)
    visit_time = Column(Time, nullable=False)
    minutes = Column(Integer, nullable=False)
    status = Column(
        Enum(
            VisitReqStatus,
            name=VISIT_REQ_STATUS_ENUM_NAME,
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
        default=VisitReqStatus.PENDING,
        server_default=VisitReqStatus.PENDING.value,
        index=True,
    )
    #: الميعاد القديم لما أبونا/السكرتارية يوافقوا بعد تغيير الوقت.
    orig_visit_date = Column(Date, nullable=True)
    orig_visit_time = Column(Time, nullable=True)
    reject_reason = Column(Text, nullable=True)
    requested_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    responded_at = Column(DateTime(timezone=True), nullable=True)
    responded_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )

    father = relationship(
        "UserAssignment", foreign_keys=[father_assignment_id], viewonly=True
    )
    person = relationship("Person", foreign_keys=[person_id], viewonly=True)
    requester = relationship("User", foreign_keys=[requested_by], viewonly=True)
    responder = relationship("User", foreign_keys=[responded_by], viewonly=True)

    def __repr__(self) -> str:
        return (
            f"<VisitReq id={self.id} father={self.father_assignment_id} "
            f"person={self.person_id} {self.visit_date} {self.visit_time} "
            f"status={self.status}>"
        )
