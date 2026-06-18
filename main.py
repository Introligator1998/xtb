"""XTB Portfolio Visualizer — interaktywna wizualizacja historii portfela.

Uruchomienie:  python main.py
Wymagania:     pip install -r requirements.txt

Architektura (separation of concerns):
  xtb_parser.py       – warstwa wejścia (parsowanie eksportu XTB)
  portfolio_engine.py – warstwa domenowa (kursy, FX, model portfela)
  theme.py            – tokeny designu + QSS
  main.py             – warstwa prezentacji (Qt) + wątek roboczy
"""

from __future__ import annotations

import sys
import traceback
from datetime import datetime
from typing import Optional

import numpy as np
import pandas as pd
import pyqtgraph as pg
from PyQt6.QtCore import QDate, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QFileDialog,
    QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QProgressBar,
    QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout,
    QWidget,
)

from portfolio_engine import (PortfolioModel, build_model, resample_last,
                              to_epoch_seconds)
from theme import ASSET_PALETTE, COLORS, QSS
from xtb_parser import CashEvent, Position, parse_file

ACCOUNT_CURRENCIES = {"PLN", "EUR", "USD", "GBP", "CHF", "CZK", "HUF", "RON"}


def sniff_account_currency(path: str) -> str:
    """Eksporty XTB mają nazwę w stylu 'PLN_12345678_...' — pierwsze trzy
    znaki to waluta rachunku."""
    from pathlib import Path
    token = Path(path).stem.split("_")[0].upper()
    return token if token in ACCOUNT_CURRENCIES else "PLN"

pg.setConfigOptions(antialias=True)

RESOLUTIONS = {"Dzienna": None, "Tygodniowa": "W-FRI", "Miesięczna": "ME"}
QUICK_RANGES = ["1M", "3M", "6M", "YTD", "1R", "MAX"]
AUTO_SYNC_MINUTES = 15          # odstęp automatycznego odświeżania notowań


# ---------------------------------------------------------------- helpers --

def fmt_money(value: float, currency: str = "") -> str:
    text = f"{value:,.2f}".replace(",", "\u202f").replace(".", ",")
    return f"{text}\u202f{currency}".strip()


def fmt_signed(value: float, currency: str = "") -> str:
    sign = "+" if value >= 0 else "\u2212"
    return f"{sign}{fmt_money(abs(value), currency)}"


def fmt_pct(value: float) -> str:
    sign = "+" if value >= 0 else "\u2212"
    return f"{sign}{abs(value) * 100:,.2f}".replace(".", ",") + "%"


def pnl_color(value: float) -> str:
    return COLORS["green"] if value >= 0 else COLORS["red"]


# ------------------------------------------------------------ data worker --

class DataWorker(QThread):
    """Pobiera notowania i buduje model poza wątkiem UI."""

    progressed = pyqtSignal(str)
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, positions: list[Position], base_currency: str,
                 dividends: list[CashEvent], account_currency: str,
                 force_refresh: bool = False):
        super().__init__()
        self._positions = positions
        self._base = base_currency
        self._dividends = dividends
        self._account = account_currency
        self._force = force_refresh

    def run(self) -> None:
        try:
            model = build_model(self._positions, self._base,
                                dividends=self._dividends,
                                account_currency=self._account,
                                progress=self.progressed.emit,
                                force_refresh=self._force)
            self.succeeded.emit(model)
        except Exception as exc:  # noqa: BLE001 – raportujemy do UI
            traceback.print_exc()
            self.failed.emit(str(exc))


# ---------------------------------------------------------------- widgets --

class KpiCard(QFrame):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(2)

        caption = QLabel(title.upper())
        caption.setObjectName("kpiTitle")
        self.value = QLabel("—")
        self.value.setObjectName("kpiValue")
        self.sub = QLabel(" ")
        self.sub.setObjectName("kpiSub")

        layout.addWidget(caption)
        layout.addWidget(self.value)
        layout.addWidget(self.sub)

    def update_values(self, value: str, sub: str = " ",
                      color: Optional[str] = None) -> None:
        self.value.setText(value)
        self.sub.setText(sub or " ")
        self.value.setStyleSheet(
            f"color: {color};" if color else f"color: {COLORS['text']};")


class AssetRow(QFrame):
    toggled = pyqtSignal()

    def __init__(self, symbol: str, color: str):
        super().__init__()
        self.symbol = symbol
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)

        dot = QLabel()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet(f"background:{color}; border-radius:5px;")

        self.checkbox = QCheckBox(symbol)
        self.checkbox.setChecked(True)
        self.checkbox.toggled.connect(lambda _state: self.toggled.emit())

        self.value_label = QLabel("")
        self.value_label.setObjectName("muted")
        self.value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        layout.addWidget(dot)
        layout.addWidget(self.checkbox)
        layout.addStretch()
        layout.addWidget(self.value_label)

    @property
    def checked(self) -> bool:
        return self.checkbox.isChecked()


class ChartView(QWidget):
    """Wykres pyqtgraph z krzyżem celowniczym i wypełnieniem zysk/strata."""

    hovered = pyqtSignal(object)  # int index lub None

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        axis = pg.DateAxisItem(orientation="bottom")
        self.plot = pg.PlotWidget(axisItems={"bottom": axis})
        self.plot.setBackground(COLORS["card"])
        self.plot.showGrid(x=True, y=True, alpha=0.12)
        self.plot.getPlotItem().getViewBox().setDefaultPadding(0.02)
        for side in ("bottom", "left"):
            ax = self.plot.getAxis(side)
            ax.setPen(pg.mkPen(COLORS["border_hi"]))
            ax.setTextPen(pg.mkPen(COLORS["muted"]))
        layout.addWidget(self.plot)

        accent = QColor(COLORS["accent"])
        muted = QColor(COLORS["muted"])

        # krzywe pomocnicze (niewidoczne) do wypełnień zysk/strata
        self._above = pg.PlotDataItem(pen=None)
        self._below = pg.PlotDataItem(pen=None)
        self._cost_fill = pg.PlotDataItem(pen=None)
        for item in (self._above, self._below, self._cost_fill):
            self.plot.addItem(item)

        green = QColor(COLORS["green"]); green.setAlpha(55)
        red = QColor(COLORS["red"]); red.setAlpha(55)
        self._fill_gain = pg.FillBetweenItem(
            self._above, self._cost_fill, brush=pg.mkBrush(green))
        self._fill_loss = pg.FillBetweenItem(
            self._cost_fill, self._below, brush=pg.mkBrush(red))
        self.plot.addItem(self._fill_gain)
        self.plot.addItem(self._fill_loss)

        self._cost_curve = pg.PlotDataItem(
            pen=pg.mkPen(muted, width=1.4, style=Qt.PenStyle.DashLine))
        self._value_curve = pg.PlotDataItem(pen=pg.mkPen(accent, width=2.4))
        self._realized_curve = pg.PlotDataItem(
            pen=pg.mkPen(QColor("#F59E0B"), width=1.4,
                         style=Qt.PenStyle.DotLine))
        self.plot.addItem(self._cost_curve)
        self.plot.addItem(self._value_curve)
        self.plot.addItem(self._realized_curve)

        self._asset_curves: dict[str, pg.PlotDataItem] = {}

        self._vline = pg.InfiniteLine(
            angle=90, movable=False,
            pen=pg.mkPen(COLORS["border_hi"], width=1))
        self._marker = pg.ScatterPlotItem(
            size=8, brush=pg.mkBrush(accent), pen=pg.mkPen("#0B0E14", width=2))
        self.plot.addItem(self._vline, ignoreBounds=True)
        self.plot.addItem(self._marker)
        self._vline.hide()

        self._x = np.array([])
        self._total = np.array([])
        self._proxy = pg.SignalProxy(
            self.plot.scene().sigMouseMoved, rateLimit=50,
            slot=self._on_mouse_moved)

    # ------------------------------------------------------------------
    def set_data(self, x: np.ndarray, total: np.ndarray, cost: np.ndarray,
                 assets: dict[str, tuple[np.ndarray, str]],
                 realized: Optional[np.ndarray],
                 show_cost: bool, show_assets: bool) -> None:
        self._x, self._total = x, total

        self._value_curve.setData(x, total)
        if show_cost and len(cost):
            above = np.maximum(total, cost)
            below = np.minimum(total, cost)
            self._cost_curve.setData(x, cost)
            self._cost_fill.setData(x, cost)
            self._above.setData(x, above)
            self._below.setData(x, below)
            self._fill_gain.show(); self._fill_loss.show()
            self._cost_curve.show()
        else:
            for item in (self._cost_curve, self._cost_fill,
                         self._above, self._below):
                item.setData([], [])
            self._fill_gain.hide(); self._fill_loss.hide()
            self._cost_curve.hide()

        if realized is not None and len(realized):
            self._realized_curve.setData(x, realized)
            self._realized_curve.show()
        else:
            self._realized_curve.setData([], [])
            self._realized_curve.hide()

        wanted = set(assets) if show_assets else set()
        for symbol in list(self._asset_curves):
            if symbol not in wanted:
                self.plot.removeItem(self._asset_curves.pop(symbol))
        if show_assets:
            for symbol, (series, color) in assets.items():
                if symbol not in self._asset_curves:
                    curve = pg.PlotDataItem(
                        pen=pg.mkPen(QColor(color), width=1.2))
                    curve.setZValue(-1)
                    self.plot.addItem(curve)
                    self._asset_curves[symbol] = curve
                self._asset_curves[symbol].setData(x, series)

        self.plot.getPlotItem().enableAutoRange()
        self._vline.hide()
        self._marker.setData([], [])

    def clear_data(self) -> None:
        self.set_data(np.array([]), np.array([]), np.array([]), {}, None,
                      show_cost=False, show_assets=False)

    # ------------------------------------------------------------------
    def _on_mouse_moved(self, event) -> None:
        if not len(self._x):
            return
        pos = event[0]
        if not self.plot.sceneBoundingRect().contains(pos):
            self._vline.hide()
            self._marker.setData([], [])
            self.hovered.emit(None)
            return
        point = self.plot.getPlotItem().getViewBox().mapSceneToView(pos)
        idx = int(np.clip(np.searchsorted(self._x, point.x()),
                          0, len(self._x) - 1))
        if idx > 0 and abs(self._x[idx - 1] - point.x()) < \
                abs(self._x[idx] - point.x()):
            idx -= 1
        self._vline.setPos(self._x[idx])
        self._vline.show()
        self._marker.setData([self._x[idx]], [self._total[idx]])
        self.hovered.emit(idx)


# -------------------------------------------------------------- main window --

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("XTB Portfolio Visualizer")
        self.resize(1320, 820)
        self.setMinimumSize(980, 640)

        self.model: Optional[PortfolioModel] = None
        self.positions: list[Position] = []
        self.dividends: list[CashEvent] = []
        self.account_currency: str = "PLN"
        self.worker: Optional[DataWorker] = None
        self.asset_rows: dict[str, AssetRow] = {}
        self.asset_colors: dict[str, str] = {}
        self._view_index: Optional[pd.DatetimeIndex] = None
        self._view_total: Optional[pd.Series] = None
        self._view_cost: Optional[pd.Series] = None

        self._is_refresh = False           # czy bieżący worker to odświeżenie
        self._last_sync: Optional[datetime] = None

        self._build_ui()

        # automatyczne odświeżanie notowań w tle
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(AUTO_SYNC_MINUTES * 60 * 1000)
        self._auto_timer.timeout.connect(self._auto_sync)

    # ----------------------------------------------------------- UI build --
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 14, 16, 8)
        root.setSpacing(12)

        root.addLayout(self._build_header())

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_empty_state())
        self.stack.addWidget(self._build_dashboard())
        root.addWidget(self.stack, stretch=1)

        self.progress = QProgressBar()
        self.progress.setFixedWidth(180)
        self.progress.setRange(0, 0)
        self.progress.hide()
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().showMessage(
            "Wczytaj plik wyeksportowany z xStation, aby rozpocząć.")

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title = QLabel("XTB Portfolio Visualizer")
        title.setObjectName("h1")
        subtitle = QLabel("Historyczna wartość aktywów · zysk / strata")
        subtitle.setObjectName("muted")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch()

        header.addWidget(QLabel("Waluta:"))
        self.currency_combo = QComboBox()
        self.currency_combo.addItems(["PLN", "EUR", "USD", "GBP", "CHF"])
        self.currency_combo.currentTextChanged.connect(self._on_currency_change)
        header.addWidget(self.currency_combo)

        header.addSpacing(6)
        self.sync_label = QLabel("")
        self.sync_label.setObjectName("muted")
        header.addWidget(self.sync_label)

        self.sync_btn = QPushButton("↻ Synchronizuj")
        self.sync_btn.setToolTip(
            "Pobierz najświeższe notowania (pomija pamięć podręczną)")
        self.sync_btn.clicked.connect(self._sync_now)
        self.sync_btn.setEnabled(False)
        header.addWidget(self.sync_btn)

        self.auto_cb = QCheckBox("Auto")
        self.auto_cb.setToolTip(
            f"Automatyczne odświeżanie notowań co {AUTO_SYNC_MINUTES} min")
        self.auto_cb.setChecked(True)
        self.auto_cb.toggled.connect(self._on_auto_toggled)
        header.addWidget(self.auto_cb)

        self.export_btn = QPushButton("Eksport PNG")
        self.export_btn.clicked.connect(self._export_png)
        self.export_btn.setEnabled(False)
        header.addWidget(self.export_btn)

        load_btn = QPushButton("Wczytaj plik XTB")
        load_btn.setObjectName("accent")
        load_btn.clicked.connect(self._open_file)
        header.addWidget(load_btn)
        return header

    def _build_empty_state(self) -> QWidget:
        wrapper = QFrame()
        wrapper.setObjectName("card")
        layout = QVBoxLayout(wrapper)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(10)

        icon = QLabel("📈")
        icon.setStyleSheet("font-size: 44px;")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head = QLabel("Brak danych portfela")
        head.setObjectName("h1")
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        info = QLabel(
            "W xStation otwórz Historię konta i wyeksportuj raport (xlsx)\n"
            "lub zapisz listę pozycji do pliku CSV, a następnie wczytaj go tutaj.\n"
            "Notowania historyczne zostaną pobrane automatycznie.")
        info.setObjectName("muted")
        info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        button = QPushButton("Wybierz plik…")
        button.setObjectName("accent")
        button.clicked.connect(self._open_file)

        layout.addWidget(icon)
        layout.addWidget(head)
        layout.addWidget(info)
        layout.addSpacing(6)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignCenter)
        return wrapper

    def _build_dashboard(self) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self._build_sidebar())

        main = QVBoxLayout()
        main.setSpacing(12)

        kpis = QHBoxLayout()
        kpis.setSpacing(12)
        self.kpi_value = KpiCard("Wartość portfela")
        self.kpi_cost = KpiCard("Kapitał zainwestowany")
        self.kpi_unrealized = KpiCard("Zysk / strata (niezreal.)")
        self.kpi_realized = KpiCard("Zysk zrealizowany")
        for card in (self.kpi_value, self.kpi_cost,
                     self.kpi_unrealized, self.kpi_realized):
            kpis.addWidget(card, stretch=1)
        main.addLayout(kpis)

        main.addWidget(self._build_controls())
        main.addWidget(self._build_chart_card(), stretch=1)
        layout.addLayout(main, stretch=1)
        return page

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("card")
        sidebar.setFixedWidth(272)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)

        head = QHBoxLayout()
        caption = QLabel("AKTYWA")
        caption.setObjectName("kpiTitle")
        all_btn = QPushButton("Wszystkie")
        all_btn.setObjectName("link")
        all_btn.clicked.connect(lambda: self._set_all_assets(True))
        none_btn = QPushButton("Żadne")
        none_btn.setObjectName("link")
        none_btn.clicked.connect(lambda: self._set_all_assets(False))
        head.addWidget(caption)
        head.addStretch()
        head.addWidget(all_btn)
        head.addWidget(none_btn)
        layout.addLayout(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        self.asset_list_layout = QVBoxLayout(inner)
        self.asset_list_layout.setContentsMargins(0, 0, 0, 0)
        self.asset_list_layout.setSpacing(2)
        self.asset_list_layout.addStretch()
        scroll.setWidget(inner)
        layout.addWidget(scroll, stretch=1)

        self.warnings_label = QLabel("")
        self.warnings_label.setObjectName("muted")
        self.warnings_label.setWordWrap(True)
        layout.addWidget(self.warnings_label)
        return sidebar

    def _build_controls(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(8)

        self.range_group = QButtonGroup(self)
        self.range_group.setExclusive(True)
        for name in QUICK_RANGES:
            chip = QPushButton(name)
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            self.range_group.addButton(chip)
            layout.addWidget(chip)
        self.range_group.buttonClicked.connect(self._on_quick_range)

        layout.addSpacing(10)
        layout.addWidget(QLabel("Od"))
        self.date_from = QDateEdit(calendarPopup=True)
        self.date_from.setDisplayFormat("dd.MM.yyyy")
        layout.addWidget(self.date_from)
        layout.addWidget(QLabel("do"))
        self.date_to = QDateEdit(calendarPopup=True)
        self.date_to.setDisplayFormat("dd.MM.yyyy")
        layout.addWidget(self.date_to)
        for edit in (self.date_from, self.date_to):
            edit.dateChanged.connect(self._on_manual_date)

        layout.addSpacing(10)
        layout.addWidget(QLabel("Rozdzielczość"))
        self.resolution_combo = QComboBox()
        self.resolution_combo.addItems(list(RESOLUTIONS))
        self.resolution_combo.currentTextChanged.connect(
            lambda _t: self._refresh_view())
        layout.addWidget(self.resolution_combo)

        layout.addStretch()
        self.show_cost_cb = QCheckBox("Kapitał")
        self.show_cost_cb.setChecked(True)
        self.show_assets_cb = QCheckBox("Linie aktywów")
        self.show_realized_cb = QCheckBox("Zysk zrealiz.")
        for cb in (self.show_cost_cb, self.show_assets_cb,
                   self.show_realized_cb):
            cb.toggled.connect(lambda _s: self._refresh_view())
            layout.addWidget(cb)
        return card

    def _build_chart_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)

        self.hover_label = QLabel(
            "Najedź kursorem na wykres, aby zobaczyć szczegóły · "
            "przewijaj, aby przybliżać")
        self.hover_label.setObjectName("hoverInfo")
        self.hover_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.hover_label)

        self.chart = ChartView()
        self.chart.hovered.connect(self._on_chart_hover)
        layout.addWidget(self.chart, stretch=1)
        return card

    # ------------------------------------------------------------ actions --
    def _open_file(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Wybierz plik eksportu XTB", "",
            "Eksport XTB (*.xlsx *.xls *.csv *.txt);;Wszystkie pliki (*)")
        if not path:
            return
        try:
            result = parse_file(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Błąd pliku", str(exc))
            return
        self.positions = result.positions
        self.dividends = result.dividends
        self.account_currency = sniff_account_currency(path)
        self.statusBar().showMessage(
            f"Wczytano {len(result.open_positions)} otwartych i "
            f"{len(result.closed_positions)} zamkniętych pozycji "
            f"– pobieranie notowań…")
        self._start_worker()

    def _on_currency_change(self, _currency: str) -> None:
        if self.positions:
            self._start_worker()

    def _sync_now(self) -> None:
        """Ręczna synchronizacja — wymusza pobranie świeżych notowań."""
        if self.positions:
            self._start_worker(force_refresh=True, refresh=True)

    def _auto_sync(self) -> None:
        """Cykliczne odświeżanie w tle (pomija weekendy — giełdy zamknięte)."""
        if (not self.positions
                or (self.worker is not None and self.worker.isRunning())):
            return
        if datetime.now().weekday() >= 5:   # 5 = sobota, 6 = niedziela
            return
        self._start_worker(force_refresh=True, refresh=True, silent=True)

    def _on_auto_toggled(self, enabled: bool) -> None:
        if enabled and self.model is not None:
            self._auto_timer.start()
        else:
            self._auto_timer.stop()

    def _start_worker(self, force_refresh: bool = False,
                      refresh: bool = False, silent: bool = False) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        self._is_refresh = refresh
        self.sync_btn.setEnabled(False)
        self.sync_btn.setText("↻ Synchronizuję…")
        if not silent:
            self.progress.show()
        self.worker = DataWorker(self.positions,
                                 self.currency_combo.currentText(),
                                 self.dividends, self.account_currency,
                                 force_refresh=force_refresh)
        self.worker.progressed.connect(self.statusBar().showMessage)
        self.worker.succeeded.connect(self._on_model_ready)
        self.worker.failed.connect(self._on_model_failed)
        self.worker.finished.connect(self.progress.hide)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()

    def _on_worker_finished(self) -> None:
        self.sync_btn.setEnabled(self.model is not None)
        self.sync_btn.setText("↻ Synchronizuj")

    def _update_sync_label(self) -> None:
        if self._last_sync is not None:
            self.sync_label.setText(
                f"Notowania z {self._last_sync.strftime('%H:%M')}")

    def _on_model_failed(self, message: str) -> None:
        if self._is_refresh:
            # przy odświeżaniu nie blokujemy widoku — zostaje poprzedni model
            self.statusBar().showMessage(
                "Synchronizacja nie powiodła się – pokazuję ostatnie dane.")
            return
        QMessageBox.warning(self, "Pobieranie danych", message)
        self.statusBar().showMessage("Nie udało się zbudować modelu portfela.")

    def _on_model_ready(self, model: PortfolioModel) -> None:
        # zachowaj stan UI, jeśli to odświeżenie tego samego portfela
        prev_symbols = (set(self.asset_rows) if self._is_refresh else set())
        selected = self._selected_symbols() if self._is_refresh else []
        d_from, d_to = (self.date_from.date(), self.date_to.date())

        self.model = model
        self._last_sync = datetime.now()
        self._update_sync_label()

        same_assets = (self._is_refresh and set(model.symbols) == prev_symbols)
        if same_assets:
            self._restore_selection(selected)
        else:
            self._populate_assets()
        if same_assets:
            self._restore_dates(d_from, d_to)
        else:
            self._init_dates()

        self.stack.setCurrentIndex(1)
        self.export_btn.setEnabled(True)
        self.sync_btn.setEnabled(True)
        if self.auto_cb.isChecked():
            self._auto_timer.start()

        when = self._last_sync.strftime("%H:%M:%S")
        message = (f"Zsynchronizowano {when} · " if self._is_refresh
                   else "Gotowe: ")
        message += (f"{len(model.symbols)} aktywów · "
                    f"{model.open_count} pozycji otwartych · "
                    f"{model.closed_count} zamkniętych · waluta "
                    f"{model.base_currency}.")
        if model.warnings:
            unique = sorted(set(model.warnings))
            self.warnings_label.setText("⚠ " + " · ".join(unique[:3]))
            message += f"  ⚠ Ostrzeżenia: {len(unique)}"
        else:
            self.warnings_label.setText("")
        self.statusBar().showMessage(message)
        self._is_refresh = False
        self._refresh_view()

    # ------------------------------------------------------------ assets --
    def _populate_assets(self) -> None:
        for row in self.asset_rows.values():
            row.setParent(None)
            row.deleteLater()
        self.asset_rows.clear()
        self.asset_colors.clear()
        assert self.model is not None
        for i, symbol in enumerate(self.model.symbols):
            color = ASSET_PALETTE[i % len(ASSET_PALETTE)]
            self.asset_colors[symbol] = color
            row = AssetRow(symbol, color)
            row.toggled.connect(self._refresh_view)
            self.asset_rows[symbol] = row
            self.asset_list_layout.insertWidget(
                self.asset_list_layout.count() - 1, row)

    def _set_all_assets(self, state: bool) -> None:
        for row in self.asset_rows.values():
            row.checkbox.blockSignals(True)
            row.checkbox.setChecked(state)
            row.checkbox.blockSignals(False)
        self._refresh_view()

    def _restore_selection(self, selected: list[str]) -> None:
        """Przywraca zaznaczenia aktywów po odświeżeniu (bez przebudowy listy)."""
        wanted = set(selected)
        for symbol, row in self.asset_rows.items():
            row.checkbox.blockSignals(True)
            row.checkbox.setChecked(symbol in wanted)
            row.checkbox.blockSignals(False)

    def _selected_symbols(self) -> list[str]:
        return [s for s, row in self.asset_rows.items() if row.checked]

    # ------------------------------------------------------------- dates --
    def _init_dates(self) -> None:
        assert self.model is not None
        start = self.model.timeline[0]
        end = self.model.timeline[-1]
        for edit, value in ((self.date_from, start), (self.date_to, end)):
            edit.blockSignals(True)
            edit.setDateRange(QDate(start.year, start.month, start.day),
                              QDate(end.year, end.month, end.day))
            edit.setDate(QDate(value.year, value.month, value.day))
            edit.blockSignals(False)
        for chip in self.range_group.buttons():
            if chip.text() == "MAX":
                chip.setChecked(True)

    def _restore_dates(self, d_from: QDate, d_to: QDate) -> None:
        """Przywraca zakres dat po odświeżeniu, rozszerzając górną granicę
        kalendarzy do nowego 'dziś' (świeże notowania mogą dodać nowy dzień)."""
        assert self.model is not None
        start = self.model.timeline[0]
        end = self.model.timeline[-1]
        lo = QDate(start.year, start.month, start.day)
        hi = QDate(end.year, end.month, end.day)
        for edit, value in ((self.date_from, d_from), (self.date_to, d_to)):
            edit.blockSignals(True)
            edit.setDateRange(lo, hi)
            edit.setDate(min(max(value, lo), hi))
            edit.blockSignals(False)

    def _on_quick_range(self, button: QPushButton) -> None:
        if self.model is None:
            return
        end = self.model.timeline[-1]
        name = button.text()
        if name == "MAX":
            start = self.model.timeline[0]
        elif name == "YTD":
            start = pd.Timestamp(end.year, 1, 1)
        else:
            months = {"1M": 1, "3M": 3, "6M": 6, "1R": 12}[name]
            start = end - pd.DateOffset(months=months)
        start = max(start, self.model.timeline[0])
        for edit, value in ((self.date_from, start), (self.date_to, end)):
            edit.blockSignals(True)
            edit.setDate(QDate(value.year, value.month, value.day))
            edit.blockSignals(False)
        self._refresh_view()

    def _on_manual_date(self) -> None:
        checked = self.range_group.checkedButton()
        if checked is not None:
            self.range_group.setExclusive(False)
            checked.setChecked(False)
            self.range_group.setExclusive(True)
        self._refresh_view()

    # ------------------------------------------------------------ refresh --
    def _refresh_view(self) -> None:
        if self.model is None:
            return
        cur = self.model.base_currency
        d0 = pd.Timestamp(self.date_from.date().toPyDate())
        d1 = pd.Timestamp(self.date_to.date().toPyDate())
        if d0 > d1:
            d0, d1 = d1, d0
        symbols = self._selected_symbols()

        if not symbols:
            self.chart.clear_data()
            for card in (self.kpi_value, self.kpi_cost,
                         self.kpi_unrealized, self.kpi_realized):
                card.update_values("—")
            self.hover_label.setText("Zaznacz co najmniej jedno aktywo.")
            return

        rule = RESOLUTIONS[self.resolution_combo.currentText()]
        values = resample_last(self.model.values.loc[d0:d1, symbols], rule)
        costs = resample_last(self.model.costs.loc[d0:d1, symbols], rule)
        realized = resample_last(self.model.realized.loc[d0:d1], rule)
        dividends = resample_last(self.model.dividends_cum.loc[d0:d1], rule)
        if values.empty:
            self.chart.clear_data()
            return
        costs = costs.reindex(values.index).ffill().fillna(0.0)
        realized = realized.reindex(values.index).ffill().fillna(0.0)
        dividends = dividends.reindex(values.index).ffill().fillna(0.0)

        total = values.sum(axis=1)
        cost_total = costs.sum(axis=1)
        self._view_index = values.index
        self._view_total = total
        self._view_cost = cost_total

        x = to_epoch_seconds(values.index)
        assets = {
            symbol: (values[symbol].to_numpy(), self.asset_colors[symbol])
            for symbol in symbols
        }
        realized_arr = (realized.to_numpy()
                        if self.show_realized_cb.isChecked() else None)
        self.chart.set_data(
            x, total.to_numpy(), cost_total.to_numpy(), assets, realized_arr,
            show_cost=self.show_cost_cb.isChecked(),
            show_assets=self.show_assets_cb.isChecked(),
        )

        # --- KPI dla końca wybranego zakresu -------------------------------
        end_value = float(total.iloc[-1])
        end_cost = float(cost_total.iloc[-1])
        unrealized = end_value - end_cost
        pct = unrealized / end_cost if end_cost else 0.0
        realized_range = float(realized.iloc[-1] - realized.iloc[0])
        dividends_range = float(dividends.iloc[-1] - dividends.iloc[0])

        change = end_value - float(total.iloc[0])
        self.kpi_value.update_values(
            fmt_money(end_value, cur),
            f"{fmt_signed(change, cur)} w wybranym okresie")
        self.kpi_cost.update_values(
            fmt_money(end_cost, cur), "koszt otwartych pozycji")
        self.kpi_unrealized.update_values(
            fmt_signed(unrealized, cur), fmt_pct(pct), pnl_color(unrealized))
        self.kpi_realized.update_values(
            fmt_signed(realized_range, cur),
            f"w tym dywidendy: {fmt_signed(dividends_range, cur)}",
            pnl_color(realized_range))

        # wartości aktywów w panelu bocznym
        for symbol, row in self.asset_rows.items():
            if symbol in values.columns:
                row.value_label.setText(
                    fmt_money(float(values[symbol].iloc[-1]), cur))
            else:
                row.value_label.setText("")

    # -------------------------------------------------------------- hover --
    def _on_chart_hover(self, index) -> None:
        if (index is None or self._view_index is None
                or self._view_total is None or self._view_cost is None
                or index >= len(self._view_index)):
            self.hover_label.setText(
                "Najedź kursorem na wykres, aby zobaczyć szczegóły · "
                "przewijaj, aby przybliżać")
            return
        cur = self.model.base_currency if self.model else ""
        date = self._view_index[index]
        value = float(self._view_total.iloc[index])
        cost = float(self._view_cost.iloc[index])
        pnl = value - cost
        pct = pnl / cost if cost else 0.0
        color = pnl_color(pnl)
        self.hover_label.setText(
            f"<b>{date.strftime('%d.%m.%Y')}</b>"
            f" &nbsp;·&nbsp; Wartość: <b>{fmt_money(value, cur)}</b>"
            f" &nbsp;·&nbsp; Zainwestowano: {fmt_money(cost, cur)}"
            f" &nbsp;·&nbsp; Z/S: <b style='color:{color}'>"
            f"{fmt_signed(pnl, cur)} ({fmt_pct(pct)})</b>")

    # ------------------------------------------------------------- export --
    def _export_png(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self, "Zapisz wykres", "portfel.png", "Obraz PNG (*.png)")
        if not path:
            return
        from pyqtgraph.exporters import ImageExporter
        exporter = ImageExporter(self.chart.plot.plotItem)
        exporter.parameters()["width"] = 1920
        exporter.export(path)
        self.statusBar().showMessage(f"Zapisano wykres: {path}")


# ----------------------------------------------------------------- entry --

def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("XTB Portfolio Visualizer")
    font = QFont("Inter")
    font.setPointSize(10)
    app.setFont(font)
    app.setStyleSheet(QSS)

    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
