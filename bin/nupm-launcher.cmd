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
if errorlevel 1 goto usepython
py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1
if errorlevel 1 goto usepython
py -3 -S "%ENTRY%" %*
exit /b %ERRORLEVEL%
:usepython
python -S "%ENTRY%" %*
if not errorlevel 9009 exit /b %ERRORLEVEL%
python3 -S "%ENTRY%" %*
exit /b %ERRORLEVEL%
