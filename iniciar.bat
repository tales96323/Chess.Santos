@echo off
REM Inicia o Chess.Santos (Windows). Abre o navegador sozinho.
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
  echo Precisa do uv. Abra o PowerShell e rode:
  echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 ^| iex"
  pause
  exit /b 1
)
uv run python -m server
pause
