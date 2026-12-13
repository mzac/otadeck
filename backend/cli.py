"""Admin CLI.

    python -m backend.cli create-user alice s3cretpw --role viewer
    python -m backend.cli reset-password admin newpassword
    python -m backend.cli list-users

Inside Docker:  docker compose exec tunerdeck python -m backend.cli list-users
"""

from __future__ import annotations

import asyncio
import os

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


async def _list() -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        users = (await db.execute(select(User).order_by(User.id))).scalars().all()
    table = Table(title="TunerDeck users")
    for col in ("ID", "Username", "Role", "Active"):
        table.add_column(col)
    for u in users:
        table.add_row(str(u.id), u.username, u.role, "yes" if u.is_active else "no")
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
def list_users():
    """List users."""
    asyncio.run(_list())


if __name__ == "__main__":
    app()
