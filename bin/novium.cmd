@echo off
setlocal
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -S "%~dp0..\novium.py" %*
  exit /b %ERRORLEVEL%
)
python -S "%~dp0..\novium.py" %*
exit /b %ERRORLEVEL%
