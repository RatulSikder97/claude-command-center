"""Accounts → backends: which CLI (and which login) handles which agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..accounts import resolve_env
from ..config import Account


@dataclass
class Member:
    account: Account
    backend: Any  # adapters.base.Backend
    env: dict[str, str] = field(default_factory=dict)  # resolved (may hold a token)

    @property
    def name(self) -> str:
        return self.account.name

    @property
    def provider(self) -> str:
        return self.account.provider


class Fleet:
    def __init__(self, members: list[Member], active: str | None = None) -> None:
        if not members:
            raise ValueError("a fleet needs at least one account")
        self.members: dict[str, Member] = {m.name: m for m in members}
        self.active_name = active if active in self.members else members[0].name

    @classmethod
    def single(cls, backend: Any, account: Account | None = None) -> "Fleet":
        acc = account or Account("claude", getattr(backend, "provider", "claude"), None)
        return cls([Member(acc, backend, dict(acc.env))])

    # ------------------------------------------------------------ lookup
    @property
    def active(self) -> Member:
        return self.members[self.active_name]

    def get(self, name: str | None) -> Member:
        """The named account, or the active one if unknown/None."""
        return self.members.get(name or "", self.active)

    def for_agent(self, agent) -> Member:
        return self.get(getattr(agent, "account", None))

    def __iter__(self):
        # a snapshot: async loops over the fleet await between members, and an
        # account can be added or removed meanwhile
        return iter(list(self.members.values()))

    def __len__(self) -> int:
        return len(self.members)

    @property
    def providers(self) -> set[str]:
        return {m.provider for m in self}

    async def resolve_envs(self, reader=None) -> None:
        """Fill in each member's runtime env (e.g. a Keychain token)."""
        for m in self:
            m.env = await (resolve_env(m.account, reader=reader) if reader
                           else resolve_env(m.account))
