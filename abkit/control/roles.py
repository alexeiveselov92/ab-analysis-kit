"""Who may write: three cumulative email lists (m17 D5, APP-5).

- ``ABK_SERVE_ANALYSTS`` may run and validate (and, from APP-6, propose an
  experiment create or change);
- ``ABK_SERVE_OPERATORS`` may also unlock;
- ``ABK_SERVE_ADMINS`` may also clean (and, from APP-6, propose a delete).

Anyone identified is a ``reader``: a reader may read and plan. A caller with NO
identity may only read — it is never a reader-by-default for a write.

The lists are matched case-insensitively (an email's domain is, and gateways
differ on the local part's case). They come from the environment only, like the
tokens: a list in a flag lands in process listings.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

Role = Literal["reader", "analyst", "operator", "admin"]

#: cumulative: each role includes everything below it
RANK: dict[str, int] = {"reader": 0, "analyst": 1, "operator": 2, "admin": 3}

ANALYSTS_ENV = "ABK_SERVE_ANALYSTS"
OPERATORS_ENV = "ABK_SERVE_OPERATORS"
ADMINS_ENV = "ABK_SERVE_ADMINS"


def _parse(raw: str | None) -> frozenset[str]:
    """A comma/whitespace-separated list, normalised, empties dropped."""
    if not raw:
        return frozenset()
    parts = raw.replace(",", " ").split()
    return frozenset(part.strip().lower() for part in parts if part.strip())


@dataclass(frozen=True)
class RoleBook:
    analysts: frozenset[str] = frozenset()
    operators: frozenset[str] = frozenset()
    admins: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> RoleBook:
        env = os.environ if environ is None else environ
        return cls(
            analysts=_parse(env.get(ANALYSTS_ENV)),
            operators=_parse(env.get(OPERATORS_ENV)),
            admins=_parse(env.get(ADMINS_ENV)),
        )

    @property
    def empty(self) -> bool:
        return not (self.analysts or self.operators or self.admins)

    def role_of(self, identity: str | None) -> Role | None:
        """The caller's highest role; ``None`` for a caller with no identity."""
        if identity is None or not identity.strip():
            return None
        who = identity.strip().lower()
        if who in self.admins:
            return "admin"
        if who in self.operators:
            return "operator"
        if who in self.analysts:
            return "analyst"
        return "reader"

    def allows(self, identity: str | None, needed: Role) -> bool:
        role = self.role_of(identity)
        return role is not None and RANK[role] >= RANK[needed]


__all__ = ["ADMINS_ENV", "ANALYSTS_ENV", "OPERATORS_ENV", "RANK", "Role", "RoleBook"]
