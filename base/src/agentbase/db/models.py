"""Example SQLAlchemy models — replace with real domain tables on hackathon day."""

from datetime import date

from sqlalchemy import Date, ForeignKey, Numeric, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Account(Base):
    """Illustrative example table — replace with real domain tables on hackathon day."""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[str] = mapped_column(String(50), unique=True)
    borrower_name: Mapped[str] = mapped_column(String(200))

    payments: Mapped[list["Payment"]] = relationship(back_populates="account")


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_fk: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    amount: Mapped[float] = mapped_column(Numeric(10, 2))
    paid_on: Mapped[date] = mapped_column(Date)

    account: Mapped["Account"] = relationship(back_populates="payments")
