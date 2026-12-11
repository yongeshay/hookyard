"""Token access behind one small interface: get(provider, profile, account) -> Token.

Only the `none` implementation exists in M6: it always answers "not connected". A real implementation reads the
encrypted `platform_credentials` table (columns defined in migration 006) and belongs to the Connect flow.
Tokens are never logged, never recorded in the sandbox log and never put in the repo.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

from .errors import NotConnected


@dataclass(frozen=True)
class Token:
    access_token: str = field(repr=False)
    expires_at: datetime | None = None
    scopes: tuple[str, ...] = ()


class Credentials(ABC):
    name = ""

    @abstractmethod
    def get(self, provider: str, profile_id: int, account: str | int | None) -> Token:
        """Raise NotConnected when there is no usable token."""


class NoneCredentials(Credentials):
    name = "none"

    def get(self, provider, profile_id, account):
        raise NotConnected(f"{provider}: account {account!r} of profile {profile_id} is not connected")


def get_credentials(name: str | None = None) -> Credentials:
    name = (name or os.environ.get("HOOKYARD_CREDENTIALS") or "none").strip().lower()
    if name == "none":
        return NoneCredentials()
    raise NotConnected(f"credentials implementation {name!r} does not exist yet (only 'none')")
