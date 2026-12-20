"""Application entry point."""
from __future__ import annotations

import sys
from PySide6.QtWidgets import QApplication

from gold_intelligence.config import load_env_file
from gold_intelligence.ui.main_window import TradingDashboard


def main() -> int:
    load_env_file()
    app = QApplication(sys.argv)
    app.setApplicationName("Gold Intelligence")
    window = TradingDashboard()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
