"""Silnik danych: rekonstrukcja historycznej wartości portfela.

Eksport XTB nie zawiera historycznych wycen, więc model jest odtwarzany:
  1. z pliku znamy *co* i *kiedy* było w portfelu (pozycje + dywidendy),
  2. dzienne kursy instrumentów pobieramy z Yahoo Finance (yfinance),
  3. wszystko przeliczamy do wybranej waluty bazowej po dziennym kursie FX.

Wynik (PortfolioModel) to ramki pandas indeksowane dziennie:
  * values        – wartość rynkowa każdego aktywa,
  * costs         – kapitał zainwestowany (koszt nabycia otwartych pozycji,
                    FX z dnia otwarcia),
  * realized      – skumulowany zysk zrealizowany (zamknięte pozycje
                    + dywidendy netto),
  * dividends_cum – skumulowane dywidendy netto (część `realized`).

Zysk z zamkniętych pozycji: preferowana jest kolumna Profit/Loss z pliku
(uwzględnia mnożniki kontraktów CFD), przeliczana z waluty rachunku do
bazowej po kursie z dnia zamknięcia. Gdy jej brak — liczymy z cen
otwarcia/zamknięcia. Dzięki temu pozycje CFD (np. COCOA), dla których
nie ma notowań w Yahoo, nadal wnoszą swój wynik do podsumowania.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pandas as pd

from xtb_parser import CashEvent, Position


def to_epoch_seconds(index: pd.DatetimeIndex) -> np.ndarray:
    """Epoch w sekundach NIEZALEŻNIE od jednostki indeksu.

    pandas >= 2 przechowuje daty w rozdzielczości s/ms/us/ns zależnie od
    źródła (np. daty z Excela w pandas 3 mają 'us'). Dzielenie int64 przez
    stałą 1e9 zakłada 'ns' i dla innych jednostek ściska oś czasu nawet
    1000-krotnie. `as_unit("s")` konwertuje jawnie do sekund.
    """
    idx = pd.DatetimeIndex(index)
    try:
        return idx.as_unit("s").asi8.astype(np.float64)
    except (AttributeError, TypeError):  # pandas < 2.0
        return idx.asi8.astype(np.float64) / 1e9


def _as_ns(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Ujednolica indeks dat do nanosekund (no-op dla starszych pandas)."""
    try:
        return pd.DatetimeIndex(index).as_unit("ns")
    except (AttributeError, TypeError):
        return pd.DatetimeIndex(index)

# --- mapowanie sufiksów XTB -> (sufiks Yahoo, waluta, mnożnik ceny) --------
# mnożnik 0.01 dla rynków notowanych w pensach (GBp -> GBP)
SUFFIX_MAP: dict[str, tuple[str, str, float]] = {
    "US": ("",    "USD", 1.0),
    "UK": (".L",  "GBP", 0.01),
    "PL": (".WA", "PLN", 1.0),
    "DE": (".DE", "EUR", 1.0),
    "NL": (".AS", "EUR", 1.0),
    "FR": (".PA", "EUR", 1.0),
    "ES": (".MC", "EUR", 1.0),
    "IT": (".MI", "EUR", 1.0),
    "BE": (".BR", "EUR", 1.0),
    "PT": (".LS", "EUR", 1.0),
    "FI": (".HE", "EUR", 1.0),
    "AT": (".VI", "EUR", 1.0),
    "IE": (".IR", "EUR", 1.0),
    "CH": (".SW", "CHF", 1.0),
    "SE": (".ST", "SEK", 1.0),
    "NO": (".OL", "NOK", 1.0),
    "DK": (".CO", "DKK", 1.0),
    "CZ": (".PR", "CZK", 1.0),
    "HU": (".BD", "HUF", 1.0),
    "CA": (".TO", "CAD", 1.0),
    "JP": (".T",  "JPY", 1.0),
    "HK": (".HK", "HKD", 1.0),
    "AU": (".AX", "AUD", 1.0),
}


def map_symbol(xtb_symbol: str) -> tuple[str, str, float]:
    """Zwraca (ticker Yahoo, waluta instrumentu, mnożnik ceny)."""
    sym = xtb_symbol.strip().upper()
    if "." in sym:
        base, suffix = sym.rsplit(".", 1)
        if suffix in SUFFIX_MAP:
            ysuf, cur, scale = SUFFIX_MAP[suffix]
            return base + ysuf, cur, scale
    return sym, "USD", 1.0  # brak sufiksu – najczęściej instrument w USD


# ---------------------------------------------------------------------------

class PriceService:
    """Pobieranie dziennych kursów zamknięcia z cache'em na dysku."""

    def __init__(self, cache_dir: Optional[Path] = None,
                 max_age_hours: float = 12.0, force_refresh: bool = False):
        self.cache_dir = Path(cache_dir or Path.home() / ".cache" / "xtb_viz")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_age = max_age_hours * 3600
        # force_refresh = pomiń odczyt cache i pobierz świeże notowania
        self.force_refresh = force_refresh

    # -- pojedynczy instrument ------------------------------------------------
    def get_close(self, ticker: str, start: pd.Timestamp,
                  end: pd.Timestamp) -> pd.Series:
        if not self.force_refresh:
            cached = self._read_cache(ticker, start, end)
            if cached is not None:
                return cached

        import yfinance as yf
        hist = yf.Ticker(ticker).history(
            start=(start - pd.Timedelta(days=7)).date(),
            end=(end + pd.Timedelta(days=1)).date(),
            interval="1d", auto_adjust=False,
        )
        if hist is None or hist.empty or "Close" not in hist:
            raise LookupError(f"Brak notowań dla '{ticker}'")
        series = hist["Close"].copy()
        series.index = _as_ns(
            pd.to_datetime(series.index).tz_localize(None).normalize())
        series = series[~series.index.duplicated(keep="last")].sort_index()
        self._write_cache(ticker, series)
        return series

    # -- kurs wymiany cur -> base ----------------------------------------------
    def get_fx(self, cur: str, base: str, start: pd.Timestamp,
               end: pd.Timestamp) -> pd.Series:
        if cur == base:
            idx = pd.date_range(start, end, freq="D")
            return pd.Series(1.0, index=idx)
        try:
            return self.get_close(f"{cur}{base}=X", start, end)
        except Exception:
            inverse = self.get_close(f"{base}{cur}=X", start, end)
            return 1.0 / inverse

    # -- cache ------------------------------------------------------------------
    def _cache_path(self, ticker: str) -> Path:
        safe = ticker.replace("=", "_").replace("^", "_").replace("/", "_")
        return self.cache_dir / f"{safe}.csv"

    def _read_cache(self, ticker: str, start: pd.Timestamp,
                    end: pd.Timestamp) -> Optional[pd.Series]:
        path = self._cache_path(ticker)
        if not path.exists():
            return None
        if time.time() - path.stat().st_mtime > self.max_age:
            return None
        try:
            df = pd.read_csv(path, index_col=0, parse_dates=True)
            series = df.iloc[:, 0].astype(float)
            series.index = _as_ns(series.index)
        except Exception:
            return None
        if series.empty:
            return None
        if series.index.min() > start + pd.Timedelta(days=7):
            return None
        if series.index.max() < end - pd.Timedelta(days=5):
            return None
        return series

    def _write_cache(self, ticker: str, series: pd.Series) -> None:
        try:
            series.to_frame("close").to_csv(self._cache_path(ticker))
        except OSError:
            pass


# ---------------------------------------------------------------------------

@dataclass
class PortfolioModel:
    base_currency: str
    account_currency: str
    timeline: pd.DatetimeIndex
    values: pd.DataFrame          # wartość rynkowa per symbol
    costs: pd.DataFrame           # kapitał zainwestowany per symbol
    realized: pd.Series           # skumulowany zysk zrealizowany + dywidendy
    dividends_cum: pd.Series      # skumulowane dywidendy netto
    positions: list[Position]
    warnings: list[str] = field(default_factory=list)

    @property
    def symbols(self) -> list[str]:
        return list(self.values.columns)

    @property
    def open_count(self) -> int:
        return sum(1 for p in self.positions if p.is_open)

    @property
    def closed_count(self) -> int:
        return sum(1 for p in self.positions if not p.is_open)


def build_model(positions: list[Position], base_currency: str,
                dividends: Optional[list[CashEvent]] = None,
                account_currency: str = "PLN",
                price_service: Optional[PriceService] = None,
                progress: Optional[Callable[[str], None]] = None,
                force_refresh: bool = False,
                ) -> PortfolioModel:
    """Buduje dzienny model wartości portfela w walucie bazowej."""
    svc = price_service or PriceService(force_refresh=force_refresh)
    report = progress or (lambda _msg: None)
    dividends = dividends or []

    start = min(p.open_time for p in positions).normalize()
    end = pd.Timestamp.today().normalize()
    timeline = _as_ns(pd.date_range(start, end, freq="D"))

    by_symbol: dict[str, list[Position]] = {}
    for p in positions:
        by_symbol.setdefault(p.symbol, []).append(p)

    fx_cache: dict[str, Optional[pd.Series]] = {}
    warnings: list[str] = []

    def fx_series(cur: str) -> Optional[pd.Series]:
        if cur not in fx_cache:
            try:
                report(f"Kurs walutowy {cur}/{base_currency}…")
                raw = svc.get_fx(cur, base_currency, start, end)
                fx_cache[cur] = raw.reindex(timeline).ffill().bfill()
            except Exception as exc:
                warnings.append(f"FX {cur}/{base_currency}: {exc}")
                fx_cache[cur] = None
        return fx_cache[cur]

    def fx_at(fx: Optional[pd.Series], when: pd.Timestamp) -> float:
        if fx is None:
            return 1.0
        if when < fx.index[0]:
            return float(fx.iloc[0])
        return float(fx.asof(when))

    values: dict[str, pd.Series] = {}
    costs: dict[str, pd.Series] = {}
    realized = pd.Series(0.0, index=timeline)
    fx_account = fx_series(account_currency)

    total = len(by_symbol)
    for n, (symbol, plist) in enumerate(sorted(by_symbol.items()), start=1):
        ticker, cur, scale = map_symbol(symbol)
        fx = fx_series(cur)

        # --- zysk zrealizowany (niezależny od dostępności notowań) ---------
        for pos in plist:
            if pos.close_time is None:
                continue
            c = pos.close_time.normalize()
            if pos.profit is not None:
                # kolumna Profit/Loss z pliku (waluta rachunku) — uwzględnia
                # mnożniki kontraktów CFD, prowizje wg raportu XTB
                pnl = pos.profit * fx_at(fx_account, c)
            elif pos.close_price is not None and fx is not None:
                pnl = (pos.side * pos.volume *
                       (pos.close_price - pos.open_price) * scale *
                       fx_at(fx, c))
            else:
                warnings.append(f"{symbol}: brak danych do wyliczenia "
                                f"zysku z zamkniętej pozycji")
                continue
            if c in realized.index:
                realized.loc[c:] += pnl

        # --- wycena historyczna ---------------------------------------------
        report(f"Pobieranie notowań {symbol} ({ticker})… [{n}/{total}]")
        try:
            px = svc.get_close(ticker, start, end)
        except Exception as exc:
            still_open = any(p.is_open for p in plist)
            note = " (wycena pominięta)" if still_open else ""
            warnings.append(f"{symbol}: brak notowań{note} – {exc}")
            continue
        if fx is None:
            warnings.append(f"{symbol}: brak kursu {cur}/{base_currency} "
                            f"– wycena pominięta")
            continue

        px_base = (px * scale).reindex(timeline).ffill() * fx

        volume = pd.Series(0.0, index=timeline)
        cost = pd.Series(0.0, index=timeline)
        for pos in plist:
            o = pos.open_time.normalize()
            c = pos.close_time.normalize() if pos.close_time is not None else None
            mask = (timeline >= o) if c is None else \
                   ((timeline >= o) & (timeline < c))
            signed_vol = pos.side * pos.volume
            volume[mask] += signed_vol
            cost[mask] += signed_vol * pos.open_price * scale * fx_at(fx, o)

        values[symbol] = (volume * px_base).fillna(0.0)
        costs[symbol] = cost

    # --- dywidendy (netto, waluta rachunku) ---------------------------------
    dividends_cum = pd.Series(0.0, index=timeline)
    for event in dividends:
        when = event.time.normalize()
        if when in dividends_cum.index:
            dividends_cum.loc[when:] += (event.amount *
                                         fx_at(fx_account, when))
    realized = realized + dividends_cum

    if not values:
        raise RuntimeError(
            "Nie udało się pobrać notowań dla żadnego aktywa. "
            "Sprawdź połączenie z internetem i symbole w pliku.\n" +
            "\n".join(warnings[:8])
        )

    return PortfolioModel(
        base_currency=base_currency,
        account_currency=account_currency,
        timeline=timeline,
        values=pd.DataFrame(values).sort_index(axis=1),
        costs=pd.DataFrame(costs).sort_index(axis=1),
        realized=realized,
        dividends_cum=dividends_cum,
        positions=positions,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------

def resample_last(df: pd.DataFrame | pd.Series, rule: Optional[str]):
    """Resampling 'ostatnia wartość' odporny na wersję pandas ('ME' vs 'M')."""
    if not rule:
        return df
    try:
        out = df.resample(rule).last()
    except ValueError:
        out = df.resample(rule.replace("ME", "M").replace("QE", "Q")).last()
    if isinstance(out, pd.DataFrame):
        return out.dropna(how="all")
    return out.dropna()
