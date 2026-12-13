@echo off
:: NUPM Windows Installer
:: Double-click this file to install NUPM on Windows.
:: It downloads and runs the PowerShell installer from GitHub releases.

setlocal enabledelayedexpansion

echo.
echo ============================================
echo   Novium Universal Package Manager (NUPM)
echo   Windows Installer
echo ============================================
echo.

:: Check if PowerShell is available
where powershell >nul 2>&1
if errorlevel 1 (
    echo ERROR: PowerShell not found on this system.
    echo Please install PowerShell or download nupm-setup.exe instead.
    echo.
    pause
    exit /b 1
)

:: Run the PowerShell installer from GitHub releases
echo Downloading and running NUPM installer from GitHub...
powershell -ExecutionPolicy Bypass -NoProfile -Command "iwr -useb 'https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/download/v1.4-rc26/install.ps1' | iex"

if errorlevel 1 (
    echo.
    echo ERROR: Installation failed.
    echo.
    pause
    exit /b 1
)

echo.
echo ============================================
echo   NUPM installation complete.
echo   Run 'nupm --version' to verify.
echo ============================================
echo.
pause