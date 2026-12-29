@echo off
setlocal
REM Starts TournamentStreamHelper. Nothing needs to be installed: uv (the Python manager) is
REM downloaded into .tools, and it downloads Python and the packages. "TSH.bat --console" keeps
REM the program's output in this window.
cd /d "%~dp0"
set "TOOLS=%~dp0.tools"
set "UV_PYTHON_INSTALL_DIR=%TOOLS%\python"
set "UV_PYTHON_PREFERENCE=only-managed"

set "TSH_UV=%TOOLS%\uv.exe"
if not exist "%TSH_UV%" for /f "delims=" %%I in ('where uv 2^>nul') do set "TSH_UV=%%I"
if exist "%TSH_UV%" goto run

set "ARCH=x86_64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "ARCH=aarch64"
set "URL=https://github.com/astral-sh/uv/releases/latest/download/uv-%ARCH%-pc-windows-msvc.zip"
echo Downloading uv from %URL% ...
if not exist "%TOOLS%" mkdir "%TOOLS%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri '%URL%' -OutFile '%TOOLS%\uv.zip'; Expand-Archive -Force -Path '%TOOLS%\uv.zip' -DestinationPath '%TOOLS%'; Remove-Item '%TOOLS%\uv.zip'"
if not exist "%TSH_UV%" (
    echo Failed to download uv. Check your internet connection and try again.
    pause
    exit /b 1
)

:run
REM One line: an update may replace this file while it runs
"%TSH_UV%" run --no-project scripts\launch.py %* & if errorlevel 1 (pause & exit /b 1) else (exit /b 0)
