"""Dark trading dashboard window and Qt WebChannel bridge."""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView

from gold_intelligence.config import Settings
from gold_intelligence.analysis.dashboard_service import DashboardAnalysis
from gold_intelligence.market_data.models import Candle, MarketState, Tick, Timeframe
from gold_intelligence.market_data.provider import MT5Provider
from gold_intelligence.analysis.trade_setup import REASON_TEXT_FA
from gold_intelligence.services.enrichment import EnrichmentUpdate
from gold_intelligence.services.gold_map import gold_zone_payload, parse_gold_map
from gold_intelligence.storage.sqlite_repository import SQLiteCandleRepository
from gold_intelligence.ui.worker import MarketWorker


class MarketBridge(QObject):
    timeframeRequested = Signal(str)
    statusChanged = Signal(str)

    @Slot(str)
    def requestTimeframe(self, timeframe: str) -> None:
        if timeframe in {tf.value for tf in Timeframe}:
            self.timeframeRequested.emit(timeframe)


class TradeSetupPanel(QFrame):
    """Deterministic validated trade-setup card; it works without any AI service."""

    ACTION_TEXT = {"BUY": "خرید", "SELL": "فروش", "WAIT": "صبر کن"}
    ENTRY_TEXT = {
        "MARKET": "ورود فوری با قیمت بازار",
        "PENDING": "ورود معلق؛ ورود فوری نیست و منتظر لمس ناحیه بمان",
        "NONE": "بدون ورود",
    }
    REGIME_TEXT = {
        "TREND_UP": "روند صعودی", "TREND_DOWN": "روند نزولی", "RANGE": "رِنج",
        "BREAKOUT": "شکست ساختار", "FALSE_BREAKOUT": "شکست جعلی / جمع‌آوری نقدینگی",
        "UNDEFINED": "نامشخص",
    }
    VOL_TEXT = {"LOW": "کم", "NORMAL": "عادی", "HIGH": "زیاد", "UNKNOWN": "نامشخص"}
    QUALITY_TEXT = {"HIGH": "بالا", "MEDIUM": "متوسط", "LOW": "پایین", "NONE": "ناکافی"}
    STRATEGY_TEXT = {
        "trend_following": "روندی", "breakout": "شکست ساختار",
        "liquidity_sweep": "جمع‌آوری نقدینگی", "order_blocks_fvg": "اردر بلاک / FVG",
        "supply_demand": "عرضه و تقاضا", "mean_reversion": "بازگشت به میانگین",
        "wyckoff": "وایکاف",
    }

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("setupCard")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)
        header = QHBoxLayout(); header.setSpacing(8)
        icon = QLabel("◎"); icon.setObjectName("setupIcon")
        title = QLabel("ستاپ معامله — اعتبارسنجی خودکار"); title.setObjectName("setupTitle")
        self.badge = QLabel("در انتظار"); self.badge.setObjectName("setupBadge")
        self.badge.setProperty("state", "idle")
        header.addWidget(icon); header.addWidget(title); header.addStretch(1); header.addWidget(self.badge)
        layout.addLayout(header)
        self.verdict = QLabel(""); self.verdict.setObjectName("setupVerdict")
        self.verdict.setAlignment(Qt.AlignmentFlag.AlignRight); self.verdict.setVisible(False)
        layout.addWidget(self.verdict)
        self.entry_type = QLabel(""); self.entry_type.setObjectName("setupEntryType")
        self.entry_type.setWordWrap(True); self.entry_type.setVisible(False)
        layout.addWidget(self.entry_type)
        self.levels = QLabel(""); self.levels.setObjectName("setupLevels")
        self.levels.setWordWrap(True); self.levels.setTextFormat(Qt.TextFormat.PlainText)
        self.levels.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.levels.setVisible(False)
        layout.addWidget(self.levels)
        self.details = QLabel(""); self.details.setObjectName("setupDetails")
        self.details.setWordWrap(True); self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setVisible(False)
        layout.addWidget(self.details)
        self.explanation = QLabel("در انتظار تحلیل"); self.explanation.setObjectName("setupExplanation")
        self.explanation.setWordWrap(True); self.explanation.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.explanation)
        self._plain = "در انتظار تحلیل"

    def _set_badge(self, text: str, state: str) -> None:
        self.badge.setText(text)
        self.badge.setProperty("state", state)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

    def set_message(self, text: str) -> None:
        self._set_badge("در انتظار", "idle")
        for widget in (self.verdict, self.entry_type, self.levels, self.details):
            widget.setVisible(False)
        self.explanation.setText(text)
        self._plain = text

    def set_setup(self, setup) -> None:
        action = setup.action.value
        self._set_badge("معتبر" if setup.valid else "صبر کن", "ok" if setup.valid else "idle")
        self.verdict.setText(self.ACTION_TEXT.get(action, action))
        self.verdict.setProperty("action", action)
        self.verdict.style().unpolish(self.verdict); self.verdict.style().polish(self.verdict)
        self.verdict.setVisible(True)
        self.entry_type.setText(self.ENTRY_TEXT.get(setup.entry_type.value, ""))
        self.entry_type.setVisible(setup.valid)
        if setup.valid:
            if (setup.entry_type.value == "PENDING" and setup.entry_low is not None
                    and setup.entry_high is not None):
                entry_text = f"{setup.entry_low:g} تا {setup.entry_high:g}"
            else:
                entry_text = f"{setup.entry_price:g}" if setup.entry_price is not None else "—"
            lines = [f"ورود: {entry_text}", f"حد ضرر: {setup.stop_loss:g}"]
            if setup.targets:
                targets = " · ".join(
                    f"{target.label}: {target.price:g} (R:R {target.risk_reward:.2f})"
                    for target in setup.targets
                )
                lines.append(f"اهداف: {targets}")
                lines.append(f"نسبت ریسک به ریوارد هدف اول: {setup.risk_reward:.2f}")
            if setup.expiration_utc is not None:
                lines.append(f"انقضای ستاپ: {setup.expiration_utc.strftime('%Y-%m-%d %H:%M UTC')}")
            side = "زیر" if action == "BUY" else "بالای"
            lines.append(f"شرط ابطال: بسته شدن قیمت {side} حد ضرر {setup.stop_loss:g}")
            self.levels.setText("\n".join(lines))
            self.levels.setVisible(True)
        else:
            self.levels.setVisible(False)
        regime = self.REGIME_TEXT.get(setup.regime, setup.regime)
        volatility = self.VOL_TEXT.get(setup.volatility, setup.volatility)
        quality = self.QUALITY_TEXT.get(setup.evidence_quality, setup.evidence_quality)
        supporting = "، ".join(self.STRATEGY_TEXT.get(name, name) for name in setup.supporting_strategies) or "—"
        contradicting = "، ".join(self.STRATEGY_TEXT.get(name, name) for name in setup.contradicting_strategies) or "—"
        details = [f"رژیم بازار: {regime} · نوسان: {volatility} · کیفیت شواهد: {quality}",
                   f"استراتژی‌های موافق: {supporting}",
                   f"استراتژی‌های مخالف: {contradicting}"]
        if setup.reasons:
            details.append("دلیل: " + "؛ ".join(REASON_TEXT_FA.get(code, code) for code in setup.reasons))
        self.details.setText("\n".join(details))
        self.details.setVisible(True)
        self.explanation.setText(setup.explanation_fa)
        parts = [
            self.ACTION_TEXT.get(action, action),
            self.entry_type.text() if setup.valid else "",
            self.levels.text() if setup.valid else "",
            self.details.text(), setup.explanation_fa,
        ]
        self._plain = "\n".join(part for part in parts if part)

    def text(self) -> str:
        return self._plain


class AiPanel(QFrame):
    """Card-style panel for the optional AI commentary with a readable layout."""

    DISCLAIMER = "این متن خلاصه ساده تحلیل تکنیکال است و تضمین سود نیست؛ تصمیم نهایی با خودت است."
    INDEPENDENT = "تحلیل تکنیکال، سناریوها و بک‌تست به هوش مصنوعی وابسته نیست."
    VERDICTS = {
        "BUY": ("بخر", "الان برای خرید مناسب است"),
        "SELL": ("بفروش", "الان برای فروش مناسب است"),
        "WAIT": ("صبر کن", "الان برای خرید یا فروش مناسب نیست"),
    }

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("aiCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        header = QHBoxLayout(); header.setSpacing(8)
        icon = QLabel("✦"); icon.setObjectName("aiIcon")
        title = QLabel("تحلیل هوش مصنوعی"); title.setObjectName("aiTitle")
        self.badge = QLabel("در انتظار"); self.badge.setObjectName("aiBadge")
        self.badge.setProperty("state", "idle")
        header.addWidget(icon); header.addWidget(title); header.addStretch(1); header.addWidget(self.badge)
        layout.addLayout(header)
        self.meta = QLabel(""); self.meta.setObjectName("aiMeta")
        self.meta.setAlignment(Qt.AlignmentFlag.AlignRight); self.meta.setVisible(False)
        layout.addWidget(self.meta)
        self.verdict = QLabel(""); self.verdict.setObjectName("aiVerdict")
        self.verdict.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.verdict.setAlignment(Qt.AlignmentFlag.AlignRight); self.verdict.setVisible(False)
        layout.addWidget(self.verdict)
        self.verdict_sub = QLabel(""); self.verdict_sub.setObjectName("aiVerdictSub")
        self.verdict_sub.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.verdict_sub.setAlignment(Qt.AlignmentFlag.AlignRight); self.verdict_sub.setVisible(False)
        layout.addWidget(self.verdict_sub)
        self.levels_box = QWidget(); self.levels_box.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        levels_layout = QHBoxLayout(self.levels_box); levels_layout.setContentsMargins(0, 0, 0, 0); levels_layout.setSpacing(6)
        self._level_values = {}
        for key, caption in (("entry", "ورود"), ("stop_loss", "حد ضرر"), ("take_profit", "حد سود")):
            box = QFrame(); box.setObjectName("aiLevelBox")
            box_layout = QVBoxLayout(box); box_layout.setContentsMargins(8, 6, 8, 6); box_layout.setSpacing(2)
            caption_label = QLabel(caption); caption_label.setObjectName("aiLevelLabel")
            caption_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            value_label = QLabel("—"); value_label.setObjectName("aiLevelValue")
            value_label.setAlignment(Qt.AlignmentFlag.AlignCenter); value_label.setWordWrap(True)
            box_layout.addWidget(caption_label); box_layout.addWidget(value_label)
            levels_layout.addWidget(box)
            self._level_values[key] = value_label
        self.levels_box.setVisible(False)
        layout.addWidget(self.levels_box)
        self.outlook = QLabel(""); self.outlook.setObjectName("aiOutlook")
        self.outlook.setWordWrap(True); self.outlook.setTextFormat(Qt.TextFormat.PlainText)
        self.outlook.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.outlook.setAlignment(Qt.AlignmentFlag.AlignRight); self.outlook.setVisible(False)
        layout.addWidget(self.outlook)
        self.news = QLabel(""); self.news.setObjectName("aiNews")
        self.news.setWordWrap(True); self.news.setTextFormat(Qt.TextFormat.PlainText)
        self.news.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.news.setAlignment(Qt.AlignmentFlag.AlignRight); self.news.setVisible(False)
        layout.addWidget(self.news)
        self.summary = QLabel("در انتظار تحلیل"); self.summary.setObjectName("aiSummary")
        self.summary.setWordWrap(True); self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.summary.setAlignment(Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.summary)
        self.analysis = QLabel(""); self.analysis.setObjectName("aiAnalysis")
        self.analysis.setWordWrap(True); self.analysis.setTextFormat(Qt.TextFormat.PlainText)
        self.analysis.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.analysis.setAlignment(Qt.AlignmentFlag.AlignRight); self.analysis.setVisible(False)
        layout.addWidget(self.analysis)
        self.alternatives = QLabel(""); self.alternatives.setObjectName("aiAlternatives")
        self.alternatives.setWordWrap(True); self.alternatives.setTextFormat(Qt.TextFormat.PlainText)
        self.alternatives.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.alternatives.setAlignment(Qt.AlignmentFlag.AlignRight); self.alternatives.setVisible(False)
        layout.addWidget(self.alternatives)
        self.caveats = QLabel(""); self.caveats.setObjectName("aiCaveats")
        self.caveats.setWordWrap(True); self.caveats.setTextFormat(Qt.TextFormat.PlainText)
        self.caveats.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.caveats.setAlignment(Qt.AlignmentFlag.AlignRight); self.caveats.setVisible(False)
        layout.addWidget(self.caveats)
        self.footer = QLabel(""); self.footer.setObjectName("aiFooter")
        self.footer.setWordWrap(True); self.footer.setTextFormat(Qt.TextFormat.PlainText)
        self.footer.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.footer.setAlignment(Qt.AlignmentFlag.AlignRight); self.footer.setVisible(False)
        layout.addWidget(self.footer)
        self._plain = "در انتظار تحلیل"

    def _set_badge(self, text: str, state: str) -> None:
        self.badge.setText(text)
        self.badge.setProperty("state", state)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

    def _hide_details(self) -> None:
        for widget in (self.verdict, self.verdict_sub, self.levels_box, self.outlook, self.news,
                       self.analysis, self.alternatives):
            widget.setVisible(False)
        self.summary.setVisible(True)

    def set_message(self, text: str) -> None:
        self._set_badge("در انتظار", "idle")
        self._hide_details()
        self.meta.setVisible(False)
        self.summary.setText(text)
        self.caveats.setVisible(False)
        self.footer.setVisible(False)
        self._plain = text

    def set_error(self, message: str, note: str = "") -> None:
        self._set_badge("در دسترس نیست", "error")
        self._hide_details()
        self.meta.setVisible(False)
        self.summary.setText(message)
        self.caveats.setVisible(False)
        footer = note or self.INDEPENDENT
        self.footer.setText(footer)
        self.footer.setVisible(True)
        self._plain = f"{message}\n{footer}"

    def set_commentary(self, summary: str, caveats: tuple[str, ...], meta: str = "", *,
                      action: str | None = None, entry: str = "", stop_loss: str = "",
                      take_profit: str = "", target: str = "", news: str = "",
                      analysis: str = "", alternatives: str = "") -> None:
        self._set_badge("آماده", "ok")
        self.meta.setText(meta); self.meta.setVisible(bool(meta))
        self.summary.setVisible(True); self.summary.setText(summary)
        lines: list[str] = []
        key = (action or "").upper()
        verdict, verdict_sub = self.VERDICTS.get(key, ("", ""))
        self.verdict.setText(verdict); self.verdict.setVisible(bool(verdict))
        self.verdict.setProperty("action", key)
        self.verdict.style().unpolish(self.verdict); self.verdict.style().polish(self.verdict)
        self.verdict_sub.setText(verdict_sub); self.verdict_sub.setVisible(bool(verdict_sub))
        if verdict:
            lines.extend([verdict, verdict_sub])
        levels = (("entry", "ورود", entry), ("stop_loss", "حد ضرر", stop_loss),
                  ("take_profit", "حد سود", take_profit))
        self.levels_box.setVisible(any(value for _, _, value in levels))
        for level_key, caption, value in levels:
            self._level_values[level_key].setText(value or "—")
            if value:
                lines.append(f"{caption}: {value}")
        self.outlook.setText(f"مقصد قیمت: {target}" if target else "")
        self.outlook.setVisible(bool(target))
        if target:
            lines.append(f"مقصد قیمت: {target}")
        self.news.setText(f"اخبار مهم: {news}" if news else "")
        self.news.setVisible(bool(news))
        if news:
            lines.append(f"اخبار مهم: {news}")
        self.analysis.setText(f"تحلیل ساختار و استراتژی‌ها: {analysis}" if analysis else "")
        self.analysis.setVisible(bool(analysis))
        if analysis:
            lines.append(f"تحلیل ساختار و استراتژی‌ها: {analysis}")
        self.alternatives.setText(f"سناریوی جایگزین: {alternatives}" if alternatives else "")
        self.alternatives.setVisible(bool(alternatives))
        if alternatives:
            lines.append(f"سناریوی جایگزین: {alternatives}")
        caveat_text = ""
        if caveats:
            caveat_text = "نکات احتیاطی:\n" + "\n".join(f"• {item}" for item in caveats)
        self.caveats.setText(caveat_text); self.caveats.setVisible(bool(caveat_text))
        self.footer.setText(self.DISCLAIMER); self.footer.setVisible(True)
        parts = [part for part in (
            meta, *lines, summary, ("نکات احتیاطی: " + " ".join(caveats)) if caveats else "", self.DISCLAIMER,
        ) if part]
        self._plain = "\n".join(parts)

    def text(self) -> str:
        return self._plain


class TradingDashboard(QMainWindow):
    def __init__(self, provider=None, repository=None, *, advisor=None, calendar=None,
                 enrichment_interval_seconds: float = 300.0) -> None:
        super().__init__()
        self.setWindowTitle("Gold Intelligence | XAUUSD")
        self.resize(1440, 900)
        self.setMinimumSize(1024, 640)
        settings = Settings.from_env()
        self.repository = repository or SQLiteCandleRepository(settings.database_path)
        self.provider = provider or MT5Provider(settings.mt5_terminal_path)
        self._advisor = advisor
        self._calendar = calendar
        self._enrichment_interval_seconds = enrichment_interval_seconds
        self.current_timeframe = Timeframe.M1
        self._gold_zones = []
        self._gold_map_text = ""
        self._gold_zone_opacity = 0.4
        self.feed_state = MarketState.DISCONNECTED.value
        self._build_ui()
        self._setup_worker()

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        sidebar = QFrame(); sidebar.setObjectName("sidebar"); sidebar.setFixedWidth(76)
        side = QVBoxLayout(sidebar); side.setContentsMargins(12, 20, 12, 16); side.setSpacing(18)
        brand = QLabel("GI"); brand.setObjectName("brand"); brand.setAlignment(Qt.AlignmentFlag.AlignCenter); side.addWidget(brand)
        for text, active in (("◈", True), ("⌁", False), ("▤", False), ("⚙", False)):
            btn = QPushButton(text); btn.setObjectName("navActive" if active else "navButton"); btn.setFixedSize(48, 46); side.addWidget(btn)
        side.addStretch(); shell.addWidget(sidebar)

        center = QWidget(); center_layout = QVBoxLayout(center); center_layout.setContentsMargins(0, 0, 0, 0); center_layout.setSpacing(0)
        header = QFrame(); header.setObjectName("header"); header.setFixedHeight(76)
        h = QHBoxLayout(header); h.setContentsMargins(24, 12, 24, 12)
        title = QLabel("XAUUSD"); title.setObjectName("symbolTitle"); h.addWidget(title)
        subtitle = QLabel("Gold / US Dollar  ·  SPOT"); subtitle.setObjectName("muted"); h.addWidget(subtitle)
        h.addStretch()
        self.bid_label = self._metric("BID", "—")
        self.ask_label = self._metric("ASK", "—")
        self.spread_label = self._metric("SPREAD", "—")
        for metric in (self.bid_label, self.ask_label, self.spread_label): h.addWidget(metric)
        center_layout.addWidget(header)

        chart_area = QWidget(); chart_layout = QVBoxLayout(chart_area); chart_layout.setContentsMargins(18, 14, 18, 8); chart_layout.setSpacing(12)
        controls = QHBoxLayout(); cap = QLabel("PRICE ACTION"); cap.setObjectName("sectionTitle"); controls.addWidget(cap); controls.addSpacing(20)
        self.tf_buttons = {}
        for tf in Timeframe:
            b = QPushButton(tf.value); b.setCheckable(True); b.setObjectName("timeframe"); b.setChecked(tf is Timeframe.M1)
            b.clicked.connect(lambda checked=False, value=tf.value: self._choose_timeframe(value))
            controls.addWidget(b); self.tf_buttons[tf] = b
        self.gold_map_button = QPushButton("نقشه گنج"); self.gold_map_button.setObjectName("goldMap")
        self.gold_map_button.setToolTip("ورود سطوح حمایت و مقاومت از متن یا فایل TXT و رسم باکس‌های شفاف روی چارت")
        self.gold_map_button.clicked.connect(self._open_gold_map_dialog)
        controls.addSpacing(10); controls.addWidget(self.gold_map_button)
        controls.addStretch()
        self.chart_status = QLabel("MT5 HISTORY · DISCONNECTED · M1"); self.chart_status.setObjectName("muted"); controls.addWidget(self.chart_status)
        chart_layout.addLayout(controls)
        self.chart = QWebEngineView(); self.chart.setObjectName("chartView"); self.chart.setMinimumHeight(300); self.chart.setMinimumWidth(300)
        self._chart_loaded = False
        self._pending_js: list[str] = []
        self.chart.loadFinished.connect(self._on_chart_loaded)
        self.channel = QWebChannel(self.chart.page()); self.bridge = MarketBridge(); self.channel.registerObject("marketBridge", self.bridge); self.chart.page().setWebChannel(self.channel)
        page = Path(__file__).with_name("chart.html")
        self.chart.setHtml(page.read_text(encoding="utf-8"), QUrl.fromLocalFile(str(page.parent) + "/"))
        self.bridge.timeframeRequested.connect(self._choose_timeframe)
        chart_layout.addWidget(self.chart, 1)
        center_layout.addWidget(chart_area, 1)
        shell.addWidget(center, 1)

        self.panel_scroll = QScrollArea()
        self.panel_scroll.setObjectName("rightPanelScroll")
        self.panel_scroll.setWidgetResizable(True)
        self.panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.panel_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.panel_scroll.setFixedWidth(360)
        panel = QFrame(); panel.setObjectName("rightPanel"); panel.setMinimumWidth(340)
        panel_layout = QVBoxLayout(panel); panel_layout.setContentsMargins(18, 22, 16, 24); panel_layout.setSpacing(10)
        self.panel_content = panel

        panel_title = QLabel("MARKET DETAILS"); panel_title.setObjectName("sectionTitle"); panel_layout.addWidget(panel_title)

        self.ai_panel = AiPanel()
        self.ai_panel.setToolTip("خلاصه ساده پیشنهاد هوش مصنوعی بر اساس تحلیل قطعی؛ تضمین سود نیست.")
        panel_layout.addWidget(self.ai_panel)
        self.setup_panel = TradeSetupPanel()
        self.setup_panel.setToolTip("اعتبارسنجی خودکار ستاپ معامله: ورود، حد ضرر، اهداف، هزینه‌ها، انقضا و دلیل صبر.")
        panel_layout.addWidget(self.setup_panel)
        panel_layout.addWidget(self._divider())

        self.market_state = self._detail(panel_layout, "DATA STATE", "DISCONNECTED")
        self.timeframe_detail = self._detail(panel_layout, "TIMEFRAME", "M1")
        self.tick_time = self._detail(panel_layout, "LAST TICK (UTC)", "—")
        self.candle_detail = self._detail(panel_layout, "CURRENT CANDLE", "Waiting for history")
        panel_layout.addWidget(self._divider())

        self._section(panel_layout, "MULTI-TIMEFRAME ANALYSIS")
        self.analysis_summary = self._panel_label(panel_layout, "Waiting for source broker history", "detailValue")
        self.analysis_freshness = self._panel_label(panel_layout, "—", "muted")
        self.analysis_explanation = self._panel_label(panel_layout, "Waiting for source broker history", "muted")
        panel_layout.addWidget(self._divider())

        self._section(panel_layout, "SCENARIOS · ANALYTICAL ONLY")
        self.scenario_summary = self._panel_label(panel_layout, "Waiting for analysis", "detailValue")
        self.scenario_evidence = self._panel_label(panel_layout, "No analysis evidence yet", "muted")
        panel_layout.addWidget(self._divider())

        self._section(panel_layout, "ECONOMIC CALENDAR · OPTIONAL")
        self.calendar_panel = self._panel_label(panel_layout, "Waiting for analysis", "panelText")
        panel_layout.addWidget(self._divider())

        self._section(panel_layout, "TECHNICAL INDICATORS")
        self.indicator_panel = self._panel_label(panel_layout, "Waiting for analysis", "panelText")
        panel_layout.addWidget(self._divider())

        self._section(panel_layout, "MARKET STRUCTURE")
        self.structure_panel = self._panel_label(panel_layout, "Waiting for analysis", "panelText")
        panel_layout.addWidget(self._divider())

        self._section(panel_layout, "SUPPORT & RESISTANCE")
        self.levels_panel = self._panel_label(panel_layout, "Waiting for analysis", "panelText")
        panel_layout.addWidget(self._divider())

        self._section(panel_layout, "SUPPLY & DEMAND")
        self.zones_panel = self._panel_label(panel_layout, "Waiting for analysis", "panelText")
        panel_layout.addWidget(self._divider())

        self._section(panel_layout, "BACKTESTING · HYPOTHETICAL")
        self.backtest_panel = self._panel_label(panel_layout, "Waiting for analysis", "panelText")
        panel_layout.addWidget(self._divider())

        self._section(panel_layout, "SESSION")
        self.session_label = self._panel_label(panel_layout, "Awaiting broker status", "muted")
        note = self._panel_label(panel_layout,
            "Prices and candles are sourced only from the connected MetaTrader 5 terminal. Historical data is not represented as a live quote.", "helpText")
        panel_layout.addStretch(1)
        self.panel_scroll.setWidget(panel)
        shell.addWidget(self.panel_scroll)

        status = QFrame(); status.setObjectName("statusBar"); status.setFixedHeight(34)
        self.status_text = QLabel("●  DISCONNECTED  ·  Connecting to broker…"); self.status_text.setObjectName("statusText")
        status_layout = QHBoxLayout(status); status_layout.setContentsMargins(20, 0, 20, 0); status_layout.addWidget(self.status_text); status_layout.addStretch()
        utc = QLabel("TIMES UTC"); utc.setObjectName("muted"); status_layout.addWidget(utc)
        center_layout.addWidget(status)
        self.setCentralWidget(root)
        self.setStyleSheet("""
            QWidget#root{background:#0b1118;color:#dbe4ee;font-family:'Segoe UI',Arial;font-size:13px}
            QFrame#sidebar{background:#0e151e;border-right:1px solid #1d2935} QLabel#brand{background:#d7a84b;color:#15191e;font-weight:800;font-size:17px;border-radius:12px;min-height:44px}
            QPushButton#navButton,QPushButton#navActive{background:transparent;color:#738397;border:0;border-radius:10px;font-size:20px} QPushButton#navActive{background:#172535;color:#e6b957}
            QFrame#header{background:#101821;border-bottom:1px solid #1e2a36} QLabel#symbolTitle{font-size:21px;font-weight:700;color:#f3f6fa} QLabel#muted{color:#8190a2} QLabel#sectionTitle{font-size:11px;letter-spacing:1.1px;font-weight:700;color:#8d9aab}
            QPushButton#timeframe{background:transparent;color:#8492a3;border:0;padding:7px 10px;border-radius:6px;font-weight:600} QPushButton#timeframe:checked{background:#1d2a38;color:#f0c466}
            QPushButton#goldMap{background:#1d2a38;color:#f0c466;border:0;padding:7px 12px;border-radius:6px;font-weight:700} QPushButton#goldMap:hover{background:#24364a}
            QWebEngineView#chartView{background:#0b1118;border:1px solid #1c2935;border-radius:7px}
            QScrollArea#rightPanelScroll{background:#101821;border:0;border-left:1px solid #1d2935}
            QScrollArea#rightPanelScroll > QWidget > QWidget{background:#101821}
            QFrame#rightPanel{background:#101821}
            QFrame#aiCard{background:#0f1c2b;border:1px solid #223b55;border-left:3px solid #e6b957;border-radius:10px}
            QLabel#aiIcon{color:#e6b957;font-size:16px;font-weight:700} QLabel#aiTitle{color:#f3f6fa;font-size:14px;font-weight:700}
            QLabel#aiBadge{font-size:10px;font-weight:700;padding:3px 8px;border-radius:9px;background:#1a2634;color:#9fb0c4}
            QLabel#aiBadge[state="ok"]{background:#123527;color:#4ad39a} QLabel#aiBadge[state="error"]{background:#3a1c22;color:#ff8792} QLabel#aiBadge[state="idle"]{background:#1a2634;color:#9fb0c4}
            QLabel#aiMeta{font-size:11px;color:#7f93a8} QLabel#aiSummary{font-size:13px;color:#cdd9e6}
            QLabel#aiVerdict{font-size:20px;font-weight:800;color:#e6b957} QLabel#aiVerdict[action="BUY"]{color:#4ad39a} QLabel#aiVerdict[action="SELL"]{color:#ff8792}
            QLabel#aiVerdictSub{font-size:12px;color:#b9c7d6}
            QFrame#aiLevelBox{background:#132334;border:1px solid #223b55;border-radius:8px} QLabel#aiLevelLabel{font-size:10px;color:#7f93a8} QLabel#aiLevelValue{font-size:14px;font-weight:700;color:#f0c466}
            QLabel#aiOutlook{font-size:13px;font-weight:600;color:#e9f0f7}
            QLabel#aiNews{font-size:12px;color:#d6e1ec;background:#132334;border-radius:8px;padding:8px 10px}
            QLabel#aiAnalysis,QLabel#aiAlternatives{font-size:12px;color:#b9c7d6}
            QFrame#setupCard{background:#0f1a24;border:1px solid #223b55;border-left:3px solid #4ad39a;border-radius:10px}
            QLabel#setupIcon{color:#4ad39a;font-size:16px;font-weight:700} QLabel#setupTitle{color:#f3f6fa;font-size:14px;font-weight:700}
            QLabel#setupBadge{font-size:10px;font-weight:700;padding:3px 8px;border-radius:9px;background:#1a2634;color:#9fb0c4}
            QLabel#setupBadge[state="ok"]{background:#123527;color:#4ad39a}
            QLabel#setupVerdict{font-size:18px;font-weight:800;color:#e6b957} QLabel#setupVerdict[action="BUY"]{color:#4ad39a} QLabel#setupVerdict[action="SELL"]{color:#ff8792}
            QLabel#setupEntryType{font-size:12px;color:#b9c7d6} QLabel#setupLevels{font-size:13px;color:#e9f0f7;background:#132334;border-radius:8px;padding:8px 10px}
            QLabel#setupDetails{font-size:11px;color:#9fb0c4} QLabel#setupExplanation{font-size:12px;color:#d6e1ec}
            QLabel#aiCaveats{font-size:12px;color:#d6e1ec;background:#15263a;border-radius:8px;padding:8px 10px}
            QLabel#aiFooter{font-size:11px;color:#7f93a8}
            QLabel#detailValue{font-size:15px;font-weight:600;color:#e3eaf2} QLabel#detailLabel{font-size:10px;color:#78899c;letter-spacing:.8px} QLabel#panelText{font-size:12px;color:#c6d2e0} QLabel#helpText{font-size:11px;line-height:1.4;color:#647487} QFrame#divider{background:#24313e;max-height:1px;min-height:1px}
            QScrollBar:vertical{background:#101821;width:10px;margin:0} QScrollBar::handle:vertical{background:#2a3a4d;border-radius:5px;min-height:28px} QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0} QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:#101821}
            QFrame#statusBar{background:#0e151e;border-top:1px solid #1d2935} QLabel#statusText{font-size:11px;color:#a2afbd}
        """)

    def _metric(self, label: str, value: str) -> QWidget:
        w = QWidget(); layout = QVBoxLayout(w); layout.setContentsMargins(12, 0, 12, 0); layout.setSpacing(2)
        top = QLabel(label); top.setObjectName("detailLabel"); val = QLabel(value); val.setObjectName("detailValue"); layout.addWidget(top); layout.addWidget(val); w.value_label = val
        return w

    def _detail(self, layout, label: str, value: str) -> QLabel:
        label_widget = QLabel(label); label_widget.setObjectName("detailLabel"); value_widget = QLabel(value); value_widget.setObjectName("detailValue"); value_widget.setWordWrap(True)
        layout.addWidget(label_widget); layout.addWidget(value_widget); setattr(self, label.lower().replace(" ", "_").replace("(", "").replace(")", ""), value_widget)
        return value_widget

    def _section(self, layout, text: str) -> QLabel:
        label = QLabel(text); label.setObjectName("sectionTitle"); layout.addWidget(label); return label

    def _panel_label(self, layout, text: str, object_name: str) -> QLabel:
        label = QLabel(text); label.setObjectName(object_name); label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        layout.addWidget(label)
        return label

    @staticmethod
    def _divider() -> QFrame:
        line = QFrame(); line.setObjectName("divider"); return line

    def _setup_worker(self) -> None:
        self.thread = QThread(self)
        self.worker = MarketWorker(
            self.provider, self.repository,
            advisor=self._advisor, calendar=self._calendar,
            enrichment_interval_seconds=self._enrichment_interval_seconds,
        )
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.start)
        self.worker.candles_ready.connect(self._on_candles)
        self.worker.candle_update.connect(self._on_candle_update)
        self.worker.tick_ready.connect(self._on_tick)
        self.worker.status_changed.connect(self._on_status)
        self.worker.analysis_ready.connect(self._on_analysis)
        self.worker.enrichment_ready.connect(self._on_enrichment)
        self.worker.finished.connect(self.thread.quit)
        self.worker.timeframe_changed.connect(lambda tf: setattr(self, "current_timeframe", Timeframe(tf)))
        self.thread.start()

    def _clear_chart_overlays(self) -> None:
        self._run_chart_js("window.setEmaSeries({});window.setAnalysisLevels([]);window.setStructureMarkers([]);")

    def _choose_timeframe(self, value: str) -> None:
        try: tf = Timeframe(value)
        except ValueError: return
        self.current_timeframe = tf
        self.timeframe_detail.setText(tf.value)
        for key, button in self.tf_buttons.items(): button.setChecked(key is tf)
        self._update_chart_status()
        self._clear_chart_overlays()
        self.ai_panel.set_message("در انتظار تحلیل تایم‌فریم انتخاب‌شده")
        self.setup_panel.set_message("در انتظار تحلیل تایم‌فریم انتخاب‌شده")
        self.calendar_panel.setText("Waiting for calendar update")
        self._invoke_worker_timeframe(value)

    def _invoke_worker_timeframe(self, value: str) -> None:
        from PySide6.QtCore import QMetaObject, Qt, Q_ARG
        QMetaObject.invokeMethod(self.worker, "set_timeframe", Qt.ConnectionType.QueuedConnection, Q_ARG(str, value))

    def _on_candles(self, candles: list[Candle], source_state: str) -> None:
        if not candles: return
        rows = [self._serialize_candle(c) for c in candles]
        payload = json.dumps(rows)
        state = source_state if source_state in {s.value for s in MarketState} else MarketState.HISTORICAL.value
        self._run_chart_js(f"window.setCandles({payload},{json.dumps(state)})")
        last = candles[-1]
        self.candle_detail.setText(f"O {last.open:.2f}   H {last.high:.2f}\nL {last.low:.2f}   C {last.close:.2f}")
        self._update_chart_status()

    def _on_candle_update(self, candle: Candle, state: str) -> None:
        self._run_chart_js(f"window.updateCandle({json.dumps(self._serialize_candle(candle))},{json.dumps(state)})")
        self.candle_detail.setText(f"O {candle.open:.2f}   H {candle.high:.2f}\nL {candle.low:.2f}   C {candle.close:.2f}")

    @staticmethod
    def _timeframe_item(report, timeframe: Timeframe):
        return next((item for item in report.timeframes if item.timeframe is timeframe), None)

    @staticmethod
    def _score_text(score: float | None) -> str:
        if score is None or not math.isfinite(score):
            return "unavailable"
        return f"{score:+.2f}"

    def _set_analysis_unavailable(self, message: str) -> None:
        self.analysis_summary.setText(message)
        self.analysis_freshness.setText("—")
        self.analysis_explanation.setText("No timeframe data is fabricated or substituted.")
        self.scenario_summary.setText("Scenarios unavailable.\n\nAnalytical scenarios only; not a recommendation or trade instruction.")
        self.scenario_evidence.setText(message)
        self.ai_panel.set_message("تفسیر هوش مصنوعی هنگام در دسترس نبودن تحلیل نمایش داده نمی‌شود.")
        self.setup_panel.set_message("ستاپ معامله هنگام در دسترس نبودن تحلیل نمایش داده نمی‌شود.")
        self.calendar_panel.setText("Economic calendar unavailable while analysis is unavailable.")
        for label in (self.indicator_panel, self.structure_panel, self.levels_panel,
                      self.zones_panel, self.backtest_panel):
            label.setText(message)
        self._clear_chart_overlays()

    def _on_enrichment(self, update) -> None:
        try:
            if not isinstance(update, EnrichmentUpdate):
                self.ai_panel.set_error("تفسیر هوش مصنوعی در دسترس نیست: به‌روزرسانی نامعتبر.")
                self.calendar_panel.setText("Economic calendar unavailable: invalid enrichment update.")
                return
            if update.decision_timeframe is not self.current_timeframe:
                return
            self._apply_enrichment(update)
        except Exception as exc:
            self.ai_panel.set_error(f"تفسیر هوش مصنوعی در دسترس نیست: {exc}")
            self.calendar_panel.setText(f"Economic calendar unavailable: {exc}")

    def _apply_enrichment(self, update: EnrichmentUpdate) -> None:
        advisor = update.advisor
        stamp = update.calculated_at.strftime("%Y-%m-%d %H:%M UTC")
        if advisor.available and advisor.summary:
            self.ai_panel.set_commentary(
                advisor.summary.strip(), advisor.caveats,
                f"{update.decision_timeframe.value} · {stamp}",
                action=getattr(advisor, "action", None),
                entry=getattr(advisor, "entry", ""),
                stop_loss=getattr(advisor, "stop_loss", ""),
                take_profit=getattr(advisor, "take_profit", ""),
                target=getattr(advisor, "target", ""),
                news=getattr(advisor, "news", ""),
                analysis=getattr(advisor, "analysis", ""),
                alternatives=getattr(advisor, "alternatives", ""),
            )
        else:
            error = advisor.error or "AI service is not configured."
            hint = (" Configure GOLD_AI_API_KEY, GOLD_AI_ENDPOINT and GOLD_AI_MODEL in .env or the environment."
                    if "not configured" in error.lower() else "")
            self.ai_panel.set_error(
                f"تفسیر هوش مصنوعی در دسترس نیست: {error}{hint}",
                self.ai_panel.INDEPENDENT,
            )
        calendar = update.calendar
        if calendar.available:
            retrieved = (calendar.retrieved_at_utc.strftime("%Y-%m-%d %H:%M UTC")
                         if calendar.retrieved_at_utc is not None else "unknown time")
            lines = [f"Finnhub economic calendar · next 7 days · retrieved {retrieved}"]
            if calendar.stale:
                lines.append("Data is marked stale.")
            if not calendar.events:
                lines.append("No economic events were returned for this period.")
            for event in calendar.events[:8]:
                values = []
                if event.actual is not None:
                    values.append(f"actual {event.actual}")
                if event.forecast is not None:
                    values.append(f"forecast {event.forecast}")
                if event.previous is not None:
                    values.append(f"previous {event.previous}")
                suffix = " · " + " · ".join(values) if values else ""
                lines.append(
                    f"{event.event_time_utc.strftime('%m-%d %H:%M UTC')} · {event.currency} · "
                    f"{event.impact} · {event.event}{suffix}"
                )
            if len(calendar.events) > 8:
                lines.append(f"{len(calendar.events) - 8} more event(s) not shown.")
            lines.append("Source: Finnhub economic calendar. Missing values are not filled.")
            self.calendar_panel.setText("\n".join(lines))
        else:
            error = calendar.error or "News calendar is not configured."
            hint = " Configure FINNHUB_API_KEY in .env or the environment." if "not configured" in error.lower() else ""
            self.calendar_panel.setText(
                f"Economic calendar unavailable: {error}{hint}\n"
                "Technical analysis, scenarios and backtest do not depend on the calendar."
            )

    def _open_gold_map_dialog(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("نقشه گنج — سطوح حمایت و مقاومت")
        dialog.setModal(True)
        dialog.resize(430, 520)
        layout = QVBoxLayout(dialog)
        help_label = QLabel(
            "متن نقشه گنج را اینجا بچسبانید یا فایل TXT را انتخاب کنید.\n"
            "هر خط مانند 3940 - 3938 🔵🔴 باشد. 🔵 حمایت و 🔴 مقاومت است."
        )
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        opacity_row = QHBoxLayout()
        opacity_label = QLabel("شفافیت باکس‌ها:")
        opacity_combo = QComboBox()
        for text, value in (("۳۰٪", 0.30), ("۴۰٪", 0.40), ("۵۰٪", 0.50)):
            opacity_combo.addItem(text, value)
        current_index = opacity_combo.findData(self._gold_zone_opacity)
        if current_index >= 0:
            opacity_combo.setCurrentIndex(current_index)
        opacity_row.addWidget(opacity_label); opacity_row.addWidget(opacity_combo); opacity_row.addStretch()
        layout.addLayout(opacity_row)
        editor = QPlainTextEdit()
        editor.setPlaceholderText("3940 - 3938 🔵🔴")
        editor.setPlainText(self._gold_map_text)
        layout.addWidget(editor, 1)
        status = QLabel(f"تعداد ناحیه‌های رسم‌شده: {len(self._gold_zones)}")
        status.setWordWrap(True)
        layout.addWidget(status)
        buttons = QHBoxLayout()
        load_button = QPushButton("انتخاب فایل TXT…")
        draw_button = QPushButton("رسم روی چارت")
        clear_button = QPushButton("پاک کردن")
        close_button = QPushButton("بستن")
        for button in (load_button, draw_button, clear_button, close_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        def load_file() -> None:
            path, _ = QFileDialog.getOpenFileName(
                dialog, "انتخاب فایل نقشه گنج", "", "Text files (*.txt);;All files (*)"
            )
            if path:
                try:
                    editor.setPlainText(Path(path).read_text(encoding="utf-8-sig", errors="replace"))
                except OSError as exc:
                    QMessageBox.warning(dialog, "نقشه گنج", f"فایل خوانده نشد: {exc}")

        def draw() -> None:
            chosen = opacity_combo.currentData()
            count = self._set_gold_map_text(editor.toPlainText(), opacity=float(chosen) if chosen else None)
            if count:
                dialog.accept()
            else:
                status.setText("هیچ خط معتبری پیدا نشد. نمونه درست: 3940 - 3938 🔵🔴")

        def clear() -> None:
            self._clear_gold_map()
            editor.clear()
            status.setText("رسم‌ها پاک شد.")

        load_button.clicked.connect(load_file)
        draw_button.clicked.connect(draw)
        clear_button.clicked.connect(clear)
        close_button.clicked.connect(dialog.reject)
        dialog.exec()

    def _set_gold_map_text(self, text: str, *, opacity: float | None = None) -> int:
        zones = parse_gold_map(text)
        if not zones:
            return 0
        if opacity is not None and 0 < opacity <= 1:
            self._gold_zone_opacity = opacity
        self._gold_zones = zones
        self._gold_map_text = text
        self._apply_gold_zones()
        return len(zones)

    def _clear_gold_map(self) -> None:
        self._gold_zones = []
        self._gold_map_text = ""
        self._apply_gold_zones()

    def _apply_gold_zones(self) -> None:
        payload = gold_zone_payload(self._gold_zones)
        self._run_chart_js(f"window.setUserZones({json.dumps(payload)}, {self._gold_zone_opacity});")

    def _on_analysis(self, snapshot: DashboardAnalysis) -> None:
        try:
            if not isinstance(snapshot, DashboardAnalysis):
                self._set_analysis_unavailable("Analysis unavailable: no valid snapshot was received.")
                return
            if snapshot.decision_timeframe is not self.current_timeframe:
                return
            self._apply_analysis(snapshot)
        except Exception as exc:
            self._set_analysis_unavailable(f"Analysis unavailable: {exc}")

    def _apply_analysis(self, snapshot: DashboardAnalysis) -> None:
        report = snapshot.report
        summary = report.summary
        setup = getattr(snapshot, "trade_setup", None)
        if setup is not None:
            self.setup_panel.set_setup(setup)
        else:
            self.setup_panel.set_message("ستاپ معامله در این تحلیل موجود نیست.")
        self.analysis_summary.setText(
            f"{summary.state.value} · evidence balance {self._score_text(summary.confluence_score)}"
        )
        lines = []
        for item in report.timeframes:
            close = f"{item.latest_close:.2f}" if item.latest_close is not None else "—"
            missing_note = " · no broker history" if item.availability.value == "MISSING" else ""
            lines.append(
                f"{item.timeframe.value}: {item.availability.value}/{item.freshness.value} "
                f"· closed candles {item.candle_count} · close {close}{missing_note}"
            )
        self.analysis_freshness.setText(
            "\n".join(lines) + f"\nAs of {report.as_of.strftime('%Y-%m-%d %H:%M UTC')}"
        )
        self.analysis_explanation.setText(summary.explanation)

        scenario_lines = []
        evidence_lines = []
        for scenario in snapshot.scenarios:
            entry = (f"{scenario.entry_reference.low:.2f}–{scenario.entry_reference.high:.2f}"
                     if scenario.entry_reference else "not available")
            stop = (f"{scenario.stop_loss_reference.low:.2f}–{scenario.stop_loss_reference.high:.2f}"
                    if scenario.stop_loss_reference else "not available")
            targets = ", ".join(f"{ref.low:.2f}–{ref.high:.2f}" for ref in scenario.target_references) or "none"
            rr = f"{scenario.risk_reward:.2f}" if scenario.risk_reward is not None else "not calculated"
            scenario_lines.append(
                f"{scenario.kind.value} · {scenario.status.value} · decision {scenario.decision_timeframe.value}\n"
                f"Entry/watch: {entry}\nSL: {stop}\nTP: {targets}\nPlanned R:R: {rr}"
            )
            failure = ("; ".join(scenario.failure_reasons) + " ") if scenario.failure_reasons else ""
            evidence_lines.append(
                f"{scenario.kind.value}: {scenario.rationale} Evidence {', '.join(scenario.supporting_evidence_ids) or 'none'}; "
                f"conflicts {', '.join(scenario.conflicting_evidence_ids) or 'none'}. {failure}".rstrip()
            )
        self.scenario_summary.setText(
            "\n\n".join(scenario_lines)
            + "\n\nAnalytical scenarios only; not a recommendation or trade instruction."
        )
        self.scenario_evidence.setText("\n\n".join(evidence_lines) or "No scenario evidence is available.")

        timeframe = snapshot.decision_timeframe
        item = self._timeframe_item(report, timeframe)
        self.indicator_panel.setText(self._indicator_text(item, timeframe))
        self.structure_panel.setText(self._structure_text(item, timeframe))
        self.levels_panel.setText(self._levels_text(item, timeframe))
        self.zones_panel.setText(self._zones_text(item, timeframe))
        self.backtest_panel.setText(self._backtest_text(snapshot))

        ema_payload = {
            name: [{"timestamp": ts.isoformat(), "value": value} for ts, value in points]
            for name, points in snapshot.ema_series
        }
        self._run_chart_js(
            f"window.setEmaSeries({json.dumps(ema_payload)});"
            f"window.setAnalysisLevels({json.dumps(self._chart_levels(snapshot, item))});"
            f"window.setStructureMarkers({json.dumps(self._chart_markers(item))});"
        )

    def _indicator_text(self, item, timeframe: Timeframe) -> str:
        if item is None:
            return f"{timeframe.value}: no analysis entry for this timeframe.\nIndicators unavailable."
        header = f"{timeframe.value} · {item.availability.value}/{item.freshness.value} · closed candles {item.candle_count}"
        if item.availability.value in ("MISSING", "INVALID", "INSUFFICIENT"):
            reason = "; ".join(item.warnings[:2]) if item.warnings else "No closed broker candles are available."
            return f"{header}\nIndicators unavailable.\n{reason}"
        lines = [header]
        ema_map = dict(item.ema_values)
        seen = set()
        for name in ("EMA20", "EMA50", "EMA100", "EMA200"):
            seen.add(name)
            value = ema_map.get(name)
            lines.append(f"{name}: {value:.2f}" if value is not None else f"{name}: unavailable (warm-up)")
        for name, value in item.ema_values:
            if name in seen:
                continue
            lines.append(f"{name}: {value:.2f}" if value is not None else f"{name}: unavailable (warm-up)")
        lines.append(f"RSI(14): {item.rsi:.2f}" if item.rsi is not None else "RSI(14): unavailable (warm-up)")
        lines.append(f"ATR(14): {item.atr:.2f}" if item.atr is not None else "ATR(14): unavailable (warm-up)")
        if item.warnings:
            lines.append("Warnings: " + " ".join(item.warnings[:2]))
        return "\n".join(lines)

    def _structure_text(self, item, timeframe: Timeframe) -> str:
        if item is None:
            return f"{timeframe.value}: no analysis entry for this timeframe.\nMarket structure unavailable."
        if item.structure is None:
            reason = "; ".join(item.warnings[:2]) if item.warnings else f"Availability {item.availability.value}."
            return f"{timeframe.value} · {item.availability.value}/{item.freshness.value}\nMarket structure unavailable.\n{reason}"
        structure = item.structure
        labels = ("HH", "HL", "LH", "LL", "EQH", "EQL")
        counts = {label: 0 for label in labels}
        for swing in structure.confirmed_swings:
            if swing.classification is not None and swing.classification.value in counts:
                counts[swing.classification.value] += 1
        lines = [
            f"{timeframe.value} · {item.availability.value}/{item.freshness.value} · bias {structure.bias.value}",
            "Confirmed swings: " + " · ".join(f"{label} {counts[label]}" for label in labels),
        ]
        if structure.confirmed_swings:
            for swing in structure.confirmed_swings[-6:]:
                label = swing.classification.value if swing.classification else "SWING"
                lines.append(f"{label} {swing.price:.2f} @ {swing.candle_timestamp.strftime('%Y-%m-%d %H:%M UTC')}")
        else:
            lines.append("No confirmed swing points.")
        bos = sum(1 for event in structure.breaks if event.kind.value == "BOS")
        choch = sum(1 for event in structure.breaks if event.kind.value == "CHoCH")
        lines.append(f"Confirmed breaks: {len(structure.breaks)} (BOS {bos} · CHoCH {choch})")
        if structure.breaks:
            for event in structure.breaks[-6:]:
                arrow = "▲" if event.direction.value == "BULLISH" else "▼"
                lines.append(
                    f"{event.kind.value} {arrow} {event.direction.value} at {event.level:.2f} "
                    f"@ {event.confirmed_at.strftime('%Y-%m-%d %H:%M UTC')}"
                )
        else:
            lines.append("No confirmed BOS/CHoCH events.")
        if structure.potential_swings:
            lines.append(
                "Potential swings (UNCONFIRMED, excluded from bias and breaks): "
                f"{len(structure.potential_swings)}"
            )
        if structure.warnings:
            lines.append("Warnings: " + " ".join(structure.warnings[:2]))
        return "\n".join(lines)

    def _levels_text(self, item, timeframe: Timeframe) -> str:
        if item is None:
            return f"{timeframe.value}: no analysis entry for this timeframe.\nSupport/resistance unavailable."
        if item.levels is None:
            reason = "; ".join(item.warnings[:2]) if item.warnings else f"Availability {item.availability.value}."
            return f"{timeframe.value} · {item.availability.value}/{item.freshness.value}\nSupport/resistance unavailable.\n{reason}"
        levels = item.levels
        lines = [
            f"{timeframe.value} · {item.availability.value}/{item.freshness.value}",
            f"Confirmed supports: {len(levels.supports)} · resistances: {len(levels.resistances)}",
        ]
        if not levels.supports and not levels.resistances:
            lines.append("No confirmed levels met the minimum-touch and reaction rules.")
        for kind, entries in (("SUPPORT", levels.supports), ("RESISTANCE", levels.resistances)):
            for level in entries:
                lines.append(
                    f"{kind} {level.price:.2f} · touches {level.touch_count} · strength {level.strength_score:.1f}"
                )
        if levels.warnings:
            lines.append("Warnings: " + " ".join(levels.warnings[:2]))
        return "\n".join(lines)

    def _zones_text(self, item, timeframe: Timeframe) -> str:
        if item is None:
            return f"{timeframe.value}: no analysis entry for this timeframe.\nSupply/demand unavailable."
        if item.zones is None:
            reason = "; ".join(item.warnings[:2]) if item.warnings else f"Availability {item.availability.value}."
            return f"{timeframe.value} · {item.availability.value}/{item.freshness.value}\nSupply/demand unavailable.\n{reason}"
        zones = item.zones
        lines = [
            f"{timeframe.value} · {item.availability.value}/{item.freshness.value}",
            f"Confirmed zones: {len(zones.confirmed_zones)} · developing zones (UNCONFIRMED): {len(zones.developing_zones)}",
        ]
        if not zones.confirmed_zones and not zones.developing_zones:
            lines.append("No compact base met the configured departure criteria.")
        for zone in zones.confirmed_zones:
            direction = zone.direction.value if zone.direction else "UNKNOWN"
            if zone.invalidated_at is not None:
                invalidation = f"invalidated at {zone.invalidated_at.strftime('%Y-%m-%d %H:%M UTC')}"
            else:
                invalidation = "not invalidated"
            lines.append(
                f"{direction} [{zone.low:.2f}–{zone.high:.2f}] · {zone.freshness.value} · "
                f"retests {zone.retest_count} · {invalidation}"
            )
        for zone in zones.developing_zones:
            direction = zone.direction.value if zone.direction else "UNRESOLVED"
            lines.append(
                f"DEVELOPING (UNCONFIRMED) {direction} [{zone.low:.2f}–{zone.high:.2f}] · not asserted as a confirmed zone"
            )
        if zones.warnings:
            lines.append("Warnings: " + " ".join(zones.warnings[:2]))
        return "\n".join(lines)

    def _backtest_text(self, snapshot: DashboardAnalysis) -> str:
        timeframe = snapshot.decision_timeframe
        if snapshot.backtest is None:
            note = snapshot.backtest_note or "No backtest result is available."
            return f"{timeframe.value} · unavailable\n{note}"
        backtest = snapshot.backtest
        metrics = backtest.overall
        total_commission = (backtest.transaction_cost_per_unit_per_side
                            + backtest.commission_per_unit_per_side)
        risk_amount = backtest.account_equity * backtest.risk_per_trade_fraction
        avg_risk = (f"{metrics.average_planned_risk_per_unit:.3f}"
                    if metrics.average_planned_risk_per_unit is not None else "not calculated")
        avg_position = (f"{metrics.average_position_units:.3f}"
                        if metrics.average_position_units is not None else "not calculated")
        avg_r = (f"{metrics.average_r_multiple:+.2f}R"
                 if metrics.average_r_multiple is not None else "not calculated")
        lines = [
            f"{timeframe.value} · hypothetical walk-forward · OOS from "
            f"{backtest.out_of_sample_start.strftime('%Y-%m-%d %H:%M UTC')}",
            f"Assumptions: fixed spread {backtest.spread_price_units:g} price units (latest broker tick), "
            f"commission {total_commission:g}/side, slippage {backtest.slippage_price_units:g} price units/fill, rules fixed, no optimization.",
            f"Hypothetical risk sizing: equity {backtest.account_equity:g} · risk "
            f"{backtest.risk_per_trade_fraction * 100:.2f}% = {risk_amount:.2f} account units/trade · "
            f"avg planned risk {avg_risk} price units · avg position {avg_position} units",
            f"Signals evaluated: {backtest.signals_evaluated} · skipped: {backtest.skipped_signals} · "
            f"sample size: {metrics.total_trades} hypothetical trades",
            f"Wins {metrics.wins} · Losses {metrics.losses} · Breakeven {metrics.breakeven}",
            f"Win rate: {metrics.win_rate * 100:.2f}%" if metrics.win_rate is not None
            else "Win rate: not calculated (no completed trades)",
            f"Expectancy: {metrics.expectancy_price_units:+.3f} price units"
            if metrics.expectancy_price_units is not None
            else "Expectancy: not calculated (no completed trades)",
            f"Max drawdown: {metrics.maximum_drawdown_price_units:.3f} price units",
            f"Profit factor: {metrics.profit_factor:.2f}" if metrics.profit_factor is not None
            else "Profit factor: not calculated",
            f"Average R multiple: {avg_r}",
            f"Average planned R:R: {metrics.average_planned_risk_reward:.2f}"
            if metrics.average_planned_risk_reward is not None
            else "Average planned R:R: not calculated",
            f"Gross P&L: {metrics.gross_pnl_price_units:+.3f} price units · commission "
            f"{metrics.total_commission_price_units:.3f} · spread cost {metrics.total_spread_cost_price_units:.3f} · "
            f"slippage cost {metrics.total_slippage_cost_price_units:.3f} (per simulated unit)",
            f"Net P&L: {metrics.net_pnl_price_units:+.3f} price units after commission · "
            f"hypothetical net account P&L {metrics.net_pnl_account:+.2f} · max consecutive losses: {metrics.maximum_consecutive_losses}",
        ]
        for tf, tf_metrics in backtest.by_timeframe:
            if tf_metrics.total_trades:
                tf_win = f"{tf_metrics.win_rate * 100:.1f}%" if tf_metrics.win_rate is not None else "n/a"
                tf_r = f"{tf_metrics.average_r_multiple:+.2f}R" if tf_metrics.average_r_multiple is not None else "n/a"
                tf_factor = (f"{tf_metrics.profit_factor:.2f}" if tf_metrics.profit_factor is not None
                             else "not calculated")
                lines.append(
                    f"By timeframe {tf.value}: trades {tf_metrics.total_trades} · win rate {tf_win} · "
                    f"expectancy {tf_metrics.expectancy_price_units:+.3f} · profit factor {tf_factor} · avg R {tf_r}"
                )
        if backtest.by_regime:
            for regime, regime_metrics in backtest.by_regime:
                win_rate = (f"{regime_metrics.win_rate * 100:.1f}%"
                            if regime_metrics.win_rate is not None else "n/a")
                expectancy = regime_metrics.expectancy_price_units
                r_text = (f"{regime_metrics.average_r_multiple:+.2f}R"
                          if regime_metrics.average_r_multiple is not None else "n/a")
                lines.append(
                    f"By regime {regime}: trades {regime_metrics.total_trades} · win rate {win_rate} · "
                    f"expectancy {expectancy:+.3f} price units · avg R {r_text}"
                )
        elif not backtest.trades:
            lines.append("By regime: no completed hypothetical trades.")
        if backtest.trades:
            lines.append("Recent hypothetical trades:")
            for trade in backtest.trades[-5:]:
                r_value = f" · {trade.r_multiple:+.2f}R" if trade.r_multiple is not None else ""
                lines.append(
                    f"{trade.scenario.value} {trade.timeframe.value} [{trade.regime}] · entry {trade.entry_price:.2f} "
                    f"@ {trade.entry_timestamp.strftime('%m-%d %H:%M')} UTC → exit {trade.exit_price:.2f} "
                    f"· {trade.outcome.value} · gross {trade.gross_pnl_price_units:+.2f} · net {trade.net_pnl_price_units:+.2f} "
                    f"price units{r_value} · {trade.exit_reason}"
                )
        else:
            lines.append("No hypothetical trades completed in the evaluation window.")
        for warning in backtest.warnings:
            lines.append(f"Warning: {warning}")
        lines.append("Simulated outcome under explicit assumptions; not a real order or evidence of profitability.")
        return "\n".join(lines)

    def _chart_levels(self, snapshot: DashboardAnalysis, item) -> list[dict]:
        levels: list[dict] = []
        for scenario in snapshot.scenarios:
            kind = scenario.kind.value
            if scenario.entry_reference is not None:
                ref = scenario.entry_reference
                levels.append({"price": (ref.low + ref.high) / 2,
                               "title": f"{kind} ENTRY/WATCH", "kind": "scenario_entry"})
            if scenario.stop_loss_reference is not None:
                ref = scenario.stop_loss_reference
                price = ref.high if scenario.direction.value == "BULLISH" else ref.low
                levels.append({"price": price, "title": f"{kind} INVALIDATION", "kind": "scenario_stop"})
            if scenario.target_references:
                ref = scenario.target_references[0]
                levels.append({"price": (ref.low + ref.high) / 2,
                               "title": f"{kind} TARGET", "kind": "scenario_target"})
        close = item.latest_close if item is not None else None

        def level_distance(level) -> float:
            return abs(level.price - close) if close is not None else 0.0

        if item is not None and item.levels is not None:
            # Keep the chart readable: show the nearest confirmed levels; the panel lists all.
            for level in sorted(item.levels.supports, key=level_distance)[:3]:
                levels.append({
                    "price": level.price,
                    "title": f"SUPPORT {level.price:.2f} · {level.touch_count}T · S{level.strength_score:.0f}",
                    "kind": "support",
                })
            for level in sorted(item.levels.resistances, key=level_distance)[:3]:
                levels.append({
                    "price": level.price,
                    "title": f"RESISTANCE {level.price:.2f} · {level.touch_count}T · S{level.strength_score:.0f}",
                    "kind": "resistance",
                })
        if item is not None and item.zones is not None:
            def zone_distance(zone) -> float:
                if close is None:
                    return 0.0
                return max(zone.low - close, 0.0, close - zone.high)

            active_confirmed = [zone for zone in item.zones.confirmed_zones
                                if zone.freshness.value != "INVALIDATED"]
            for zone in sorted(active_confirmed, key=zone_distance)[:2]:
                direction = zone.direction.value if zone.direction else "ZONE"
                kind = "zone_confirmed_demand" if direction == "DEMAND" else "zone_confirmed_supply"
                levels.append({"price": zone.low, "title": f"{direction} ZONE LOW (CONFIRMED)", "kind": kind})
                levels.append({"price": zone.high, "title": f"{direction} ZONE HIGH (CONFIRMED)", "kind": kind})
            for zone in sorted(item.zones.developing_zones, key=zone_distance)[:1]:
                direction = zone.direction.value if zone.direction else "UNRESOLVED"
                levels.append({"price": zone.low, "title": f"DEVELOPING {direction} LOW (UNCONFIRMED)", "kind": "zone_developing"})
                levels.append({"price": zone.high, "title": f"DEVELOPING {direction} HIGH (UNCONFIRMED)", "kind": "zone_developing"})
        return [
            level for level in levels
            if isinstance(level.get("price"), (int, float)) and math.isfinite(level["price"])
        ]

    @staticmethod
    def _chart_markers(item) -> list[dict]:
        markers: list[dict] = []
        if item is None or item.structure is None:
            return markers
        for event in item.structure.breaks[-15:]:
            bullish = event.direction.value == "BULLISH"
            markers.append({
                "timestamp": event.candle_timestamp.isoformat(),
                "position": "belowBar" if bullish else "aboveBar",
                "shape": "arrowUp" if bullish else "arrowDown",
                "color": "#21c58b" if bullish else "#ff5c6c",
                "text": f"{event.kind.value} {'▲' if bullish else '▼'}",
            })
        return markers

    def _on_tick(self, tick: Tick, state: str) -> None:
        self.bid_label.value_label.setText(f"{tick.bid:.2f}")
        self.ask_label.value_label.setText(f"{tick.ask:.2f}")
        self.spread_label.value_label.setText(f"{tick.ask - tick.bid:.2f}")
        self.tick_time.setText(tick.source_timestamp.strftime("%Y-%m-%d %H:%M:%S"))
        self.session_label.setText("Market open · receiving fresh broker ticks" if state == MarketState.LIVE.value else "Market closed or feed delayed · showing broker history")

    def _update_chart_status(self) -> None:
        context = "MT5 HISTORY + LIVE BAR" if self.feed_state == MarketState.LIVE.value else "MT5 HISTORY"
        self.chart_status.setText(f"{context} · {self.feed_state} · {self.current_timeframe.value}")

    def _on_status(self, state: str, detail: str) -> None:
        if state in {market_state.value for market_state in MarketState}:
            self.feed_state = state
        self._update_chart_status()
        self.market_state.setText(state)
        self.status_text.setText(f"●  {state}  ·  {detail}")
        self.bridge.statusChanged.emit(state + " · " + detail)
        self._run_chart_js(f"window.setChartState({json.dumps(state + ' · ' + detail)})")
        if state == MarketState.DISCONNECTED.value:
            self.session_label.setText("MT5 unavailable · automatic reconnect will retry")

    def _on_chart_loaded(self, ok: bool) -> None:
        self._chart_loaded = ok
        if ok:
            pending, self._pending_js = self._pending_js, []
            for script in pending:
                self.chart.page().runJavaScript(script)
            if self._gold_zones:
                self._apply_gold_zones()

    def _run_chart_js(self, script: str) -> None:
        if self._chart_loaded:
            self.chart.page().runJavaScript(script)
        else:
            self._pending_js.append(script)

    def _serialize_candle(self, c: Candle) -> dict:
        return {"timestamp": c.timestamp.astimezone(timezone.utc).isoformat(), "open": c.open,
                "high": c.high, "low": c.low, "close": c.close, "tick_volume": c.tick_volume}

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.thread.isRunning():
            from PySide6.QtCore import QMetaObject, Qt
            QMetaObject.invokeMethod(self.worker, "stop", Qt.ConnectionType.QueuedConnection)
            self.thread.wait(5000)
            if self.thread.isRunning():
                self.thread.quit()
                self.thread.wait(1000)
        event.accept()
