"""Principals and permissions: who is making a request and what they may do.

A *principal* is resolved per request from the session cookie. There are signed-in users (``kind='user'``, role
admin or viewer) and guests (``kind='guest'``): a real guest session has no account (``user`` is None, ``guest_id``
is set), while an admin's "View as guest" is a user principal with the guest role. ``kind='display'`` (kiosk
screens, phase 5) is reserved: add a role below and a resolver in ``backend.auth.get_principal`` (it dispatches on
the session's ``kind`` claim); routes need no change because they only ask for permissions.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.models import User

# Permission names (routes ask for these via backend.auth.require_permission)
WATCH = "watch"  # channels, guide, start/stop own streams, device info (no addresses)
FAVORITES = "favorites"  # account-level favourites
PLAYLISTS = "playlists"  # personal M3U/XMLTV links ("Other apps")
STREAMS = "streams"  # the "My streams" list
ACCOUNT = "account"  # password (2FA later)
PREFERENCES = "preferences"  # device preferences (kept on the device)
DEVICE_INFO = "device_info"  # tuner/device status, app version, general settings (never addresses for non-admins)
ADMIN = "admin"  # devices, users, settings, backups, diagnostics ...

_VIEWER = frozenset({WATCH, FAVORITES, PLAYLISTS, STREAMS, ACCOUNT, PREFERENCES, DEVICE_INFO})
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": _VIEWER | {ADMIN},
    "viewer": _VIEWER,
    "guest": frozenset({WATCH, PREFERENCES}),
}
# Roles an admin may impersonate with "View as".
VIEW_AS_ROLES = ("viewer", "guest")


@dataclass
class Principal:
    kind: str  # 'user' | 'guest' | (reserved) 'display'
    role: str  # effective role: decides the permissions
    user: User | None = None  # the signed-in account (always the real one, also while viewing as)
    view_as: str | None = None  # set while an admin is viewing as another role
    permissions: frozenset[str] = field(default_factory=frozenset)
    guest_id: str | None = None  # a real guest session (no account)
    ip: str = ""  # client address of a guest session (shown to admins)
    ha_id: str | None = None  # Home Assistant user id when signed in by Home Assistant Ingress
    sso: bool = False  # the session was started with single sign-on (the provider did the second factor)

    @property
    def is_guest_session(self) -> bool:
        """A real guest (not an admin previewing the guest role): their streams yield to signed-in users."""
        return self.guest_id is not None

    @property
    def is_admin(self) -> bool:
        return ADMIN in self.permissions

    @property
    def username(self) -> str:
        """Owner key of this principal's streams: the account name, or ``guest:<id>`` for a guest session."""
        if self.user:
            return self.user.username
        return f"guest:{self.guest_id}" if self.guest_id else ""

    def can(self, permission: str) -> bool:
        return permission in self.permissions


def principal_for(user: User, view_as: str | None = None, sso: bool = False) -> Principal:
    role = view_as or user.role
    kind = "guest" if role == "guest" else "user"
    return Principal(
        kind=kind, role=role, user=user, view_as=view_as, permissions=ROLE_PERMISSIONS.get(role, frozenset()), sso=sso
    )


def guest_principal(guest_id: str, ip: str = "") -> Principal:
    return Principal(kind="guest", role="guest", guest_id=guest_id, ip=ip, permissions=ROLE_PERMISSIONS["guest"])
