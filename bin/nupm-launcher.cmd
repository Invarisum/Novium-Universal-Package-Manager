@echo off
setlocal
rem nupm-launcher.cmd — single entrypoint for NUPM on Windows.
set ENTRY=%~dp0..\novium-upm.py
if exist "%~dp0nupm-fast.exe" (
  "%~dp0nupm-fast.exe" %*
  if errorlevel 3 goto python
  exit /b %ERRORLEVEL%
)
:python
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -S "%ENTRY%" %*
  exit /b %ERRORLEVEL%
)
python -S "%ENTRY%" %*
exit /b %ERRORLEVEL%
