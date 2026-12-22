@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Criando ambiente virtual .venv...
    python -m venv .venv || goto :err
    echo [2/3] Instalando dependencias...
    .venv\Scripts\python.exe -m pip install -e . || goto :err
    echo [3/3] Instalando Chromium do Playwright...
    .venv\Scripts\python.exe -m playwright install chromium || goto :err
)

echo Abrindo Monitor Instagram UI...
.venv\Scripts\python.exe -m monitor_instagram ui
goto :eof

:err
echo Falha ao preparar o ambiente. Verifique se Python 3.11+ esta instalado.
pause
exit /b 1
