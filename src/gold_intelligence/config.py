"""Environment-based application configuration."""
from __future__ import annotations

import os
from dataclasses import dataclass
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
