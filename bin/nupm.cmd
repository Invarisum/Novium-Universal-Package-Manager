@echo off
setlocal
rem Native fast client handles --version, jokes, typos and daemon-backed
rem commands without paying Python startup cost. Exit code 3 means "fall
rem through to the full CLI" (helper absent, no daemon, or unknown path).
if exist "%~dp0nupm-fast.exe" (
  "%~dp0nupm-fast.exe" %*
  if errorlevel 3 goto python
  exit /b %ERRORLEVEL%
)
:python
rem Prefer the py launcher: a bare `python` may be a 3.9, a WindowsApps stub,
rem or absent entirely. -S skips site initialization (~15 ms faster); the
rem entry script puts the checkout root on sys.path itself.
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -S "%~dp0..\novium-upm.py" %*
  exit /b %ERRORLEVEL%
)
python -S "%~dp0..\novium-upm.py" %*
exit /b %ERRORLEVEL%
