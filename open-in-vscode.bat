@echo off
chcp 65001 >nul
cd /d "%~dp0"
where code >nul 2>nul
if errorlevel 1 (
    echo VS Code не найден в PATH. Установите Visual Studio Code или откройте папку вручную.
    pause
    exit /b 1
)
start "" code "%~dp0."
