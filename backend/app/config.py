"""Runtime configuration. Every setting can be overridden with a CITADEL_* environment variable."""

from __future__ import annotations

import socket
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # backend/.env is found regardless of the working directory; a .env in the CWD overrides it.
    model_config = SettingsConfigDict(env_prefix="CITADEL_", env_file=(str(Path(__file__).resolve().parents[1] / ".env"), ".env"), extra="ignore")

    env: Literal["development", "production", "test"] = "development"
    app_name: str = "Citadel"
    public_url: str = "http://localhost:8080"

    # --- database -------------------------------------------------------------------------
    database_url: str = "postgresql+asyncpg://citadel:citadel@localhost:5432/citadel"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False

    # --- auth -----------------------------------------------------------------------------
    cookie_secure: bool = False
    cookie_domain: str | None = None
    session_ttl_hours: int = 96
    session_idle_hours: int = 36
    login_max_failures: int = 6
    login_lock_minutes: int = 10
    # Campus networks put hundreds of people behind one NAT address, so per-IP limits are generous
    # and per-account limits do the real work.
    ip_login_limit_per_10min: int = 2000
    ip_register_limit_per_10min: int = 1500
    trust_proxy_headers: bool = True
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = None
    bootstrap_admin_name: str = "Platform Admin"

    # --- storage --------------------------------------------------------------------------
    data_dir: Path = Path("./data")

    # --- git / repositories ---------------------------------------------------------------
    git_binary: str = "git"
    git_allowed_hosts: list[str] = Field(default_factory=lambda: ["github.com"])
    allow_local_repos: bool = False  # tests only: permits file:// URLs
    github_token: str | None = None  # optional: private repos + GitHub API metadata
    github_webhook_secret: str | None = None
    github_api_url: str = "https://api.github.com"
    repo_poll_interval_seconds: int = 60
    repo_blob_limit: str = "2m"  # partial clone filter; larger blobs are never downloaded
    max_repo_size_mb: int = 400
    git_timeout_seconds: int = 180
    freeze_concurrency: int = 16

    # --- evaluation / LLM -----------------------------------------------------------------
    ollama_url: str = "http://127.0.0.1:11434"
    llm_model: str = "qwen2.5-coder:3b"
    llm_num_ctx: int = 8192
    llm_timeout_seconds: int = 240
    llm_keep_alive: str = "30m"
    llm_think: bool | None = None  # pass `think` to Ollama only when set (qwen3-style models)
    eval_max_file_bytes: int = 400_000
    eval_max_total_bytes: int = 25_000_000
    eval_max_files: int = 4000

    # --- worker ---------------------------------------------------------------------------
    worker_name: str = Field(default_factory=lambda: f"{socket.gethostname()}-worker")
    worker_concurrency: int = 4
    worker_llm_concurrency: int = 1
    worker_capabilities: list[str] = Field(default_factory=lambda: ["general", "repo", "llm"])
    job_lease_seconds: int = 120
    scheduler_enabled: bool = True

    # --- realtime -------------------------------------------------------------------------
    stream_replay_minutes: int = 120
    stream_heartbeat_seconds: int = 15

    # --- email (optional) -----------------------------------------------------------------
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str = "Citadel <no-reply@localhost>"
    smtp_starttls: bool = True

    @field_validator("git_allowed_hosts", "worker_capabilities", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def repos_dir(self) -> Path:
        return self.data_dir / "repos"

    @property
    def bundles_dir(self) -> Path:
        return self.data_dir / "bundles"


@lru_cache
def get_settings() -> Settings:
    return Settings()
