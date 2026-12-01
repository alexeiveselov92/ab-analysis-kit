"""Two-step confirmation for the destructive writes (m17 D3, APP-5).

``preview_unlock`` / ``preview_clean`` answer what WOULD happen and issue a
token; ``unlock`` / ``clean`` act only with a token that matches. A token binds
``(action, project, target, actor, sha256(params))``:

- the PARAMS digest, because without it a preview of a narrow clean could
  confirm a broader one (m17 review);
- the ACTOR, so one person's preview cannot be confirmed by another;
- an expiry, so an old preview does not authorise a later state of the world.

It is stateless — an HMAC under ``ABK_SERVE_CONFIRM_SECRET`` — so a preview on
one replica confirms on another. A per-replica random secret would break that,
which is why ``--enable-writes`` requires a configured one. Stdlib only.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass
from typing import Any

from abkit.utils.json_utils import json_dumps_sorted

TOKEN_PREFIX = "abkc1"
#: how long a preview stays confirmable
DEFAULT_TTL_SECONDS = 600


def _params_digest(params: dict[str, Any]) -> str:
    return hashlib.sha256(json_dumps_sorted(params).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Confirmer:
    secret: bytes
    ttl_seconds: int = DEFAULT_TTL_SECONDS

    def __post_init__(self) -> None:
        if not self.secret:
            raise ValueError("a confirm secret is required")

    def _mac(
        self,
        expires: int,
        action: str,
        project: str,
        target: str,
        actor: str,
        params: dict[str, Any],
    ) -> str:
        message = "\x1f".join(
            (TOKEN_PREFIX, str(expires), action, project, target, actor, _params_digest(params))
        )
        return hmac.new(self.secret, message.encode("utf-8"), hashlib.sha256).hexdigest()

    def issue(
        self,
        *,
        action: str,
        project: str,
        target: str,
        actor: str,
        params: dict[str, Any],
        now: float | None = None,
    ) -> str:
        expires = int((time.time() if now is None else now) + self.ttl_seconds)
        mac = self._mac(expires, action, project, target, actor, params)
        return f"{TOKEN_PREFIX}.{expires}.{mac}"

    def check(
        self,
        token: str,
        *,
        action: str,
        project: str,
        target: str,
        actor: str,
        params: dict[str, Any],
        now: float | None = None,
    ) -> str | None:
        """``None`` when *token* confirms exactly this, else why not (no secrets)."""
        if not isinstance(token, str):
            return "no confirm token — call the preview first"
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != TOKEN_PREFIX or not parts[1].isdigit():
            return "not a confirm token from this server — call the preview first"
        expires = int(parts[1])
        expected = self._mac(expires, action, project, target, actor, params)
        if not hmac.compare_digest(expected.encode("ascii"), parts[2].encode("ascii", "replace")):
            return (
                "the confirm token does not match this action — it was issued for another "
                "action, experiment, person or set of parameters"
            )
        if (time.time() if now is None else now) > expires:
            return "the confirm token has expired — call the preview again"
        return None


__all__ = ["DEFAULT_TTL_SECONDS", "TOKEN_PREFIX", "Confirmer"]
