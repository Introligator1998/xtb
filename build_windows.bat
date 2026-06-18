@echo off
chcp 65001 >nul
title Budowanie XTB Portfolio Visualizer (.exe)
echo ============================================================
echo  XTB Portfolio Visualizer - budowanie pliku .exe
echo ============================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [BLAD] Nie znaleziono Pythona.
    echo Zainstaluj go z https://www.python.org/downloads/
    echo i KONIECZNIE zaznacz opcje "Add python.exe to PATH".
    echo Potem uruchom ten skrypt ponownie.
    pause
    exit /b 1
)

echo [1/4] Tworzenie srodowiska wirtualnego...
python -m venv .venv || (echo [BLAD] venv & pause & exit /b 1)
call .venv\Scripts\activate.bat

echo [2/4] Instalacja zaleznosci (moze potrwac kilka minut)...
python -m pip install --upgrade pip >nul
pip install -r requirements.txt pyinstaller || (echo [BLAD] pip & pause & exit /b 1)

echo [3/4] Budowanie pliku .exe (PyInstaller)...
pyinstaller --noconfirm --clean --onefile --windowed ^
  --name "XTB-Portfolio-Visualizer" ^
  --collect-all pyqtgraph ^
  --collect-all yfinance ^
  --collect-data certifi ^
  main.py
if errorlevel 1 (echo [BLAD] PyInstaller & pause & exit /b 1)

echo [4/4] Gotowe!
echo.
echo ============================================================
echo  Plik:  dist\XTB-Portfolio-Visualizer.exe
echo  Mozesz go skopiowac w dowolne miejsce i uruchamiac
echo  podwojnym kliknieciem - Python nie jest juz potrzebny.
echo ============================================================
echo.
pause
