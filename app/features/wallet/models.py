"""نماذج الطايو: محفظة الولد، حركات المحفظة، حد الفصل، وطايو الفرق."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.db.database import Base


class BoyWallet(Base):
    """محفظة الولد: رصيد بالطايو يكمل معاه من فصل لفصل ومن سنة لسنة."""

    __tablename__ = "boy_wallets"
    __table_args__ = (
        UniqueConstraint("church_id", "person_id", name="uq_boy_wallets_church_person"),
        Index("ix_boy_wallets_person_id", "person_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    person_id = Column(
        Integer,
        ForeignKey("persons.id", ondelete="RESTRICT"),
        nullable=False,
    )
    balance = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class WalletTransaction(Base):
    """حركة على محفظة ولد: إضافة (+) أو خصم (-)."""

    __tablename__ = "wallet_transactions"
    __table_args__ = (
        Index("ix_wallet_transactions_person_id", "person_id"),
        Index("ix_wallet_transactions_budget_id", "budget_id"),
        Index("ix_wallet_transactions_service_year_id", "service_year_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    wallet_id = Column(
        Integer,
        ForeignKey("boy_wallets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    person_id = Column(
        Integer,
        ForeignKey("persons.id", ondelete="RESTRICT"),
        nullable=False,
    )
    class_id = Column(Integer, nullable=True, index=True)
    service_year_id = Column(
        Integer,
        ForeignKey("service_years.id", ondelete="SET NULL"),
        nullable=True,
    )
    budget_id = Column(
        Integer,
        ForeignKey("class_token_budgets.id", ondelete="SET NULL"),
        nullable=True,
    )
    amount = Column(Integer, nullable=False)
    kind = Column(String(32), nullable=False, index=True)
    ref_type = Column(String(32), nullable=True)
    ref_id = Column(Integer, nullable=True)
    note = Column(Text, nullable=True)
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    creator = relationship("User", foreign_keys=[created_by], viewonly=True)


class ClassTokenBudget(Base):
    """حد الطايو السنوي الذي يحدده أمين المرحلة لكل فصل."""

    __tablename__ = "class_token_budgets"
    __table_args__ = (
        UniqueConstraint(
            "church_id",
            "class_id",
            "service_year_id",
            name="uq_class_token_budgets_church_class_year",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    class_id = Column(
        Integer,
        ForeignKey("school_classes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    service_year_id = Column(
        Integer,
        ForeignKey("service_years.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    limit_amount = Column(Integer, nullable=False, default=0)
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class TeamTokenEntry(Base):
    """حركة طايو فريق: الطايو ده للفريق مش لولد، وبينتهي بنهاية السنة."""

    __tablename__ = "team_token_entries"
    __table_args__ = (
        Index("ix_team_token_entries_team_year", "team_id", "service_year_id"),
        Index("ix_team_token_entries_budget_id", "budget_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    class_id = Column(
        Integer,
        ForeignKey("school_classes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    team_id = Column(
        Integer,
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    service_year_id = Column(
        Integer,
        ForeignKey("service_years.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    budget_id = Column(
        Integer,
        ForeignKey("class_token_budgets.id", ondelete="SET NULL"),
        nullable=True,
    )
    amount = Column(Integer, nullable=False)
    kind = Column(String(32), nullable=False, default="award")
    note = Column(Text, nullable=True)
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    team = relationship("Team", viewonly=True)
    creator = relationship("User", foreign_keys=[created_by], viewonly=True)
