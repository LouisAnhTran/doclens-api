import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
        }
    )


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


def _ref(target: str) -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey(target, ondelete="CASCADE"))


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _id()
    google_id: Mapped[str] = mapped_column(Text, unique=True)
    email: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = _id()
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    user_id: Mapped[uuid.UUID] = _ref("users.id")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index(None, "user_id"),)


class DailyUsage(Base):
    """Kept apart from documents, so deleting a model does not reset the daily limit."""

    __tablename__ = "daily_usage"
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    count: Mapped[int] = mapped_column(Integer)


class Model(Base):
    __tablename__ = "models"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = _ref("users.id")
    name: Mapped[str] = mapped_column(Text)
    sample_file_key: Mapped[str | None] = mapped_column(Text)
    sample_mime_type: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    fields: Mapped[list["Field"]] = relationship(
        order_by="Field.position", cascade="all, delete-orphan", passive_deletes=True
    )
    __table_args__ = (Index(None, "user_id"),)


class Field(Base):
    __tablename__ = "fields"
    id: Mapped[uuid.UUID] = _id()
    model_id: Mapped[uuid.UUID] = _ref("models.id")
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    type: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        UniqueConstraint("model_id", "name"),
        UniqueConstraint("model_id", "position"),
        CheckConstraint("position BETWEEN 1 AND 8", name="position"),
        CheckConstraint("type IN ('text','number','date','boolean')", name="type"),
    )


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[uuid.UUID] = _id()
    model_id: Mapped[uuid.UUID] = _ref("models.id")
    file_name: Mapped[str] = mapped_column(Text)
    file_key: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    page_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _now()
    __table_args__ = (Index(None, "model_id"),)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = _id()
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(Text, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    queued_at: Mapped[datetime] = _now()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index(None, "status", "queued_at"),
        CheckConstraint("status IN ('queued','processing','completed','failed')", name="status"),
    )
