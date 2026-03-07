"""
Database models for FX fee data using SQLAlchemy ORM.
Stores exchange rates, fees, and metadata scraped from FX providers.
"""

from datetime import datetime, timezone
from sqlalchemy import (
    create_engine, Column, Integer, String, Float,
    DateTime, Text, UniqueConstraint, Index
)
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy import event


class Base(DeclarativeBase):
    pass


class FXRate(Base):
    """
    Stores a single FX rate + fee quote from a provider at a point in time.
    """
    __tablename__ = "fx_rates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    provider = Column(String(64), nullable=False, index=True)         # e.g. "Wise", "XE"
    from_currency = Column(String(8), nullable=False, index=True)     # e.g. "GBP"
    to_currency = Column(String(8), nullable=False, index=True)       # e.g. "USD"
    send_amount = Column(Float, nullable=False)                       # amount in from_currency
    receive_amount = Column(Float, nullable=True)                     # amount in to_currency
    exchange_rate = Column(Float, nullable=True)                      # mid-market or offered rate
    fee_fixed = Column(Float, nullable=True)                          # fixed fee in from_currency
    fee_percentage = Column(Float, nullable=True)                     # percentage fee (0-100)
    total_fee = Column(Float, nullable=True)                          # total fee in from_currency
    fee_currency = Column(String(8), nullable=True)                   # currency of the fee
    delivery_time = Column(String(128), nullable=True)                # e.g. "1-2 business days"
    raw_data = Column(Text, nullable=True)                            # raw JSON/HTML for debugging
    scraped_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    error = Column(Text, nullable=True)                               # error message if scrape failed

    __table_args__ = (
        Index("ix_provider_pair_amount", "provider", "from_currency", "to_currency", "send_amount"),
    )

    def __repr__(self):
        return (
            f"<FXRate {self.provider} {self.from_currency}->{self.to_currency} "
            f"send={self.send_amount} rate={self.exchange_rate} fee={self.total_fee}>"
        )

    def to_dict(self):
        return {
            "id": self.id,
            "provider": self.provider,
            "from_currency": self.from_currency,
            "to_currency": self.to_currency,
            "send_amount": self.send_amount,
            "receive_amount": self.receive_amount,
            "exchange_rate": self.exchange_rate,
            "fee_fixed": self.fee_fixed,
            "fee_percentage": self.fee_percentage,
            "total_fee": self.total_fee,
            "fee_currency": self.fee_currency,
            "delivery_time": self.delivery_time,
            "scraped_at": self.scraped_at.isoformat() if self.scraped_at else None,
            "error": self.error,
        }


class MidMarketRate(Base):
    """
    Stores the interbank / mid-market rate for a currency pair (reference point).
    """
    __tablename__ = "mid_market_rates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    from_currency = Column(String(8), nullable=False, index=True)
    to_currency = Column(String(8), nullable=False, index=True)
    rate = Column(Float, nullable=False)
    source = Column(String(64), nullable=False, default="wise_api")
    scraped_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    def __repr__(self):
        return f"<MidMarketRate {self.from_currency}->{self.to_currency} {self.rate}>"


def get_engine(db_url: str = "sqlite:///fx_fees.db"):
    engine = create_engine(db_url, echo=False)
    Base.metadata.create_all(engine)
    return engine


def get_session(engine) -> Session:
    return Session(engine)
