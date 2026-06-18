"""Motyw graficzny: tokeny kolorów i arkusz stylów Qt (QSS).

Ciemny interfejs inspirowany terminalami transakcyjnymi: granatowa głębia
zamiast czystej czerni, jeden chłodny akcent oraz semantyczna zieleń/czerwień
zarezerwowana wyłącznie dla zysku i straty.
"""

COLORS = {
    "bg":        "#0B0E14",
    "card":      "#131826",
    "card_alt":  "#0F1420",
    "border":    "#1F2637",
    "border_hi": "#2C3650",
    "text":      "#E6EAF2",
    "muted":     "#8A93A6",
    "accent":    "#5B8CFF",
    "accent_hi": "#7AA2FF",
    "green":     "#22C55E",
    "red":       "#EF4444",
}

ASSET_PALETTE = [
    "#5B8CFF", "#22D3EE", "#A78BFA", "#F59E0B", "#34D399", "#F472B6",
    "#FB7185", "#84CC16", "#38BDF8", "#FBBF24", "#C084FC", "#4ADE80",
    "#FCA5A5", "#67E8F9", "#FDE047", "#93C5FD",
]

QSS = f"""
* {{
    font-family: 'Inter', 'Segoe UI', 'Noto Sans', sans-serif;
    font-size: 13px;
}}
QMainWindow, QWidget {{
    background: {COLORS['bg']};
    color: {COLORS['text']};
}}
QFrame#card {{
    background: {COLORS['card']};
    border: 1px solid {COLORS['border']};
    border-radius: 14px;
}}
QLabel {{ background: transparent; }}
QLabel#h1 {{ font-size: 17px; font-weight: 700; letter-spacing: 0.2px; }}
QLabel#muted {{ color: {COLORS['muted']}; font-size: 12px; }}
QLabel#kpiTitle {{
    color: {COLORS['muted']}; font-size: 11px; font-weight: 600;
    letter-spacing: 1px;
}}
QLabel#kpiValue {{ font-size: 20px; font-weight: 700; }}
QLabel#kpiSub {{ color: {COLORS['muted']}; font-size: 12px; }}
QLabel#hoverInfo {{ color: {COLORS['muted']}; font-size: 12px; }}

QPushButton {{
    background: #1B2233;
    border: 1px solid #273042;
    border-radius: 9px;
    padding: 7px 14px;
    color: {COLORS['text']};
}}
QPushButton:hover {{ background: #232C42; border-color: {COLORS['border_hi']}; }}
QPushButton:pressed {{ background: #1A2030; }}
QPushButton:disabled {{ color: #55607A; }}

QPushButton#accent {{
    background: {COLORS['accent']};
    border: none;
    color: #0B0E14;
    font-weight: 700;
}}
QPushButton#accent:hover {{ background: {COLORS['accent_hi']}; }}

QPushButton#chip {{
    padding: 4px 11px;
    border-radius: 8px;
    font-size: 12px;
    background: transparent;
    border: 1px solid transparent;
    color: {COLORS['muted']};
}}
QPushButton#chip:hover {{ color: {COLORS['text']}; background: #1B2233; }}
QPushButton#chip:checked {{
    background: {COLORS['accent']};
    color: #0B0E14;
    font-weight: 700;
}}

QPushButton#link {{
    background: transparent; border: none; padding: 2px 4px;
    color: {COLORS['accent']}; font-size: 12px;
}}
QPushButton#link:hover {{ color: {COLORS['accent_hi']}; }}

QComboBox, QDateEdit {{
    background: #1B2233;
    border: 1px solid #273042;
    border-radius: 9px;
    padding: 6px 10px;
    min-height: 18px;
}}
QComboBox:hover, QDateEdit:hover {{ border-color: {COLORS['border_hi']}; }}
QComboBox::drop-down, QDateEdit::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background: {COLORS['card']};
    border: 1px solid #273042;
    selection-background-color: #232C42;
    outline: none;
}}
QCalendarWidget QWidget {{ background: {COLORS['card']}; }}
QCalendarWidget QAbstractItemView {{
    selection-background-color: {COLORS['accent']};
    selection-color: #0B0E14;
}}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator {{
    width: 16px; height: 16px;
    border-radius: 5px;
    border: 1px solid #3A455C;
    background: {COLORS['card_alt']};
}}
QCheckBox::indicator:hover {{ border-color: {COLORS['accent']}; }}
QCheckBox::indicator:checked {{
    background: {COLORS['accent']};
    border-color: {COLORS['accent']};
}}

QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{
    background: #273042; border-radius: 4px; min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{ background: #33405C; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}

QProgressBar {{
    background: #1B2233; border: none; border-radius: 4px;
    height: 6px; text-align: center; color: transparent;
}}
QProgressBar::chunk {{ background: {COLORS['accent']}; border-radius: 4px; }}

QStatusBar {{ color: {COLORS['muted']}; }}
QToolTip {{
    background: {COLORS['card']}; color: {COLORS['text']};
    border: 1px solid {COLORS['border_hi']}; padding: 5px 8px;
}}
"""
