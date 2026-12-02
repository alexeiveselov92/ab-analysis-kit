"""Two-step confirmation for the destructive writes (m17 D3, APP-5).

``preview_unlock`` / ``preview_clean`` answer what WOULD happen and issue a
token; ``unlock`` / ``clean`` act only with a token that matches. A token binds
``(action, project, target, actor, params)``:

- the PARAMS — what the preview decided (the jobs to abandon, the preview's own
  dry run) — so a preview of a narrow action cannot confirm a broader one. They
  ride IN the token, readable but MAC-bound: the confirming call does not
  restate them, so it cannot restate them differently;
- the ACTOR, so one person's preview cannot be confirmed by another;
- a NONCE, so every preview's token is distinct (the door makes one confirm
  once: its digest is checked against the audit log);
- an expiry, so an old preview does not authorise a later state of the world.

It is stateless — an HMAC under ``ABK_SERVE_CONFIRM_SECRET`` — so a preview on
one replica confirms on another; a per-replica random secret would break that,
which is why ``--enable-writes`` requires a configured one. Stdlib only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any

from abkit.utils.json_utils import json_dumps_sorted

TOKEN_PREFIX = "abkc2"
#: how long a preview stays confirmable
DEFAULT_TTL_SECONDS = 600


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def _unb64(text: str) -> str:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode("utf-8")


@dataclass(frozen=True)
class Confirmer:
    secret: bytes
    ttl_seconds: int = DEFAULT_TTL_SECONDS

    def __post_init__(self) -> None:
        if not self.secret:
            raise ValueError("a confirm secret is required")

    def _mac(self, expires: int, nonce: str, payload: str, bound: list[str]) -> str:
        # JSON, not a separator join: a separator inside a field could move a
        # boundary ("a"+"b|c" == "a|b"+"c")
        message = json_dumps_sorted([TOKEN_PREFIX, expires, nonce, payload, *bound])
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
        nonce = secrets.token_hex(8)
        payload = _b64(json_dumps_sorted(params))
        mac = self._mac(expires, nonce, payload, [action, project, target, actor])
        return f"{TOKEN_PREFIX}.{expires}.{nonce}.{payload}.{mac}"

    def check(
        self,
        token: str,
        *,
        action: str,
        project: str,
        target: str,
        actor: str,
        now: float | None = None,
    ) -> tuple[str | None, dict[str, Any] | None]:
        """``(None, params)`` when *token* confirms exactly this, else ``(why, None)``."""
        if not isinstance(token, str) or not token:
            return "no confirm token — call the preview first", None
        parts = token.split(".")
        if len(parts) != 5 or parts[0] != TOKEN_PREFIX or not parts[1].isdigit():
            return "not a confirm token from this server — call the preview first", None
        _prefix, expires_text, nonce, payload, mac = parts
        expected = self._mac(int(expires_text), nonce, payload, [action, project, target, actor])
        if not hmac.compare_digest(expected.encode("ascii"), mac.encode("ascii", "replace")):
            return (
                "the confirm token does not match this action — it was issued for another "
                "action, experiment or person",
                None,
            )
        if (time.time() if now is None else now) > int(expires_text):
            return "the confirm token has expired — call the preview again", None
        try:
            params = json.loads(_unb64(payload))
        except (ValueError, UnicodeDecodeError):
            return "the confirm token is malformed — call the preview again", None
        return None, params


def token_digest(token: str) -> str:
    """What the audit log records of a USED token (never the token itself)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


__all__ = ["DEFAULT_TTL_SECONDS", "TOKEN_PREFIX", "Confirmer", "token_digest"]
