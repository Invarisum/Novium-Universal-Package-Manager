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
rem Prefer `py` only when it actually resolves to Python 3.10+. Some machines
rem have a broken py launcher (or one with no registered interpreters), in
rem which case `py -3` fails and the old shim died instead of falling back.
where py >nul 2>&1
if errorlevel 1 goto usepython
py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1
if errorlevel 1 goto usepython
py -3 -S "%~dp0..\novium-upm.py" %*
exit /b %ERRORLEVEL%
:usepython
python -S "%~dp0..\novium-upm.py" %*
if not errorlevel 9009 exit /b %ERRORLEVEL%
python3 -S "%~dp0..\novium-upm.py" %*
exit /b %ERRORLEVEL%
