@echo off
setlocal
python "%~dp0..\novium.py" %*
exit /b %ERRORLEVEL%
