@echo off
REM Porneste asistentul atelierului. La prima rulare instaleaza tot ce trebuie.
cd /d "%~dp0"
if not exist venv (
    echo Instalez pachetele - doar la prima pornire...
    py -3 -m venv venv || goto :eroare
    venv\Scripts\python -m pip install --upgrade pip
    venv\Scripts\pip install -r requirements.txt || goto :eroare
)
if not exist .env (
    echo Lipseste fisierul .env - copiaza .env.example ca .env si completeaza-l.
    pause
    exit /b 1
)
:porneste
venv\Scripts\python -m atelier
echo Botul s-a oprit. Repornesc in 10 secunde... (Ctrl+C ca sa opresti)
timeout /t 10 /nobreak >nul
goto :porneste

:eroare
echo A aparut o eroare la instalare. Este instalat Python 3.12+ ?
pause
exit /b 1
