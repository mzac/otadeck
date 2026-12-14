"""Admin CLI.

    python -m backend.cli create-user alice s3cretpw --role viewer
    python -m backend.cli reset-password admin newpassword
    python -m backend.cli reset-2fa admin        # lost phone and recovery codes
    python -m backend.cli list-users
    python -m backend.cli backup [PATH]
    python -m backend.cli restore BACKUP.zip
    python -m backend.cli export-config [--include-password-hashes] [-o FILE]
    python -m backend.cli import-config FILE [--mode merge|replace] [--yes]

Inside Docker:  docker compose exec tunerdeck python -m backend.cli list-users
"""

from __future__ import annotations

import asyncio
import os
import urllib.request
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import select

from backend import config
from backend.auth import hash_password
from backend.database import AsyncSessionLocal, init_db
from backend.models import Setting, User
from backend.api.auth import DEFAULT_LOGIN_KEY


def _drop_root() -> None:
    """`docker exec` runs as root; act as the owner of the data folder instead,
    so the database never ends up with root-owned files the app can't write."""
    if os.geteuid() != 0:
        return
    try:
        st = os.stat(config.DATA_DIR)
    except OSError:
        return
    if st.st_uid != 0:
        os.setgid(st.st_gid)
        os.setuid(st.st_uid)


_drop_root()

app = typer.Typer(help="TunerDeck admin CLI", no_args_is_help=True)
console = Console()


async def _create(username: str, password: str, role: str) -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        if (await db.execute(select(User).where(User.username == username))).scalar_one_or_none():
            console.print(f"[red]User '{username}' already exists[/red]")
            raise typer.Exit(1)
        db.add(User(username=username, hashed_password=hash_password(password), role=role))
        await db.commit()
    console.print(f"[green]Created {role} '{username}'[/green]")


async def _reset(username: str, password: str) -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
        if user is None:
            console.print(f"[red]User '{username}' not found[/red]")
            raise typer.Exit(1)
        user.hashed_password = hash_password(password)
        user.must_change_password = False
        user.is_active = True
        row = await db.get(Setting, DEFAULT_LOGIN_KEY)
        if row is not None and row.value == username:
            await db.delete(row)
        await db.commit()
    console.print(f"[green]Password reset for '{username}'[/green]")


async def _reset_2fa(username: str) -> None:
    from backend import twofactor

    await init_db()
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
        if user is None:
            console.print(f"[red]User '{username}' not found[/red]")
            raise typer.Exit(1)
        twofactor.clear_two_factor(user)
        await db.commit()
    console.print(f"[green]Two-factor sign-in turned off for '{username}'[/green]")


async def _list() -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        users = (await db.execute(select(User).order_by(User.id))).scalars().all()
    table = Table(title="TunerDeck users")
    for col in ("ID", "Username", "Role", "Active", "2FA"):
        table.add_column(col)
    for u in users:
        table.add_row(str(u.id), u.username, u.role, "yes" if u.is_active else "no", "on" if u.totp_enabled else "off")
    console.print(table)


@app.command()
def create_user(
    username: str,
    password: str,
    role: str = typer.Option("viewer", help="admin or viewer"),
):
    """Create a user."""
    if role not in ("admin", "viewer"):
        raise typer.BadParameter("role must be admin or viewer")
    asyncio.run(_create(username, password, role))


@app.command()
def reset_password(username: str, password: str):
    """Reset a user's password (also re-enables the account)."""
    asyncio.run(_reset(username, password))


@app.command()
def reset_2fa(username: str):
    """Turn off two-factor sign-in for a user (lockout recovery). They can set it up again after signing in."""
    asyncio.run(_reset_2fa(username))


@app.command()
def list_users():
    """List users."""
    asyncio.run(_list())


def _server_running() -> bool:
    port = os.getenv("PORT", "8000")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


@app.command()
def backup(path: Path = typer.Argument(None, help="File or folder (default: DATA_DIR/backups/)")):
    """Save the database and login secret to a zip."""
    from backend import backup as backup_mod

    if path is None:
        path = Path(config.DATA_DIR) / "backups" / backup_mod.default_name()
    elif path.is_dir() or str(path).endswith(("/", os.sep)):
        path = path / backup_mod.default_name()
    if not Path(config.DATABASE_PATH).exists():
        console.print("[red]No database found - nothing to back up[/red]")
        raise typer.Exit(1)
    backup_mod.create_backup(path)
    console.print(f"[green]Backup saved to {path}[/green] (contains the login secret: keep it private)")


@app.command()
def restore(
    zip_file: Path = typer.Argument(..., exists=True, dir_okay=False, help="Backup zip"),
    force: bool = typer.Option(False, "--force", help="Restore even if the server seems to be running"),
):
    """Restore the database and login secret from a backup zip. Stop TunerDeck first."""
    from backend import backup as backup_mod

    if _server_running() and not force:
        console.print("[red]TunerDeck seems to be running. Stop it first (docker compose stop), or use --force.[/red]")
        raise typer.Exit(1)
    try:
        safety = backup_mod.restore_backup(zip_file)
    except (ValueError, OSError) as exc:
        console.print(f"[red]Restore failed: {exc}[/red]")
        raise typer.Exit(1)
    except Exception as exc:  # noqa: BLE001 - bad zip etc.
        console.print(f"[red]Restore failed: {exc}[/red]")
        raise typer.Exit(1)
    if safety:
        console.print(f"Your previous data was saved to {safety}")
    console.print("[green]Restored. Start TunerDeck again.[/green]")


@app.command()
def export_config(
    include_password_hashes: bool = typer.Option(
        False, "--include-password-hashes", help="Include password hashes (sensitive)"
    ),
    output: Path = typer.Option(None, "-o", "--output", help="File to write (default: print to stdout)"),
):
    """Export settings and users as JSON. Secrets (login secret, playlist keys, SSO client secret, 2FA) are never included."""
    import json

    from backend import configio

    async def run() -> str:
        await init_db()
        async with AsyncSessionLocal() as db:
            return json.dumps(await configio.export_config(db, include_password_hashes), indent=2)

    text = asyncio.run(run())
    if output is None:
        typer.echo(text)
        return
    output.write_text(text)
    os.chmod(output, 0o600)
    console.print(
        f"[green]Config saved to {output}[/green]"
        + (" (contains password hashes: keep it private)" if include_password_hashes else "")
    )


@app.command()
def import_config(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, help="File from export-config"),
    mode: str = typer.Option(
        "merge", help="merge (add missing users, update settings) or replace (also remove other users)"
    ),
    overwrite_users: bool = typer.Option(
        False, "--overwrite-users", help="Merge: also update users that already exist"
    ),
    yes: bool = typer.Option(False, "--yes", help="Don't ask for confirmation"),
):
    """Import settings and users from an export file. A backup is saved first."""
    import json

    from backend import configio

    if mode not in configio.MODES:
        raise typer.BadParameter("mode must be merge or replace")
    try:
        data = json.loads(file.read_text())
    except (OSError, ValueError) as exc:
        console.print(f"[red]Can't read the file: {exc}[/red]")
        raise typer.Exit(1)

    async def run() -> None:
        await init_db()
        async with AsyncSessionLocal() as db:
            try:
                plan = await configio.make_plan(db, data, mode, overwrite_users)
            except configio.ConfigError as exc:
                console.print(f"[red]{exc}[/red]")
                raise typer.Exit(1)
            for w in plan.warnings:
                console.print(f"[yellow]Warning: {w}[/yellow]")
            console.print(
                f"Users: add {len(plan.users_add)}, update {len(plan.users_update)}, remove {len(plan.users_remove)}. "
                f"Settings changed: {len(plan.settings_change)}, skipped (pinned): {len(plan.settings_skipped)}."
            )
            if not plan.can_apply:
                raise typer.Exit(1)
            if not yes and not typer.confirm("Apply?"):
                raise typer.Exit(1)
            result = await configio.apply_import(db, data, mode, overwrite_users)
            console.print(f"[green]Imported.[/green] Backup saved as {result.backup}")
            for p in result.new_passwords:
                console.print(
                    f"One-time password for {p['username']}: {p['password']} (they must change it at first sign-in)"
                )
            if result.new_passwords:
                console.print("Two-factor sign-in is not part of an export: users set it up again.")

    asyncio.run(run())


if __name__ == "__main__":
    app()
