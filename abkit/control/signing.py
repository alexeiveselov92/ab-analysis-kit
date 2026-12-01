"""Signed method settings — "the team's rules", delivered (m17 D8, APP-7b).

The hosted door signs the resolved comparison (``abkit.local.method_settings``)
with an HMAC key that **never leaves the server** (``ABK_SERVE_SETTINGS_SECRET``).
A key on a laptop is a key the agent on that laptop can sign with, which would
make the signature decorative; so a local result can only ever report
``settings_verified=None``, and the check is the server's read tool
``get_settings_check``.

What a valid signature proves: the settings are the server's, unaltered. It
does NOT prove a number was computed with them — anything can carry a genuine
dict — which is why every local result is marked exploratory (D10).

Stdlib only (``hmac``, ``hashlib``); the canonical form is the one
``method_config_id`` already hashes through, so two equal dicts sign equally
whatever their key order.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from abkit.utils.json_utils import json_dumps_sorted

#: The scheme rides IN the signature, so a later scheme (an asymmetric one, D8's
#: named alternative) can be told apart rather than mis-verified.
SIGNATURE_PREFIX = "hmac-sha256:v1:"


def _canonical(project: str, settings: dict[str, Any]) -> bytes:
    # The PROJECT is signed with the settings: one key serves every project on
    # the server, and the settings name an experiment and a metric that another
    # project may also have — under a different method.
    try:
        return json_dumps_sorted({"project": project, "settings": settings}).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"settings are not canonical JSON: {exc}") from exc


def sign_settings(project: str, settings: dict[str, Any], secret: bytes) -> str:
    """The signature of *settings*, as issued for *project*, under *secret*."""
    if not secret:
        raise ValueError("an empty signing key signs nothing")
    digest = hmac.new(secret, _canonical(project, settings), hashlib.sha256).hexdigest()
    return SIGNATURE_PREFIX + digest


def verify_settings(project: str, settings: dict[str, Any], signature: str, secret: bytes) -> bool:
    """Whether *signature* is *secret*'s over exactly these *settings* for *project*.

    Constant-time on the whole string (the scheme prefix included, so a foreign
    scheme simply fails to match); a dict that is not canonical JSON is not
    verified rather than an exception an attacker could probe with.
    """
    if not secret or not isinstance(signature, str):
        return False
    try:
        expected = sign_settings(project, settings, secret)
    except ValueError:
        return False
    return hmac.compare_digest(expected.encode("ascii"), signature.encode("ascii", "replace"))


__all__ = ["SIGNATURE_PREFIX", "sign_settings", "verify_settings"]
