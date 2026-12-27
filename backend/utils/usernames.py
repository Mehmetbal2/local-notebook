"""User names are compared without regard to upper and lower case.

Someone who created "admin" and types "Admin" (or "ADMİN" on a Turkish keyboard) means the
same account; refusing it looked exactly like a wrong password.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.user import User


def username_key(name: str | None) -> str:
    """The form of a user name that is the same for every spelling in upper or lower case."""
    return (name or "").strip().replace("İ", "i").replace("ı", "i").casefold()


async def find_user(db: AsyncSession, username: str) -> User | None:
    """The account with this name. An exact match wins; otherwise the only one that differs in case."""
    name = username.strip()
    exact = (await db.execute(select(User).where(User.username == name))).scalar_one_or_none()
    if exact:
        return exact
    key = username_key(name)
    rows = (await db.execute(select(User.id, User.username))).all()
    matches = [user_id for user_id, existing in rows if username_key(existing) == key]
    return await db.get(User, matches[0]) if len(matches) == 1 else None


async def username_taken(db: AsyncSession, username: str) -> bool:
    key = username_key(username)
    return any(username_key(name) == key for name in (await db.execute(select(User.username))).scalars())
