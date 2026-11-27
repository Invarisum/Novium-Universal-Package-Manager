@echo off
setlocal
if exist "%~dp0nupm-fast.exe" (
  "%~dp0nupm-fast.exe" %*
  if errorlevel 3 goto python
  exit /b %ERRORLEVEL%
)
:python
python "%~dp0..\novium-upm.py" %*
exit /b %ERRORLEVEL%
