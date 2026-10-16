@echo off
setlocal
python "%~dp0..\novium-upm.py" %*
exit /b %ERRORLEVEL%
