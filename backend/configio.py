"""Config export and import: a versioned JSON file with settings and users.

Never exported: the login secret, playlist keys, the single sign-on client secret, two-factor secrets and
recovery codes. Password hashes are included only when the admin asks for them.
"""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import backup as backup_mod
from backend import config, oidc
from backend.auth import hash_password
from backend.models import OidcIdentity, User
from backend.settings_store import _DEFAULTS as APP_KEYS
from backend.settings_store import load_settings, save_settings

FORMAT = "otadeck-config"
LEGACY_FORMAT = "tunerdeck-config"  # files exported before the rename to OTADeck are still accepted
VERSION = 1
ROLES = ("admin", "viewer")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")
HASH_RE = re.compile(r"^\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}$")  # bcrypt, as hash_password writes
OIDC_KEYS = tuple(k for k in oidc.STORED if k != "client_secret")
MODES = ("merge", "replace")


class ConfigError(ValueError):
    """The file can't be used (message is for the admin)."""


def _iso(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="seconds") if dt else None


def _prefs(user: User) -> dict:
    try:
        data = json.loads(user.preferences) if user.preferences else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def export_config(db: AsyncSession, include_password_hashes: bool = False) -> dict:
    app = await load_settings(db)
    sso = await oidc.load_oidc(db)
    app_values = {k: getattr(app, k) for k in APP_KEYS}
    sso_values = {k: getattr(sso, k) for k in OIDC_KEYS}
    users = (await db.execute(select(User).order_by(User.id))).scalars().all()
    idents = (await db.execute(select(OidcIdentity).order_by(OidcIdentity.id))).scalars().all()
    out_users = []
    for u in users:
        prefs = _prefs(u)
        favorites = prefs.pop("favorites", [])
        entry: dict = {
            "username": u.username,
            "role": u.role,
            "is_active": u.is_active,
            "preferences": prefs,
            "favorites": favorites if isinstance(favorites, list) else [],
            "created_at": _iso(u.created_at),
            "oidc_identities": [{"issuer": i.issuer, "subject": i.subject} for i in idents if i.user_id == u.id],
        }
        if include_password_hashes:
            entry["password_hash"] = u.hashed_password
        out_users.append(entry)
    return {
        "format": FORMAT,
        "version": VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "app_version": config.VERSION,
        "includes_password_hashes": include_password_hashes,
        "settings": {"app": app_values, "sign_in": sso_values},
        "users": out_users,
    }


def export_filename() -> str:
    return f"otadeck-config-{backup_mod.timestamp()}.json"


def _ver(text: str) -> tuple[int, ...] | None:
    m = re.match(r"^v?(\d+(?:\.\d+)*)", text or "")
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


@dataclass
class Plan:
    mode: str
    overwrite: bool
    warnings: list[str] = field(default_factory=list)
    can_apply: bool = True
    users_add: list[str] = field(default_factory=list)
    users_update: list[str] = field(default_factory=list)
    users_keep: list[str] = field(default_factory=list)
    users_remove: list[str] = field(default_factory=list)
    users_protected: list[str] = field(default_factory=list)
    users_skipped: list[str] = field(default_factory=list)
    settings_change: list[dict] = field(default_factory=list)
    settings_skipped: list[dict] = field(default_factory=list)
    # username -> (entry from file, existing user or None); not part of the preview
    work: dict = field(default_factory=dict, repr=False)
    app_updates: dict = field(default_factory=dict, repr=False)
    sso_updates: dict = field(default_factory=dict, repr=False)

    def preview(self) -> dict:
        return {
            "mode": self.mode,
            "overwrite_users": self.overwrite,
            "can_apply": self.can_apply,
            "warnings": self.warnings,
            "users": {
                "add": self.users_add,
                "update": self.users_update,
                "keep": self.users_keep,
                "remove": self.users_remove,
                "protected": self.users_protected,
                "skipped": self.users_skipped,
                "new_without_password": [n for n in self.users_add if not self.work[n][0].get("password_hash")],
            },
            "settings": {"change": self.settings_change, "skipped": self.settings_skipped},
        }


def _validate(data: object) -> dict:
    if not isinstance(data, dict) or data.get("format") not in (FORMAT, LEGACY_FORMAT):
        raise ConfigError("This is not an OTADeck config file.")
    if not isinstance(data.get("users", []), list) or not isinstance(data.get("settings", {}), dict):
        raise ConfigError("The file is damaged (users or settings have the wrong shape).")
    return data


def _type_ok(current: object, value: object) -> bool:
    """A setting from the file must have the same shape as the current one (a crafted file can't smuggle in
    objects, huge numbers as text, or lists where a switch belongs)."""
    if isinstance(current, bool):
        return isinstance(value, bool)
    if isinstance(current, int):
        return isinstance(value, int) and not isinstance(value, bool) and -(2**31) < value < 2**31
    if isinstance(current, list):
        return isinstance(value, list) and len(value) <= 64 and all(isinstance(v, str) and len(v) <= 512 for v in value)
    return isinstance(value, str) and len(value) <= 4096


def _setting_label(group: str, key: str) -> str:
    return key if group == "app" else f"sign-in: {key}"


def _norm(value: object) -> object:
    return value if not isinstance(value, list) else [str(v) for v in value]


async def make_plan(
    db: AsyncSession, data: object, mode: str = "merge", overwrite: bool = False, importer_id: int | None = None
) -> Plan:
    if mode not in MODES:
        raise ConfigError("mode must be merge or replace")
    data = _validate(data)
    # Replace also brings matching users in line with the file.
    plan = Plan(mode=mode, overwrite=overwrite or mode == "replace")
    version = data.get("version")
    if not isinstance(version, int) or version != VERSION:
        plan.can_apply = False
        plan.warnings.append(
            f"This file has format version {version!r}; this OTADeck understands version {VERSION}. "
            "Export it again from a matching OTADeck."
        )
    theirs, ours = _ver(str(data.get("app_version", ""))), _ver(config.VERSION)
    if theirs and ours and theirs > ours:
        plan.warnings.append(
            f"The file was exported by a newer OTADeck ({data.get('app_version')}; this is {config.VERSION}). "
            "Some settings may be ignored."
        )

    # Settings
    app = await load_settings(db)
    sso = await oidc.load_oidc(db)
    sections = data.get("settings") or {}
    for group, section, current, locked, target in (
        ("app", sections.get("app"), app, set(app.locked), plan.app_updates),
        ("sign_in", sections.get("sign_in"), sso, set(sso.locked), plan.sso_updates),
    ):
        if not isinstance(section, dict):
            continue
        keys = APP_KEYS if group == "app" else OIDC_KEYS
        for key, value in section.items():
            if key not in keys:
                continue
            if key == "hdhomerun_hosts":
                is_locked = "hdhomerun_hosts" in locked
            else:
                is_locked = key in locked
            if _norm(getattr(current, key, None)) == _norm(value):
                continue
            item = {"key": _setting_label(group, key), "from": getattr(current, key, None), "to": value}
            if not _type_ok(getattr(current, key, None), value):
                plan.settings_skipped.append({**item, "reason": "the value in the file has the wrong type"})
                plan.warnings.append(f"Skipped the setting {_setting_label(group, key)}: wrong type in the file.")
                continue
            if is_locked:
                plan.settings_skipped.append({**item, "reason": "pinned by an environment variable"})
            else:
                plan.settings_change.append(item)
                target[key] = value

    # Users
    existing = {u.username: u for u in (await db.execute(select(User).order_by(User.id))).scalars().all()}
    file_users: dict[str, dict] = {}
    for entry in data.get("users", []):
        name = entry.get("username") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not USERNAME_RE.match(name):
            plan.users_skipped.append(str(name))
            plan.warnings.append(f"Skipped a user with an unusable name: {name!r}.")
            continue
        if entry.get("role") not in ROLES:
            plan.users_skipped.append(name)
            plan.warnings.append(f"Skipped {name}: role must be admin or viewer.")
            continue
        h = entry.get("password_hash")
        if h is not None and not (isinstance(h, str) and HASH_RE.match(h)):
            plan.warnings.append(f"{name}: the password hash is not valid and was ignored.")
            entry = {**entry, "password_hash": None}
        file_users[name] = entry

    importer = next((u for u in existing.values() if u.id == importer_id), None)
    for name, entry in file_users.items():
        user = existing.get(name)
        if user is None:
            plan.users_add.append(name)
        elif importer is not None and user.id == importer.id:
            plan.users_protected.append(name)  # the signed-in admin keeps their own account as it is
        elif plan.overwrite:
            plan.users_update.append(name)
        else:
            plan.users_keep.append(name)
        plan.work[name] = (entry, user)

    removing: list[str] = []
    if mode == "replace":
        for name, user in existing.items():
            if name in file_users:
                continue
            if importer is not None and user.id == importer.id:
                plan.users_protected.append(name)
            else:
                removing.append(name)

    # There must always be an active admin afterwards.
    def active_admin(name: str) -> bool:
        if name in removing:
            return False
        if name in plan.users_add or name in plan.users_update:
            e = plan.work[name][0]
            return e["role"] == "admin" and bool(e.get("is_active", True))
        u = existing.get(name)
        return bool(u and u.role == "admin" and u.is_active)

    names = set(existing) | set(plan.users_add)
    if not any(active_admin(n) for n in names):
        for name, user in existing.items():
            if user.role == "admin" and user.is_active:
                if name in removing:
                    removing.remove(name)
                if name in plan.users_update:
                    plan.users_update.remove(name)
                    plan.users_keep.append(name)
                if name not in plan.users_protected:
                    plan.users_protected.append(name)
        plan.warnings.append("The file would leave no active admin, so the current admins were kept as they are.")
    plan.users_remove = removing
    return plan


@dataclass
class ApplyResult:
    backup: str | None
    added: list[str]
    updated: list[str]
    removed: list[str]
    new_passwords: list[dict]
    settings_changed: list[str]
    guests_disabled: bool = False


async def apply_import(
    db: AsyncSession, data: object, mode: str = "merge", overwrite: bool = False, importer_id: int | None = None
) -> ApplyResult:
    plan = await make_plan(db, data, mode, overwrite, importer_id)
    if not plan.can_apply:
        raise ConfigError(plan.warnings[0] if plan.warnings else "This file can't be imported.")
    was_guests = (await load_settings(db)).guest_access
    backup = None
    if Path(config.DATABASE_PATH).exists():
        backup = backup_mod.create_backup(
            Path(config.DATA_DIR) / "backups" / f"pre-import-{backup_mod.timestamp()}.zip"
        )

    if plan.app_updates:
        await save_settings(db, plan.app_updates)
    if plan.sso_updates:
        await oidc.save_oidc(db, plan.sso_updates)
    guests_disabled = False
    if was_guests and not (await load_settings(db)).guest_access:
        from backend.settings_store import bump_guest_epoch

        await bump_guest_epoch(db)
        guests_disabled = True

    existing = {u.username: u for u in (await db.execute(select(User))).scalars().all()}
    new_passwords: list[dict] = []
    for name in plan.users_remove:
        user = existing[name]
        await db.execute(delete(OidcIdentity).where(OidcIdentity.user_id == user.id))
        await db.delete(user)
    for name in plan.users_add + plan.users_update:
        entry, user = plan.work[name]
        prefs = entry.get("preferences") if isinstance(entry.get("preferences"), dict) else {}
        favs = entry.get("favorites")
        if isinstance(favs, list):
            prefs = {**prefs, "favorites": [str(f) for f in favs][:500]}
        if user is None:
            user = User(username=name, role=entry["role"])
            if entry.get("password_hash"):
                user.hashed_password = entry["password_hash"]
            else:
                one_time = secrets.token_urlsafe(9)
                user.hashed_password = hash_password(one_time)
                user.must_change_password = True
                new_passwords.append({"username": name, "password": one_time})
            db.add(user)
        else:
            user.role = entry["role"]
            if entry.get("password_hash") and entry["password_hash"] != user.hashed_password:
                user.hashed_password = entry["password_hash"]
                user.must_change_password = False
        user.is_active = bool(entry.get("is_active", True))
        user.preferences = json.dumps(prefs) if prefs else None
        await db.flush()
        for ident in entry.get("oidc_identities") or []:
            if not isinstance(ident, dict) or not ident.get("issuer") or not ident.get("subject"):
                continue
            row = (
                await db.execute(
                    select(OidcIdentity).where(
                        OidcIdentity.issuer == str(ident["issuer"]), OidcIdentity.subject == str(ident["subject"])
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                db.add(OidcIdentity(issuer=str(ident["issuer"]), subject=str(ident["subject"]), user_id=user.id))
    await db.commit()
    return ApplyResult(
        backup=backup.name if backup else None,
        added=plan.users_add,
        updated=plan.users_update,
        removed=plan.users_remove,
        new_passwords=new_passwords,
        settings_changed=[c["key"] for c in plan.settings_change],
        guests_disabled=guests_disabled,
    )
