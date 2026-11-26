"""Configuration: .env loading plus the LinkedIn constants everything else uses."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

# --- LinkedIn endpoints -----------------------------------------------------
AUTHORIZATION_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
API_BASE = "https://api.linkedin.com"
USERINFO_URL = f"{API_BASE}/v2/userinfo"
POSTS_URL = f"{API_BASE}/rest/posts"
IMAGES_INIT_URL = f"{API_BASE}/rest/images?action=initializeUpload"

SCOPES = ("openid", "profile", "w_member_social")
RESTLI_PROTOCOL_VERSION = "2.0.0"

# --- Defaults (overridable via .env) ----------------------------------------
DEFAULT_API_VERSION = "202611"  # 202509 was retired (HTTP 426) by Nov 2026
DEFAULT_REDIRECT_URI = "http://localhost:8000/callback"
DEFAULT_DB_FILENAME = "scheduler.db"

# --- Behavioural limits -----------------------------------------------------
MAX_POST_CHARS = 3000
MAX_ATTEMPTS = 5
MAX_IMAGES = 9  # per post; LinkedIn accepts 2-20 as a multi-image post
ALLOWED_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif")

_PACKAGE_ROOT = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    """Configuration is missing or invalid."""


@dataclass(frozen=True)
class Config:
    client_id: str
    client_secret: str
    redirect_uri: str
    api_version: str
    db_path: Path
    # Optional: mirror chosen posts into a static portfolio site (a git repo).
    portfolio_dir: Path | None = None
    portfolio_auto_push: bool = True
    portfolio_commit_name: str | None = None
    portfolio_commit_email: str | None = None

    def require_credentials(self) -> None:
        missing = [
            name
            for name, value in (
                ("LINKEDIN_CLIENT_ID", self.client_id),
                ("LINKEDIN_CLIENT_SECRET", self.client_secret),
            )
            if not value
        ]
        if missing:
            raise ConfigError(
                f"{', '.join(missing)} not set. Copy .env.example to .env and fill in "
                "the values from your app's Auth tab in the LinkedIn Developer Portal."
            )


def _find_env_file() -> Path | None:
    # The project's own .env wins, so running from another directory (Task Scheduler,
    # cron, or a terminal sitting in some other project with its own .env) still
    # uses the same credentials and the same scheduler.db.
    project_env = _PACKAGE_ROOT / ".env"
    if project_env.is_file():
        return project_env
    found = find_dotenv(usecwd=True)  # non-editable installs: search up from cwd
    return Path(found).resolve() if found else None


def load_config() -> Config:
    env_file = _find_env_file()
    if env_file:
        load_dotenv(env_file)
        base_dir = env_file.parent
    else:
        base_dir = Path.cwd()

    db_path = Path(os.environ.get("LINKEDIN_DB_PATH", "").strip() or DEFAULT_DB_FILENAME)
    if not db_path.is_absolute():
        db_path = base_dir / db_path

    portfolio_raw = os.environ.get("PORTFOLIO_DIR", "").strip().strip('"')
    portfolio_dir = Path(portfolio_raw).expanduser() if portfolio_raw else None
    if portfolio_dir is not None and not portfolio_dir.is_absolute():
        portfolio_dir = base_dir / portfolio_dir

    return Config(
        client_id=os.environ.get("LINKEDIN_CLIENT_ID", "").strip(),
        client_secret=os.environ.get("LINKEDIN_CLIENT_SECRET", "").strip(),
        redirect_uri=os.environ.get("LINKEDIN_REDIRECT_URI", "").strip() or DEFAULT_REDIRECT_URI,
        api_version=os.environ.get("LINKEDIN_API_VERSION", "").strip() or DEFAULT_API_VERSION,
        db_path=db_path,
        portfolio_dir=portfolio_dir,
        portfolio_auto_push=os.environ.get("PORTFOLIO_AUTO_PUSH", "true").strip().lower() not in ("0", "false", "no", "off"),
        portfolio_commit_name=os.environ.get("PORTFOLIO_COMMIT_NAME", "").strip() or None,
        portfolio_commit_email=os.environ.get("PORTFOLIO_COMMIT_EMAIL", "").strip() or None,
    )
