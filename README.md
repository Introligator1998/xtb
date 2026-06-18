# XTB Portfolio Visualizer

Aplikacja desktopowa (PyQt6 + pyqtgraph) wizualizująca **historyczną wartość
aktywów** z rachunku XTB wraz z czytelnie oznaczonym **zyskiem / stratą**.

XTB nie udostępnia publicznego API ani historycznych wycen w eksporcie,
dlatego aplikacja:

1. czyta plik wyeksportowany z platformy xStation (pozycje otwarte i zamknięte),
2. rekonstruuje, *co* i *kiedy* znajdowało się w portfelu,
3. dzienne kursy instrumentów oraz kursy walut pobiera z Yahoo Finance
   (z lokalnym cache'em w `~/.cache/xtb_viz`),
4. przelicza wszystko do wybranej waluty bazowej (PLN / EUR / USD / GBP / CHF).

## Instalacja i uruchomienie

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Wymagany Python 3.10+ oraz połączenie z internetem przy pierwszym wczytaniu
danych (kursy są potem cache'owane na 12 h).

## Jak wyeksportować dane z XTB (xStation)

* **xlsx (zalecane):** Menu → *Historia konta* → wybierz pełny zakres dat →
  ikona eksportu → zapisz raport `.xlsx`. Obsługiwany jest aktualny format
  z arkuszami **Closed Positions** + **Cash Operations** (pozycje obecnie
  posiadane są rekonstruowane metodą FIFO z operacji *Stock purchase /
  Stock sale*, z wolumenem i ceną odczytanymi z komentarza, np.
  `OPEN BUY 6/6.1412 @ 164.10`) oraz starsze raporty z tabelami
  *OPEN/CLOSED POSITION*. Działa też polska wersja językowa. Dywidendy
  i podatek u źródła z Cash Operations są doliczane do zysku
  zrealizowanego. Waluta rachunku jest odczytywana z nazwy pliku
  (`PLN_...xlsx`).
* **csv:** dowolny plik z kolumnami co najmniej: `Symbol`, `Wolumen`,
  `Czas otwarcia`, `Cena otwarcia` (opcjonalnie `Typ`, `Czas zamknięcia`,
  `Cena zamknięcia`, `Zysk`). Separator i kodowanie wykrywane automatycznie.

Do szybkiego testu służy `examples/przykladowe_pozycje.csv`.

## Funkcje

* **Interaktywny wykres** (pyqtgraph): zoom kółkiem, przesuwanie myszą,
  krzyż celowniczy z datą, wartością i Z/S w punkcie, eksport do PNG.
* **Zysk / strata na wykresie:** linia wartości portfela na tle przerywanej
  linii zainwestowanego kapitału; obszar między nimi wypełniony **zielenią**
  (zysk) lub **czerwienią** (strata). Opcjonalna linia skumulowanego zysku
  zrealizowanego.
* **Panel aktywów** obok wykresu: zaznaczanie / odznaczanie pojedynczych
  walorów (sumy i KPI przeliczają się natychmiast), kolor i bieżąca wartość
  każdego aktywa.
* **Zakres dat:** szybkie zakresy 1M / 3M / 6M / YTD / 1R / MAX oraz dowolny
  zakres z kalendarzy.
* **Rozdzielczość:** dzienna, tygodniowa, miesięczna.
* **Karty KPI:** wartość portfela, kapitał zainwestowany, zysk niezrealizowany
  (kwota i %), zysk zrealizowany w wybranym okresie (zamknięte pozycje
  + dywidendy netto). Zysk z zamkniętych pozycji brany jest z kolumny
  *Profit/Loss* raportu (poprawny także dla CFD z mnożnikami kontraktów)
  i przeliczany z waluty rachunku do bazowej.
* Pobieranie danych w osobnym wątku (UI nie zamarza), pasek postępu,
  ostrzeżenia o symbolach, których nie udało się zmapować.
* **Synchronizacja notowań:** przycisk **↻ Synchronizuj** wymusza pobranie
  najświeższych kursów (pomija pamięć podręczną), a przełącznik **Auto**
  odświeża je samoczynnie co 15 minut w tle (z pominięciem weekendów, gdy
  giełdy są zamknięte). W nagłówku widoczny jest czas ostatniej
  synchronizacji. Odświeżanie zachowuje zaznaczone aktywa, wybrany zakres
  dat i rozdzielczość; gdy pobranie się nie powiedzie, pozostają ostatnie
  poprawne dane.

## Mapowanie symboli

Sufiksy XTB są tłumaczone na tickery Yahoo, np. `AAPL.US → AAPL`,
`CDR.PL → CDR.WA`, `BMW.DE → BMW.DE`, `VOD.UK → VOD.L` (ceny w pensach są
przeliczane na GBP). Pełna mapa w `portfolio_engine.py` (`SUFFIX_MAP`) —
łatwo ją rozszerzyć.

## Ograniczenia / uwagi

* Notowania to dzienne kursy *zamknięcia* z Yahoo Finance (15-min
  opóźnienie typowe dla danych darmowych), nie kursy tickowe w czasie
  rzeczywistym — bieżąca sesja aktualizuje się po jej zakończeniu.
* Wycena bazuje na dziennych kursach zamknięcia Yahoo Finance; dla CFD,
  instrumentów wycofanych z obrotu lub egzotycznych symboli notowania mogą
  być niedostępne (aktywo zostanie pominięte z ostrzeżeniem).
* Zysk zrealizowany liczony jest z cen otwarcia/zamknięcia po kursie FX z dnia
  zamknięcia; prowizje i dywidendy nie są uwzględniane.
* To narzędzie poglądowe — nie stanowi porady inwestycyjnej.

## Budowanie pliku .exe (Windows)

`.exe` musi zostać zbudowany na Windows (PyInstaller nie kompiluje
skrośnie z Linuksa). Dwie drogi:

**A. Lokalnie — jedno kliknięcie.** Zainstaluj raz Pythona 3.10+
(www.python.org, zaznacz *Add python.exe to PATH*), a następnie kliknij
dwukrotnie **`build_windows.bat`**. Skrypt sam utworzy środowisko,
zainstaluje zależności i zbuduje `dist\XTB-Portfolio-Visualizer.exe` —
pojedynczy plik, który można skopiować gdziekolwiek i uruchamiać
podwójnym kliknięciem (Python nie jest już potrzebny do uruchamiania).

**B. W chmurze — bez instalowania czegokolwiek.** Wgraj projekt jako
repozytorium na GitHub, wejdź w zakładkę *Actions* → *Build Windows EXE*
→ *Run workflow*. Po ~5 minutach gotowy `.exe` będzie do pobrania jako
artefakt (workflow w `.github/workflows/build-exe.yml`).

Uwaga: świeżo zbudowane, niepodpisane pliki .exe bywają oznaczane przez
Windows SmartScreen — wybierz „Więcej informacji → Uruchom mimo to".

## Architektura

```
xtb_parser.py        warstwa wejścia  – heurystyczny parser eksportów XTB
portfolio_engine.py  warstwa domenowa – kursy, FX, model portfela (pandas)
theme.py             design tokens + QSS (ciemny motyw)
main.py              warstwa prezentacji – Qt, wykres, wątek roboczy
```
