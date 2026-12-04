"""Settings: the only reader of the environment.

Every field is read from `TOOLFORGE_<FIELD>` (or a `.env` file) and must appear in `.env.example`; `tests/test_docs_drift.py`
fails otherwise. Secret fields (`*_api_key`, `*_token`) are `SecretStr` and are masked wherever settings are printed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from toolforge.errors import ConfigError

ENV_PREFIX = "TOOLFORGE_"
# The image tool sandboxes run in by default: built locally from images/runtime/ by `toolforge images build` (P14), never pulled.
RUNTIME_IMAGE = "toolforge-runtime:py312"
DESKTOP_IMAGE = "toolforge-desktop:py312"  # screen plans (S05)
# How long a call that needs a different egress allowlist than the one running waits for the proxy to be free (P25), in seconds.
EGRESS_WAIT_DEFAULT_S = 20
EGRESS_WAIT_MAX_S = 300


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Storage and sandbox
    home: Path = Path("~/.toolforge")
    minilocker_path: Path | None = None
    # Run the egress proxy from this image instead of bind-mounting MiniLocker's file (docs/clients.md, "docker compose"). Needed when
    # ToolForge itself runs in a container, where a bind mount would name a path that does not exist on the Docker host. The image must
    # hold the `minilocker` package (the compose file's image does). Empty means the default: python:3.12-slim and a bind mount.
    egress_proxy_image: str = ""
    # P25: the egress proxy has one allowlist, so a call that needs a different set of hosts or brokered services than the proxy is
    # running waits (first in, first out) for the runs using it to finish, then the proxy restarts with exactly that set. This is how
    # long it waits before failing with "egress is busy". 0 fails at once. Calls with the identical set never wait.
    egress_wait_s: int = Field(EGRESS_WAIT_DEFAULT_S, ge=0, le=EGRESS_WAIT_MAX_S)
    runtime_image: str = RUNTIME_IMAGE
    # S05: the image screen plans run in, built with `toolforge images build --context images/desktop --tag toolforge-desktop:py312`.
    desktop_image: str = DESKTOP_IMAGE
    build_allow: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["pypi.org", "files.pythonhosted.org"]
    )
    max_package_kb: int = Field(256, gt=0)
    default_timeout_s: int = Field(20, gt=0)
    default_memory_mb: int = Field(256, gt=0)
    max_concurrent_verifications: int = Field(2, gt=0)
    # Gate G3's mutation step (P29, docs/verification.md): how many small changes to a tool's entrypoint module its tests are run against
    # (0 turns the step off), and the share of them the tests must notice (0 means the step only reports and never fails the gate).
    mutants_per_tool: int = Field(24, ge=0, le=100)
    min_mutation_score: float = Field(0.0, ge=0.0, le=1.0)

    # Behaviour
    auto_promote: bool = True
    runtime_decoys: bool = True
    expose_direct: bool = False
    # MCP resources (`toolforge://tools/{name}`, `toolforge://recipes/{kind}`) and prompts (`forge_workflow`, `forge_tool_help`), P26. Off by default:
    # a client that does not use them sees neither.
    expose_resources: bool = False
    approval_timeout_s: int = Field(900, gt=0)
    log_level: str = "INFO"

    # Language models (builder and challenger); unset means "no model configured"
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key: SecretStr | None = None
    challenger_base_url: str | None = None
    challenger_model: str | None = None
    challenger_api_key: SecretStr | None = None
    # Requests per minute the client allows itself (0 = no limit), and how long one request may take. The challenger's own limit
    # falls back to the builder's only while the challenger shares the builder's endpoint (P10, docs/guide/04-optional-resources.md).
    llm_max_rpm: int = Field(0, ge=0)
    challenger_max_rpm: int = Field(0, ge=0)
    llm_timeout_s: int = Field(60, ge=1, le=600)
    # The server-side builder (P11): rounds it may ask the model for a package, and the model tokens one build may spend in all.
    builder_max_rounds: int = Field(4, ge=1, le=10)
    builder_token_budget: int = Field(60000, ge=1000)
    # Repair (P12): how many times `forge_repair` may start on one tool in an hour, and whether the raw arguments of a failed call are kept
    # as regression cases (off by default: they are caller data; see docs/repair.md).
    repair_max_per_hour: int = Field(3, ge=1, le=100)
    store_failed_inputs: bool = False
    # Sessions (P13): a session tool keeps one sandbox alive across calls. It closes after `session_ttl_s` seconds without a call, or
    # `session_max_s` seconds after it opened whatever happens; at most `max_sessions` are open at once.
    session_ttl_s: int = Field(900, ge=1)
    session_max_s: int = Field(3600, ge=1)
    max_sessions: int = Field(4, ge=1, le=64)
    # Demand signals (P30, docs/registry.md): `forge_find` searches that found nothing usable are kept for the operator for this many days
    # (0 keeps nothing and records nothing), and at most this many distinct needs are kept (the stalest and rarest go first).
    demand_retention_days: int = Field(90, ge=0, le=3650)
    demand_max_rows: int = Field(2000, ge=1, le=100_000)

    # Declarative tool chains (S02, optional, docs/CHAINS.md): off by default. A chain runs at most `chain_max_steps` verified, network-free,
    # secret-free tools in order (the hard ceiling is 8, `services.chain.HARD_MAX_STEPS`), and no step may start after `chain_total_seconds`.
    chain_enabled: bool = False
    chain_max_steps: int = Field(5, ge=1, le=8)
    chain_total_seconds: int = Field(60, ge=1, le=600)

    # Network listeners; a token is required on any non-loopback host (enforced in P07 and P17)
    server_host: str = "127.0.0.1"
    server_port: int = Field(8765, ge=1, le=65535)
    server_token: SecretStr | None = None
    # Extra `Origin` and `Host` values the HTTP listener accepts beyond loopback and its own bound address (P07, shared with P17).
    server_allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    server_allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = Field(8787, ge=1, le=65535)
    dashboard_token: SecretStr | None = None
    # Extra `Origin` and `Host` values the dashboard accepts beyond loopback and its own bound address (P17; same rules as the server's).
    dashboard_allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    dashboard_allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator(
        "build_allow",
        "server_allowed_origins",
        "server_allowed_hosts",
        "dashboard_allowed_origins",
        "dashboard_allowed_hosts",
        mode="before",
    )
    @classmethod
    def _split_hosts(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip().lower() for part in value.split(",") if part.strip()]
        return value

    @field_validator("home", "minilocker_path", mode="after")
    @classmethod
    def _expand(cls, value: Path | None) -> Path | None:
        return value.expanduser() if value is not None else None

    @field_validator("log_level", mode="after")
    @classmethod
    def _level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL")
        return level

    @field_validator("min_mutation_score", mode="after")
    @classmethod
    def _a_minimum_needs_mutants(cls, value: float, info: ValidationInfo) -> float:
        """A required score with the step turned off would read as enforced while nothing is measured."""
        if value > 0 and info.data.get("mutants_per_tool") == 0:
            raise ValueError("a minimum above 0 needs TOOLFORGE_MUTANTS_PER_TOOL above 0")
        return value

    # The challenger falls back to the builder's configuration (docs/guide/04-optional-resources.md).
    @property
    def effective_challenger_base_url(self) -> str | None:
        return self.challenger_base_url or self.llm_base_url

    @property
    def effective_challenger_model(self) -> str | None:
        return self.challenger_model or self.llm_model

    @property
    def effective_challenger_api_key(self) -> SecretStr | None:
        return self.challenger_api_key or self.llm_api_key

    @property
    def effective_challenger_max_rpm(self) -> int:
        """The challenger's own limit; when it has no endpoint of its own (it uses the builder's), the builder's limit applies."""
        if self.challenger_max_rpm:
            return self.challenger_max_rpm
        return self.llm_max_rpm if not self.challenger_base_url else 0

    @property
    def challenger_shares_builder_model(self) -> bool:
        """True when the challenger would run the same model id as the builder, which makes G5 weaker evidence."""
        challenger = (self.effective_challenger_model or "").strip().lower()
        builder = (self.llm_model or "").strip().lower()
        return bool(challenger) and challenger == builder

    def masked(self) -> dict[str, object]:
        """Effective settings for display. Secrets show `***` when set and `None` when not; values are never revealed."""
        out: dict[str, object] = {}
        for name in type(self).model_fields:
            value = getattr(self, name)
            if isinstance(value, SecretStr):
                out[name] = "***"
            elif isinstance(value, Path):
                out[name] = str(value)
            else:
                out[name] = value
        return out


def load_settings(**overrides: object) -> Settings:
    """Load settings, turning pydantic's validation error into a ConfigError an operator can act on."""
    from pydantic import ValidationError as PydanticValidationError

    try:
        return Settings(**overrides)  # type: ignore[arg-type]
    except PydanticValidationError as exc:
        problems = "; ".join(
            f"{ENV_PREFIX}{'.'.join(str(p) for p in err['loc']).upper()}: {err['msg']}"
            for err in exc.errors()
        )
        raise ConfigError(
            f"invalid settings: {problems}", hint="fix the value in the environment or .env"
        ) from exc
