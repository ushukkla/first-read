"""Settings, read once from environment variables (and an optional .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Minimal .env support. Real environment variables always win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    mode: str                 # auto | live | replay | rules
    model: str
    effort: str
    api_key: str | None
    base_url: str
    request_timeout_s: float
    reader_workers: int
    demo_clock: str           # ISO timestamp the demo starts at, or "system"
    daily_run_limit: int
    guide_path: Path
    recordings_dir: Path
    static_dir: Path

    @property
    def usual_mode(self) -> str:
        """How a new submission is read when nothing else is asked for."""
        if self.mode != "auto":
            return self.mode
        return "live" if self.live_available else "replay" if any(self.recordings_dir.glob("*.json")) else "rules"

    @property
    def live_available(self) -> bool:
        return bool(self.api_key)


def load_settings() -> Settings:
    _load_dotenv(ROOT / ".env")
    env = os.environ.get
    return Settings(
        data_dir=Path(env("FIRSTREAD_DATA_DIR", str(ROOT / "var"))),
        mode=env("FIRSTREAD_MODE", "auto"),
        model=env("FIRSTREAD_MODEL", "claude-sonnet-5-6"),
        effort=env("FIRSTREAD_EFFORT", "medium"),
        api_key=env("ANTHROPIC_API_KEY") or None,
        # Set explicitly rather than inherited, so a stray ANTHROPIC_BASE_URL cannot redirect client data.
        base_url=env("FIRSTREAD_BASE_URL", "https://api.anthropic.com"),
        request_timeout_s=float(env("FIRSTREAD_TIMEOUT_S", "120")),
        reader_workers=int(env("FIRSTREAD_READER_WORKERS", "4")),
        demo_clock=env("FIRSTREAD_DEMO_CLOCK", "2027-01-05T09:00:00-06:00"),
        daily_run_limit=int(env("FIRSTREAD_DAILY_RUN_LIMIT", "200")),
        guide_path=Path(env("FIRSTREAD_GUIDE", str(ROOT / "data" / "guide" / "appetite-guide-v1.3.pdf"))),
        recordings_dir=Path(env("FIRSTREAD_RECORDINGS", str(ROOT / "data" / "recordings"))),
        static_dir=Path(env("FIRSTREAD_STATIC_DIR", str(ROOT / "frontend" / "dist"))),
    )
