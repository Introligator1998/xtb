"""Parser plików eksportowanych z platformy XTB (xStation).

Obsługiwane warianty eksportu:
  * raport .xlsx z arkuszami "Closed Positions" + "Cash Operations"
    (aktualny format eksportu z xStation) — pozycje otwarte są
    rekonstruowane z operacji "Stock purchase"/"Stock sale" metodą FIFO,
  * starsze raporty .xlsx z tabelami OPEN/CLOSED POSITION,
  * pliki .csv z listą pozycji (dowolny separator),
  * nagłówki polskie i angielskie.

Parser jest heurystyczny: skanuje wiersze w poszukiwaniu nagłówków tabel
i czyta dane niezależnie od ich położenia w arkuszu.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pandas as pd

# ---------------------------------------------------------------------------

@dataclass
class Position:
    symbol: str
    volume: float
    open_time: pd.Timestamp
    open_price: float
    close_time: Optional[pd.Timestamp] = None
    close_price: Optional[float] = None
    side: int = 1                      # 1 = long (BUY), -1 = short (SELL)
    profit: Optional[float] = None     # zysk z pliku (waluta rachunku)

    @property
    def is_open(self) -> bool:
        return self.close_time is None


@dataclass
class CashEvent:
    """Dywidenda / podatek od dywidendy (kwota w walucie rachunku)."""
    time: pd.Timestamp
    amount: float
    symbol: str
    kind: str  # 'dividend' | 'tax'


@dataclass
class ParseResult:
    positions: list[Position] = field(default_factory=list)
    dividends: list[CashEvent] = field(default_factory=list)

    @property
    def open_positions(self) -> list[Position]:
        return [p for p in self.positions if p.is_open]

    @property
    def closed_positions(self) -> list[Position]:
        return [p for p in self.positions if not p.is_open]


# --- tabele pozycji ---------------------------------------------------------
# kolejność synonimów = priorytet (np. "ticker" przed "instrument")
COLUMN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "symbol":      ("ticker", "symbol", "walor", "instrument"),
    "type":        ("type", "typ", "side", "rodzaj", "kierunek"),
    "volume":      ("volume", "wolumen", "lots", "loty", "ilość", "ilosc",
                    "quantity", "liczba"),
    "open_time":   ("open time", "czas otwarcia", "open date",
                    "data otwarcia", "otwarcie"),
    "open_price":  ("open price", "cena otwarcia", "kurs otwarcia"),
    "close_time":  ("close time", "czas zamknięcia", "czas zamkniecia",
                    "close date", "data zamknięcia", "data zamkniecia"),
    "close_price": ("close price", "cena zamknięcia", "cena zamkniecia",
                    "kurs zamknięcia", "kurs zamkniecia"),
    "profit":      ("profit/loss", "zysk/strata", "gross p/l", "gross profit",
                    "profit", "zysk brutto", "zysk", "p/l"),
}

# --- arkusz operacji gotówkowych --------------------------------------------
CASH_SYNONYMS: dict[str, tuple[str, ...]] = {
    "type":    ("type", "typ"),
    "ticker":  ("ticker", "symbol", "walor"),
    "time":    ("time", "czas", "data"),
    "amount":  ("amount", "kwota", "wartość", "wartosc"),
    "comment": ("comment", "komentarz"),
}

_BUY_WORDS = ("buy", "kupno", "long")
_SELL_WORDS = ("sell", "sprzedaż", "sprzedaz", "short")
_SKIP_SYMBOLS = ("", "nan", "none", "-", "total", "suma", "razem",
                 "profit/loss", "zysk/strata")

_PURCHASE_WORDS = ("stock purchase", "stocks purchase", "purchase",
                   "zakup akcji", "zakup")
_SALE_WORDS = ("stock sale", "stocks sale", "sale",
               "sprzedaż akcji", "sprzedaz akcji", "sprzedaż", "sprzedaz")
_DIVIDEND_WORDS = ("dividend", "dywidenda")
_TAX_WORDS = ("withholding tax", "podatek u źródła", "podatek u zrodla",
              "podatek od dywidendy")

# OPEN BUY 6/6.1412 @ 164.10  |  OPEN BUY 0.3217 @ 410.67  |  CLOSE BUY 3 @ 80
_TRADE_COMMENT_RE = re.compile(
    r"\b(OPEN|CLOSE)\s+(BUY|SELL)\s+([\d.,]+)(?:\s*/\s*[\d.,]+)?\s*@\s*([\d.,]+)",
    re.IGNORECASE)

_TIME_FORMATS = (
    "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y",
    "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y.%m.%d",
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
    "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y",
)

# ---------------------------------------------------------------------------

def _norm(value) -> str:
    return re.sub(r"\s+", " ", str(value)).strip().lower()


def _ns(ts: pd.Timestamp) -> pd.Timestamp:
    """Ujednolica znacznik czasu do nanosekund — daty z Excela mają
    w pandas 3 rozdzielczość 'us', co psuje obliczenia zakładające 'ns'."""
    try:
        return ts.as_unit("ns")
    except (AttributeError, TypeError):  # pandas < 2.0
        return ts


def _match_header(cells, synonyms: dict[str, tuple[str, ...]],
                  required: tuple[str, ...]) -> dict[str, int]:
    """Mapuje pole -> indeks kolumny z priorytetem wg kolejności synonimów."""
    names = [_norm(c) for c in cells]
    mapping: dict[str, int] = {}
    used: set[int] = set()
    for fieldname, syns in synonyms.items():
        for syn in syns:
            found = next(
                (i for i, n in enumerate(names)
                 if i not in used and n and
                 (n == syn or n.startswith(syn + " "))), None)
            if found is not None:
                mapping[fieldname] = found
                used.add(found)
                break
    if all(r in mapping for r in required):
        return mapping
    return {}


def _to_float(value) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return None if pd.isna(value) else float(value)
    text = str(value).replace("\xa0", "").replace(" ", "").strip()
    if not text or text in ("-", "—"):
        return None
    text = text.replace(",", ".")
    text = re.sub(r"[^0-9.\-+eE]", "", text)
    try:
        return float(text)
    except ValueError:
        return None


def _to_time(value) -> Optional[pd.Timestamp]:
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        if pd.isna(value):
            return None
        return _ns(value.tz_localize(None) if value.tzinfo else value)
    if hasattr(value, "year") and hasattr(value, "month"):
        try:
            return _ns(pd.Timestamp(value))
        except Exception:
            pass
    text = str(value).strip()
    if not text or text.lower() in ("nan", "nat", "-", "none"):
        return None
    for fmt in _TIME_FORMATS:
        try:
            return _ns(pd.Timestamp(pd.to_datetime(text, format=fmt)))
        except (ValueError, TypeError):
            continue
    try:
        return _ns(pd.Timestamp(pd.to_datetime(text, dayfirst=True)))
    except Exception:
        return None


# ------------------------------------------------- tabele pozycji ----------

def _scan_positions(df: pd.DataFrame) -> list[Position]:
    positions: list[Position] = []
    rows = df.values.tolist()
    i = 0
    while i < len(rows):
        mapping = _match_header(rows[i], COLUMN_SYNONYMS,
                                required=("symbol", "open_time", "open_price"))
        if not mapping:
            i += 1
            continue
        i += 1
        while i < len(rows):
            row = rows[i]

            def get(fieldname):
                idx = mapping.get(fieldname)
                return row[idx] if idx is not None and idx < len(row) else None

            symbol = _norm(get("symbol"))
            if symbol in _SKIP_SYMBOLS:
                break  # koniec tabeli / wiersz podsumowania
            if _match_header(row, COLUMN_SYNONYMS,
                             required=("symbol", "open_time", "open_price")):
                break  # kolejna tabela

            open_time = _to_time(get("open_time"))
            open_price = _to_float(get("open_price"))
            volume = _to_float(get("volume"))
            if open_time is None or open_price is None or not volume:
                i += 1
                continue

            type_text = _norm(get("type"))
            side = 1
            if any(w in type_text for w in _SELL_WORDS):
                side = -1
            elif type_text and not any(w in type_text for w in _BUY_WORDS):
                i += 1
                continue  # np. "dividend", "deposit"

            positions.append(Position(
                symbol=str(get("symbol")).strip(),
                volume=abs(volume),
                open_time=open_time,
                open_price=open_price,
                close_time=_to_time(get("close_time")),
                close_price=_to_float(get("close_price")),
                side=side,
                profit=_to_float(get("profit")),
            ))
            i += 1
        i += 1
    return positions


# --------------------------------------- arkusz Cash Operations ------------

def _scan_cash_operations(df: pd.DataFrame) -> tuple[list[Position],
                                                     list[CashEvent]]:
    """Rekonstruuje otwarte pozycje akcyjne z operacji kupna/sprzedaży (FIFO)
    oraz zbiera dywidendy i podatki od dywidend."""
    lots: dict[str, list[Position]] = {}
    dividends: list[CashEvent] = []
    rows = df.values.tolist()
    i = 0
    while i < len(rows):
        mapping = _match_header(rows[i], CASH_SYNONYMS,
                                required=("type", "time", "amount", "comment"))
        if not mapping:
            i += 1
            continue
        i += 1
        events = []  # (time, kind, ticker, volume, price, amount)
        while i < len(rows):
            row = rows[i]

            def get(fieldname):
                idx = mapping.get(fieldname)
                return row[idx] if idx is not None and idx < len(row) else None

            typ = _norm(get("type"))
            time = _to_time(get("time"))
            if typ in ("", "nan", "none", "total", "suma", "razem"):
                break
            if time is None:
                i += 1
                continue
            ticker = str(get("ticker") or "").strip()
            amount = _to_float(get("amount")) or 0.0
            comment = str(get("comment") or "")

            if any(w in typ for w in _PURCHASE_WORDS + _SALE_WORDS) and ticker:
                match = _TRADE_COMMENT_RE.search(comment)
                if match:
                    volume = _to_float(match.group(3))
                    price = _to_float(match.group(4))
                    if volume and price:
                        is_sale = (any(w in typ for w in _SALE_WORDS)
                                   or match.group(1).upper() == "CLOSE")
                        events.append((time, "sale" if is_sale else "buy",
                                       ticker, volume, price))
            elif any(w in typ for w in _TAX_WORDS) and ticker:
                dividends.append(CashEvent(time, amount, ticker, "tax"))
            elif any(w in typ for w in _DIVIDEND_WORDS) and ticker:
                dividends.append(CashEvent(time, amount, ticker, "dividend"))
            i += 1

        # FIFO: kupna tworzą loty, sprzedaże konsumują najstarsze loty.
        # Skonsumowane loty są odrzucane — zamknięte pozycje pochodzą
        # z arkusza "Closed Positions" (unikamy podwójnego liczenia).
        for time, kind, ticker, volume, price in sorted(events,
                                                        key=lambda e: e[0]):
            if kind == "buy":
                lots.setdefault(ticker, []).append(Position(
                    symbol=ticker, volume=volume,
                    open_time=time, open_price=price))
            else:
                remaining = volume
                queue = lots.get(ticker, [])
                while remaining > 1e-9 and queue:
                    lot = queue[0]
                    take = min(lot.volume, remaining)
                    lot.volume -= take
                    remaining -= take
                    if lot.volume <= 1e-9:
                        queue.pop(0)
        i += 1

    open_positions = [lot for queue in lots.values() for lot in queue
                      if lot.volume > 1e-9]
    return open_positions, dividends


# ---------------------------------------------------------------------------

def parse_file(path: str | Path) -> ParseResult:
    """Parsuje plik eksportu XTB.

    Returns:
        ParseResult z pozycjami (otwartymi i zamkniętymi) oraz dywidendami.
    Raises:
        ValueError: gdy w pliku nie znaleziono żadnych pozycji.
    """
    path = Path(path)
    positions: list[Position] = []
    dividends: list[CashEvent] = []

    if path.suffix.lower() in (".xlsx", ".xls"):
        sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object)
        frames = list(sheets.values())
    else:
        try:
            frames = [pd.read_csv(path, sep=None, engine="python",
                                  header=None, dtype=object,
                                  encoding="utf-8-sig")]
        except UnicodeDecodeError:
            frames = [pd.read_csv(path, sep=None, engine="python",
                                  header=None, dtype=object,
                                  encoding="cp1250")]

    for frame in frames:
        positions.extend(_scan_positions(frame))
        cash_positions, cash_dividends = _scan_cash_operations(frame)
        positions.extend(cash_positions)
        dividends.extend(cash_dividends)

    # deduplikacja (otwarte pozycje potrafią wystąpić w dwóch tabelach)
    seen: set[tuple] = set()
    unique: list[Position] = []
    for p in positions:
        key = (p.symbol, p.side, round(p.volume, 6), p.open_time,
               round(p.open_price, 6), p.close_time)
        if key not in seen:
            seen.add(key)
            unique.append(p)

    if not unique:
        raise ValueError(
            "Nie znaleziono pozycji w pliku. Wyeksportuj z xStation raport "
            "zawierający arkusze 'Closed Positions' i 'Cash Operations' "
            "(Historia konta → eksport xlsx) lub plik CSV z kolumnami: "
            "Symbol, Wolumen, Czas otwarcia, Cena otwarcia."
        )
    return ParseResult(positions=unique, dividends=dividends)
