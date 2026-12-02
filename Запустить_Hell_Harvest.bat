@echo off
chcp 65001 >nul
title Hell Harvest
cd /d "%~dp0"

echo ========================================================
echo   Hell Harvest
echo   Mortuis_V_Studio
echo ========================================================
echo Разблокировка файлов после распаковки (SmartScreen fix)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Unblock-File -Path '%~dp0HellHarvest.exe','%~dp0TwitchDropsSentinel.exe' -ErrorAction SilentlyContinue; Get-ChildItem -Path '%~dp0' -Recurse -Filter '*.dll' -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue" >nul 2>&1
echo Запуск автономного комплекса...
rem A pending exe update goes to HellHarvest.exe under either name (TwitchDropsSentinel.update is the name 4.4.x updaters know).
if exist "%~dp0TwitchDropsSentinel.update" (
    move /y "%~dp0TwitchDropsSentinel.update" "%~dp0HellHarvest.exe" >nul 2>&1
)
if exist "%~dp0HellHarvest.update" (
    move /y "%~dp0HellHarvest.update" "%~dp0HellHarvest.exe" >nul 2>&1
)

rem A copy unpacked before the rename has only the old exe; it hands itself over to HellHarvest.exe when it starts.
if exist "%~dp0HellHarvest.exe" (
    start "" "%~dp0HellHarvest.exe"
) else (
    start "" "%~dp0TwitchDropsSentinel.exe"
)
exit
