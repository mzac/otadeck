from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(256), nullable=False)
    # "admin" (manage device + users) or "viewer" (watch only)
    role: Mapped[str] = mapped_column(String(32), default="viewer", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Forces a password change on next login (first-run admin/admin).
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Secret key in this user's M3U/XMLTV/stream URLs for external players.
    # NULL = playlists turned off. Regenerating it revokes every old link.
    playlist_key: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    # JSON blob of per-user preferences (favourites, etc.)
    preferences: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Two-factor sign-in (TOTP). The secret is encrypted with a key derived from the instance secret; while
    # totp_enabled is false a stored secret is a pending setup. Recovery codes are a JSON list of keyed hashes.
    totp_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    totp_last_step: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    recovery_codes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )


class OidcIdentity(Base):
    """A person's account at a single sign-on provider: (issuer, subject) -> TunerDeck user."""

    __tablename__ = "oidc_identities"
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_oidc_issuer_subject"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    issuer: Mapped[str] = mapped_column(String(512), nullable=False)
    subject: Mapped[str] = mapped_column(String(256), nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
