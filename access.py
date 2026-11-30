"""Who may operate the bot: the owner plus admins added with /add."""
from __future__ import annotations

from typing import Set


class Access:
    def __init__(self, owner_id: int, db):
        self.owner_id = owner_id
        self.db = db
        self.admins: Set[int] = set()

    async def load(self) -> None:
        self.admins = {doc["_id"] for doc in await self.db.list_admins()}

    def is_owner(self, user_id: int) -> bool:
        return user_id == self.owner_id

    def is_staff(self, user_id: int) -> bool:
        return user_id == self.owner_id or user_id in self.admins

    async def add(self, user_id: int, added_by: int) -> bool:
        created = await self.db.add_admin(user_id, added_by)
        self.admins.add(user_id)
        return created

    async def remove(self, user_id: int) -> bool:
        self.admins.discard(user_id)
        return await self.db.remove_admin(user_id)
