"""``abk serve`` settings: flags and ``ABK_SERVE_*`` environment, never project YAML.

12-factor by design: an image is the deployment unit, so nothing here reads or
changes ``abkit_project.yml``. The secrets — one bearer token PER DOOR — come only
from the environment (``ABK_SERVE_MCP_TOKEN``, ``ABK_SERVE_WEB_TOKEN``). A flag
would land in process listings and shell history (m17 D3).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from abkit.serve.errors import ServeError

MCP_TOKEN_ENV = "ABK_SERVE_MCP_TOKEN"
WEB_TOKEN_ENV = "ABK_SERVE_WEB_TOKEN"
#: The HMAC key method settings are signed with (m17 D8). Env-only, like the
#: tokens, and it never leaves the server: a key on a laptop would let the agent
#: there sign anything.
SETTINGS_SECRET_ENV = "ABK_SERVE_SETTINGS_SECRET"
#: The HMAC key two-step confirm tokens are bound with (m17 D3). Required with
#: --enable-writes and SHARED by every replica: a per-replica random one would
#: break "preview on A, confirm on B".
CONFIRM_SECRET_ENV = "ABK_SERVE_CONFIRM_SECRET"
#: ``--config-writes pr``: the bot account's token (``abkit.control.forge``).
GIT_TOKEN_ENV = "ABK_SERVE_GIT_TOKEN"
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


@dataclass(frozen=True)
class ServeSettings:
    """Everything ``abk serve`` needs to start, resolved and validated."""

    projects: tuple[Path, ...]
    host: str = "127.0.0.1"
    port: int = 8000
    profile: str | None = None
    select: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    mcp_token: str | None = field(default=None, repr=False)
    web_token: str | None = field(default=None, repr=False)
    settings_secret: str | None = field(default=None, repr=False)
    confirm_secret: str | None = field(default=None, repr=False)
    #: The header each door reads the person from (the gateway's claim-to-
    #: header email). It may differ per door; ``None`` means "anonymous".
    mcp_identity_header: str | None = None
    web_identity_header: str | None = None
    insecure_no_auth: bool = False
    #: Metric SQL in replies (get_metric, get_unit_query); off by default.
    expose_sql: bool = False
    #: Register the write set (APP-5) and create the platform tables.
    enable_writes: bool = False
    #: Where experiment-YAML proposals land (APP-6): ``"local"`` writes the
    #: served checkout in place, ``"pr"`` opens a pull request on ``git_repo``;
    #: ``None`` serves no proposal tools.
    config_writes: str | None = None
    #: ``pr`` mode: the repository the served checkouts are clones of
    #: (``OWNER/NAME``), its API root (GitHub Enterprise Server differs) and the
    #: bot's token (``ABK_SERVE_GIT_TOKEN``, environment only).
    git_repo: str | None = None
    git_api_url: str = "https://api.github.com"
    git_token: str | None = field(default=None, repr=False)
    #: The address people open the web at, behind the gateway (``--public-url``).
    #: Replies then link every experiment and metric to its page.
    public_url: str | None = None
    #: How many replicas serve these projects — a DECLARATION, used to refuse
    #: what is single-box only (``--config-writes local``, D15).
    replicas: int = 1
    #: Seconds between fast-forward refreshes of every project's checkout
    #: (D15); ``None`` refreshes only on ``refresh_project``.
    checkout_refresh: float | None = None
    #: Seconds a call may run before the door answers "did not finish" (504
    #: on /api/v1). Every pooled connection gets a server-side statement
    #: timeout no longer than this, so an abandoned query ends too.
    tool_timeout: float = 60.0
    #: Connections per project (D12): calls on one project run in parallel
    #: up to this many; one more answers "busy" at once.
    db_pool: int = 4
    #: Warehouse-cost calls (the ``plan_*`` tools) per identity per minute;
    #: an anonymous caller shares the smaller budget (D4).
    plan_budget: int = 30
    anon_plan_budget: int = 5
    #: Worker threads still running, abandoned ones included, across the
    #: server; over it a call answers "busy" at once (D12).
    max_inflight: int = 32
    #: The largest request body ``/mcp`` accepts (a draft is a few KB).
    max_body: int = 1_000_000
    #: Planning bounds (D12): refused over, never clamped.
    max_history_days: int = 90
    max_candidates: int = 20
    max_looks: int = 1000
    max_comparisons: int = 20

    def __post_init__(self) -> None:
        if not self.projects:
            raise ServeError("no project given: pass --project (or set ABK_SERVE_PROJECTS)")
        if self.tool_timeout <= 0:
            raise ServeError("--tool-timeout must be positive")
        if self.db_pool < 1:
            raise ServeError("--db-pool must be at least 1")
        if self.replicas < 1:
            raise ServeError("--replicas must be at least 1")
        if self.checkout_refresh is not None:
            from abkit.control.checkout import MIN_INTERVAL_SECONDS

            if self.checkout_refresh < MIN_INTERVAL_SECONDS:
                raise ServeError(f"--checkout-refresh must be at least {MIN_INTERVAL_SECONDS:g}s")
        if min(self.plan_budget, self.anon_plan_budget) < 0:
            raise ServeError("plan budgets cannot be negative")
        for name in (
            "max_history_days",
            "max_candidates",
            "max_looks",
            "max_comparisons",
            "max_inflight",
            "max_body",
        ):
            if getattr(self, name) < 1:
                raise ServeError(f"--{name.replace('_', '-')} must be at least 1")
        if self.insecure_no_auth:
            if self.host not in _LOOPBACK:
                raise ServeError(
                    "--insecure-no-auth is only allowed on a loopback host "
                    f"(127.0.0.1 / localhost / ::1), not {self.host!r}"
                )
        elif not (self.mcp_token or self.web_token):
            raise ServeError(
                f"set {MCP_TOKEN_ENV} (the bearer the MCP gateway sends) and/or "
                f"{WEB_TOKEN_ENV} (the one the web's proxy sends) — a door without a "
                "token is closed — or pass --insecure-no-auth for a local trial"
            )
        if self.mcp_token and self.web_token and self.mcp_token == self.web_token:
            raise ServeError(
                "the MCP and web tokens must differ: a door's identity comes from which "
                "token matched, so one shared token would let either door impersonate "
                "the other"
            )

        if self.settings_secret is not None:
            if len(self.settings_secret) < 32:
                raise ServeError(
                    f"{SETTINGS_SECRET_ENV} must be at least 32 characters — it is an "
                    "HMAC key, not a password"
                )
            if self.settings_secret in (self.mcp_token, self.web_token):
                raise ServeError(
                    f"{SETTINGS_SECRET_ENV} must differ from both door tokens: a token is "
                    "sent by the gateway on every call, a signing key never leaves here"
                )

        if self.public_url is not None:
            from urllib.parse import urlsplit

            parts = urlsplit(self.public_url)
            if parts.scheme not in ("https", "http") or not parts.netloc:
                raise ServeError(
                    f"--public-url must be an http(s) address, not {self.public_url!r}"
                )
            if parts.query or parts.fragment:
                raise ServeError(
                    "--public-url is the web's address alone: no ?query and no #fragment "
                    "(the links add their own)"
                )
            object.__setattr__(self, "public_url", self.public_url.rstrip("/"))
        if self.enable_writes:
            self._check_writes()
        if self.config_writes is not None:
            self._check_config_writes()
        if self.git_repo is not None and self.config_writes != "pr":
            raise ServeError(
                "--git-repo is used only by --config-writes pr; without it nothing "
                "would open a pull request"
            )

    def _check_config_writes(self) -> None:
        """A proposal is a write (a person, a role, an audit row), and ``local``
        mode edits ONE checkout (D15)."""
        if self.config_writes not in ("local", "pr"):
            raise ServeError(f"--config-writes must be 'local' or 'pr', not {self.config_writes!r}")
        if not self.enable_writes:
            raise ServeError(
                "--config-writes needs --enable-writes: a config change is a write, "
                "attributed to a person and audited"
            )
        if self.config_writes == "pr":
            from urllib.parse import urlsplit

            api = urlsplit(self.git_api_url)
            if api.scheme != "https" and api.hostname not in _LOOPBACK:
                raise ServeError(
                    f"--git-api-url must be https (it carries the bot's token), not "
                    f"{self.git_api_url!r}"
                )
            if not self.git_repo:
                raise ServeError(
                    "--config-writes pr needs --git-repo OWNER/NAME: the repository the "
                    "served checkouts are clones of, where the pull requests are opened"
                )
            if not self.git_token:
                raise ServeError(
                    "--config-writes pr needs ABK_SERVE_GIT_TOKEN: the token of the bot "
                    "account that opens the pull requests"
                )
            if self.git_token in (
                self.mcp_token,
                self.web_token,
                self.confirm_secret,
                self.settings_secret,
            ):
                raise ServeError(
                    "ABK_SERVE_GIT_TOKEN must differ from the door tokens and the confirm "
                    "secret: it is a credential for the repository, not for this server"
                )
        elif self.replicas > 1:
            raise ServeError(
                "--config-writes local edits THIS replica's checkout only, so it cannot "
                f"serve --replicas {self.replicas}: the others would keep running the old "
                "YAML. Run one replica, or use --config-writes pr"
            )

    def _check_writes(self) -> None:
        """--enable-writes needs a person behind every write (D3)."""
        if self.insecure_no_auth:
            raise ServeError(
                "--enable-writes cannot run with --insecure-no-auth: a write needs a "
                "verified door and a person, and an open door has neither"
            )
        if not self.mcp_token:
            raise ServeError(
                f"--enable-writes serves its tools on /mcp, which needs {MCP_TOKEN_ENV}"
            )
        if not self.mcp_identity_header:
            raise ServeError(
                "--enable-writes needs --mcp-identity-header: every write is attributed "
                "to the person the gateway names, and audited"
            )
        if self.web_token and not self.web_identity_header:
            raise ServeError(
                "--enable-writes with the web door open needs --web-identity-header: "
                "the web's writes are attributed to the person the sign-in proxy names"
            )
        if self.confirm_secret is None:
            raise ServeError(
                f"--enable-writes needs {CONFIRM_SECRET_ENV} (shared by every replica) to "
                "bind the two-step confirmations of unlock and clean"
            )
        if len(self.confirm_secret) < 32:
            raise ServeError(f"{CONFIRM_SECRET_ENV} must be at least 32 characters")
        if self.confirm_secret in (self.mcp_token, self.web_token, self.settings_secret):
            raise ServeError(
                f"{CONFIRM_SECRET_ENV} must differ from the door tokens and from "
                f"{SETTINGS_SECRET_ENV}: each key does one job"
            )

    @staticmethod
    def header_key(header: str | None) -> bytes | None:
        """An ASGI header name: lowercase bytes."""
        return header.strip().lower().encode("latin-1") if header else None


def token_from_env(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None
