from datetime import date

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    func,
)

from app.db.database import Base

TABLE = "plans"

#: Billing periods a plan can be sold on. A monthly package and a yearly
#: package are two separate rows, so each one has its own id.
MONTHLY = "monthly"
YEARLY = "yearly"
PERIODS = (MONTHLY, YEARLY)

PERIOD_LABELS = {MONTHLY: "شهري", YEARLY: "سنوي"}
PERIOD_MONTHS = {MONTHLY: 1, YEARLY: 12}


class Plan(Base):
    """One package the platform sells to a church.

    ``features`` holds catalogue keys (see ``catalog.FEATURES``),
    ``max_persons`` caps the rows a church may keep in ``persons``. The price
    is for one period: ``monthly`` or ``yearly``.
    """

    __tablename__ = TABLE
    __table_args__ = (
        Index("ix_plans_billing_period", "billing_period"),
    )

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False, index=True)
    code = Column(String(60), nullable=False, unique=True, index=True)
    billing_period = Column(String(16), nullable=False, default=MONTHLY, index=True)
    price = Column(Float, nullable=False, default=0)
    max_persons = Column(Integer, nullable=True)
    features = Column(JSON, nullable=False, default=list)
    description = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    @property
    def features_list(self) -> list[str]:
        return list(self.features or [])

    @property
    def period_label(self) -> str:
        return PERIOD_LABELS.get(self.billing_period, self.billing_period)

    @property
    def duration_months(self) -> int:
        return PERIOD_MONTHS.get(self.billing_period, 1)

    def expiry_after(self, start: date) -> date:
        """The expiry date when the plan is activated on ``start``.

        Calendar months, not 30-day blocks: 1/1 monthly expires on 1/2.
        """
        months = self.duration_months
        year = start.year + (start.month - 1 + months) // 12
        month = (start.month - 1 + months) % 12 + 1
        # Keep the day of month, clamped to the last day of the target month.
        day = start.day
        while True:
            try:
                return date(year, month, day)
            except ValueError:
                day -= 1

    def __repr__(self) -> str:
        return (
            f"<Plan id={self.id} name={self.name!r} "
            f"period={self.billing_period} price={self.price}>"
        )
