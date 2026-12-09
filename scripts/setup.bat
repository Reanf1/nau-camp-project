@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
title peixun-demo setup

rem ============================================================
rem  peixun-demo setup
rem
rem  1. create backend python virtualenv            backend\.venv
rem  2. install backend python deps                requirements.txt
rem  3. create backend\.env from .env.example      only when missing
rem  4. check Node.js version (20.19+ or 22.12+) & install frontend deps
rem  5. optional: build frontend                  npm run build
rem
rem  usage:
rem      scripts\setup.bat          install dependencies only
rem      scripts\setup.bat build    install dependencies, then build
rem
rem  rules for editing this file:
rem      1. keep it ASCII only + CRLF + no BOM
rem      2. avoid "if (...) else (...)" around call/npm, use goto labels
rem ============================================================

set "ROOT=%~dp0.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "BACKEND_DIR=%ROOT%\backend"
set "FRONTEND_DIR=%ROOT%\frontend"
set "VENV_DIR=%BACKEND_DIR%\.venv"
set "PY=%VENV_DIR%\Scripts\python.exe"
set "DO_BUILD="
if /i "%~1"=="build" set "DO_BUILD=1"

echo.
echo ============================================
echo   peixun-demo setup
echo   project : %ROOT%
echo ============================================
echo.

call :check_python
if errorlevel 1 goto :fail

call :setup_venv
if errorlevel 1 goto :fail

call :install_backend
if errorlevel 1 goto :fail

call :ensure_env_file

call :check_node
if errorlevel 1 goto :fail

call :install_frontend
if errorlevel 1 goto :fail

if not defined DO_BUILD goto :summary
call :build_frontend
if errorlevel 1 goto :fail

:summary
echo.
echo [OK] setup finished
call :show_versions
echo.
echo Next steps:
echo   scripts\start.bat              start backend and frontend (8000 / 5173)
echo   scripts\start.bat 8001 5174    start on custom ports
echo.
exit /b 0

:fail
echo.
echo [ERR] setup failed, read the messages above
echo.
exit /b 1


rem ============================================================
rem  steps
rem ============================================================

:check_python
set "SYS_PY="
where py >nul 2>&1
if not errorlevel 1 set "SYS_PY=py -3"
if defined SYS_PY goto :python_found
where python >nul 2>&1
if not errorlevel 1 set "SYS_PY=python"
if defined SYS_PY goto :python_found
echo [ERR] python not found. Install Python 3.11+ and add it to PATH
exit /b 1
:python_found
for /f "delims=" %%V in ('%SYS_PY% --version 2^>^&1') do set "SYS_PY_VER=%%V"
echo [OK] base python: %SYS_PY_VER%
exit /b 0

:setup_venv
if exist "%PY%" goto :venv_ready
echo [..] creating virtualenv: %VENV_DIR%
%SYS_PY% -m venv "%VENV_DIR%"
if errorlevel 1 goto :venv_failed
if not exist "%PY%" goto :venv_failed
:venv_ready
echo [OK] virtualenv ready
exit /b 0
:venv_failed
echo [ERR] failed to create virtualenv, check python installation
exit /b 1

:install_backend
echo [..] installing backend deps, first run may take a few minutes
"%PY%" -m pip install --upgrade pip --disable-pip-version-check --quiet
"%PY%" -m pip install -r "%BACKEND_DIR%\requirements.txt" --disable-pip-version-check
if not errorlevel 1 goto :backend_ok
echo [..] default index failed, retrying with tsinghua mirror
"%PY%" -m pip install -r "%BACKEND_DIR%\requirements.txt" --disable-pip-version-check -i https://pypi.tuna.tsinghua.edu.cn/simple
if not errorlevel 1 goto :backend_ok
echo [ERR] pip install failed, check network or PIP_INDEX_URL
exit /b 1
:backend_ok
echo [OK] backend deps installed
exit /b 0

:ensure_env_file
if exist "%BACKEND_DIR%\.env" goto :env_ready
if not exist "%BACKEND_DIR%\.env.example" goto :env_ready
copy /y "%BACKEND_DIR%\.env.example" "%BACKEND_DIR%\.env" >nul
echo [OK] created backend\.env from .env.example
:env_ready
exit /b 0

:check_node
where node >nul 2>&1
if errorlevel 1 goto :node_missing
where npm >nul 2>&1
if errorlevel 1 goto :node_missing
for /f "delims=" %%V in ('node --version 2^>^&1') do set "NODE_VER=%%V"
node -e "const [M,m]=process.versions.node.split('.').map(Number); process.exit((M>22||(M===22&&m>=12)||(M===20&&m>=19))?0:1)"
if errorlevel 1 goto :node_too_old
echo [OK] node: %NODE_VER%
exit /b 0
:node_missing
echo [ERR] node/npm not found. Install Node.js 20.19+ or 22.12+ (recommended Node 24)
exit /b 1
:node_too_old
echo [ERR] Node.js %NODE_VER% is too old for Vite 8. Install Node.js 20.19+ or 22.12+ (recommended Node 24)
exit /b 1

:install_frontend
echo [..] installing frontend deps
pushd "%FRONTEND_DIR%"
call npm install --no-fund --no-audit
set "NPM_RC=!errorlevel!"
popd
if not "!NPM_RC!"=="0" goto :npm_failed
echo [OK] frontend deps installed
exit /b 0
:npm_failed
echo [ERR] npm install failed, check network or npm registry settings
exit /b 1

:build_frontend
echo [..] building frontend
pushd "%FRONTEND_DIR%"
call npm run build
set "BUILD_RC=!errorlevel!"
popd
if not "!BUILD_RC!"=="0" goto :build_failed
echo [OK] frontend built into frontend\dist
exit /b 0
:build_failed
echo [ERR] npm run build failed
exit /b 1

:show_versions
for /f "delims=" %%V in ('"%PY%" --version 2^>^&1') do echo   backend python : %%V
where node >nul 2>&1
if errorlevel 1 exit /b 0
for /f "delims=" %%V in ('node --version 2^>^&1') do echo   node           : %%V
exit /b 0
