"""Environment-based application configuration and local .env loading."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    mt5_terminal_path: str | None
    database_path: Path

    @classmethod
    def from_env(cls) -> "Settings":
        terminal = os.getenv("MT5_TERMINAL_PATH", "").strip() or None
        database = Path(os.getenv("GOLD_INTELLIGENCE_DB_PATH", "data/gold_intelligence.sqlite3"))
        return cls(mt5_terminal_path=terminal, database_path=database)


def load_env_file(path: str | Path | None = None) -> Path | None:
    """Load simple KEY=VALUE entries from a local .env file without overriding env.

    Existing operating-system environment variables take priority. Comments,
    blank lines, an optional leading ``export`` and surrounding quotes are
    handled. Secrets are never logged. Returns the loaded path, or None.
    """
    if path is not None:
        candidates = [Path(path)]
    else:
        candidates = [Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"]
    seen: set[str] = set()
    for candidate in candidates:
        resolved = str(candidate.resolve()) if candidate.exists() else str(candidate)
        if resolved in seen:
            continue
        seen.add(resolved)
        if not candidate.is_file():
            continue
        try:
            lines = candidate.read_text(encoding="utf-8").splitlines()
        except OSError:
            return None
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].lstrip()
            key, value = line.split("=", 1)
            key = key.strip()
            if not key or not key.replace("_", "").isalnum() or key[0].isdigit():
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if key not in os.environ:
                os.environ[key] = value
        return candidate
    return None
