from sqlalchemy import Column, Integer, String, Text

from app.db.database import Base

TABLE = "roles"


class Role(Base):
    """Lookup table for the roles an assignment may point at."""

    __tablename__ = TABLE

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), nullable=False, unique=True)
    description = Column(Text, nullable=True)

    def __repr__(self) -> str:
        return f"<Role id={self.id} name={self.name!r}>"
