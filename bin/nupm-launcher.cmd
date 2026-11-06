@echo off
setlocal
rem nupm-launcher.cmd — single entrypoint for NUPM on Windows.
set SCRIPT_DIR=%~dp0
set ROOT_DIR=%SCRIPT_DIR%..\
set ENTRY=%ROOT_DIR%novium-upm.py

for %%P in (python3 python py) do (
    where %%P >nul 2>&1 && (
        %%P "%ENTRY%" %*
        exit /b %ERRORLEVEL%
    )
)

echo nupm: no Python interpreter found (tried python3, python, py) >&2
exit /b 127
