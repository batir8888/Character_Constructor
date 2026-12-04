@echo off
setlocal
set "EDITOR_BIN=%USERPROFILE%\source\PrismEngine\dist\zengine-editor.exe"
if defined ZENGINE_DIST set "EDITOR_BIN=%ZENGINE_DIST%\zengine-editor.exe"
if not exist "%EDITOR_BIN%" (
  echo Set ZENGINE_DIST to the folder containing zengine-editor.exe.
  pause
  exit /b 1
)
start "" "%EDITOR_BIN%" --project "%~dp0."
