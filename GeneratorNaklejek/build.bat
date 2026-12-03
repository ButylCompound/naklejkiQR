@echo off
echo Przygotowywanie kompilacji PyInstaller...

cd /d "%~dp0"

if not exist .venv\Scripts\activate.bat (
    echo [BLAD] Brak srodowiska wirtualnego. Uruchom najpierw run.bat aby je utworzyc i zainstalowac pakiety.
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat

if not exist .venv\Scripts\pyinstaller.exe (
    where uv >nul 2>nul
    if errorlevel 1 (
        python -m pip install pyinstaller
    ) else (
        uv pip install pyinstaller
    )
    if errorlevel 1 goto error
)

echo.
echo Kompilowanie wersji produkcyjnej (GeneratorNaklejek_Produkcja.exe)...
.venv\Scripts\pyinstaller.exe --noconfirm --onefile --windowed --name "GeneratorNaklejek_Produkcja" gui.py
if errorlevel 1 goto error

echo.
echo Kompilowanie wersji biurowej (GeneratorNaklejek_Biuro.exe)...
.venv\Scripts\pyinstaller.exe --noconfirm --onefile --windowed --name "GeneratorNaklejek_Biuro" gui_office.py
if errorlevel 1 goto error

echo.
echo Kompilowanie wersji dla opakowan (GeneratorNaklejek_Paczki.exe)...
.venv\Scripts\pyinstaller.exe --noconfirm --onefile --windowed --name "GeneratorNaklejek_Paczki" gui_packs.py
if errorlevel 1 goto error

echo.
echo Kompilowanie wersji CLI (GeneratorNaklejek_CLI.exe)...
.venv\Scripts\pyinstaller.exe --noconfirm --onefile --console --name "GeneratorNaklejek_CLI" main.py
if errorlevel 1 goto error

echo.
echo Kopiowanie wymaganych plikow pobocznych do folderu 'dist'...
copy /Y sticker_template.tex dist\
copy /Y sticker_template_lots.tex dist\
copy /Y logo.png dist\
copy /Y SumatraPDF-3.6.1-64.exe dist\
if errorlevel 1 goto error
if exist dist\GeneratorNaklejek.exe del /Q dist\GeneratorNaklejek.exe

echo.
echo Sprzatanie tymczasowych plikow kompilacji...
if exist build rmdir /S /Q build
if exist *.spec del /Q *.spec

echo.
echo Gotowe pliki oraz wszystkie potrzebne zasoby znajduja sie w folderze 'dist'.
pause
exit /b 0

:error
echo [BLAD] Kompilacja nie powiodla sie.
pause
exit /b 1
