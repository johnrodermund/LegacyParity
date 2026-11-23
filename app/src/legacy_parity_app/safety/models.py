"""Safety tables, on the core's metadata. The core never reads them."""

from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from legacy_parity.core.models import Base, identity


class Hold(Base):
    """An action stored for a person, instead of run. Release runs it; reject drops it."""

    __tablename__ = "safety_hold"
    id: Mapped[int] = identity()
    order_id: Mapped[int] = mapped_column(ForeignKey("order_header.id"))
    rule_id: Mapped[str]
    code: Mapped[str]
    action: Mapped[str]  # a Guard method
    args: Mapped[dict] = mapped_column(JSON)  # decimals as text
    status: Mapped[str] = mapped_column(default="pending")
    requested_by: Mapped[str]
    decided_by: Mapped[str | None]
    result: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    __table_args__ = (CheckConstraint("status IN ('pending', 'released', 'rejected')"),)
