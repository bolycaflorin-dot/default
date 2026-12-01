@echo off
REM Porneste asistentul atelierului. La prima rulare instaleaza tot ce trebuie.
cd /d "%~dp0"

if not exist venv\Scripts\python.exe (
    echo Creez mediul Python...
    py -3 -m venv venv || goto :eroare_python
)
if not exist venv\instalat.ok (
    echo Instalez pachetele - doar la prima pornire, trebuie internet...
    venv\Scripts\python -m pip install --upgrade pip
    venv\Scripts\python -m pip install -r requirements.txt || goto :eroare_pachete
    echo ok> venv\instalat.ok
)

REM Notepad salveaza des fisierul ca .env.txt - il redenumim automat.
if not exist .env if exist .env.txt ren .env.txt .env
if not exist .env (
    echo Lipseste fisierul .env - copiaza .env.example ca .env si completeaza-l.
    pause
    exit /b 1
)

:porneste
venv\Scripts\python -m atelier
if errorlevel 2 goto :eroare_setari
echo Botul s-a oprit. Repornesc in 10 secunde... Ctrl+C ca sa opresti.
timeout /t 10 /nobreak >nul
goto :porneste

:eroare_setari
echo.
echo Corecteaza fisierul .env - vezi mesajul de mai sus - apoi porneste din nou start.bat.
pause
exit /b 1

:eroare_python
echo Nu gasesc Python. Instaleaza Python 3.12+ de pe python.org si bifeaza "Add python.exe to PATH".
pause
exit /b 1

:eroare_pachete
echo.
echo Instalarea pachetelor a esuat. Verifica conexiunea la internet
echo - deschide https://pypi.org in browser - apoi porneste din nou start.bat.
pause
exit /b 1
