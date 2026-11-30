@echo off
setlocal
where py >nul 2>&1
if errorlevel 1 goto usepython
py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1
if errorlevel 1 goto usepython
py -3 -S "%~dp0..\novium.py" %*
exit /b %ERRORLEVEL%
:usepython
python -S "%~dp0..\novium.py" %*
if not errorlevel 9009 exit /b %ERRORLEVEL%
python3 -S "%~dp0..\novium.py" %*
exit /b %ERRORLEVEL%
