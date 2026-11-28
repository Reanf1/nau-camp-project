@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
title peixun-demo launcher

rem ============================================================
rem  peixun-demo launcher: stop running services, then start them
rem
rem  usage:
rem      scripts\start.bat              default ports 8000 / 5173
rem      scripts\start.bat 8001 5174    custom ports
rem
rem  steps:
rem      stop    kill PIDs from .run\, then clean up by port,
rem              and make sure the ports are really released
rem      start   backend  uvicorn, log appended to logs\backend.log
rem              frontend npm run dev, log appended to logs\frontend.log
rem      ready   poll the api and the web page before printing urls
rem
rem  two rules for editing this file:
rem      1. keep it ASCII only, multi-byte chars make cmd.exe misparse
rem      2. avoid "if (...) else (...)" around call/npm, use goto labels
rem ============================================================

set "ROOT=%~dp0.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "BACKEND_DIR=%ROOT%\backend"
set "FRONTEND_DIR=%ROOT%\frontend"
set "LOG_DIR=%ROOT%\logs"
set "RUN_DIR=%ROOT%\.run"

set "BACKEND_PORT=8000"
set "FRONTEND_PORT=5173"
if not "%~1"=="" set "BACKEND_PORT=%~1"
if not "%~2"=="" set "FRONTEND_PORT=%~2"
set "TIMEOUT_SEC=90"

rem keep python logging in utf-8, so logs stay readable
set "PYTHONIOENCODING=utf-8"

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"
if not exist "%RUN_DIR%" mkdir "%RUN_DIR%"

echo.
echo ============================================
echo   peixun-demo launcher - stop, then start
echo   project : %ROOT%
echo   backend : port %BACKEND_PORT%    frontend : port %FRONTEND_PORT%
echo ============================================
echo.

call :stop_all
if errorlevel 1 goto :fail

call :start_backend
if errorlevel 1 goto :fail

call :start_frontend
if errorlevel 1 goto :fail

echo.
echo [OK] all services are up
echo   web      http://127.0.0.1:%FRONTEND_PORT%/
echo   api docs http://127.0.0.1:%BACKEND_PORT%/docs
echo   logs     logs\backend.log  logs\frontend.log
echo   pids     .run\backend.pid  .run\frontend.pid
echo.
echo Services run in two minimized windows: peixun-backend / peixun-frontend
echo Closing those windows, or running this script again, stops them.
echo.
call :pause_if_needed
exit /b 0

:fail
echo.
echo [ERR] startup failed. Check logs\backend.log or logs\frontend.log
echo.
call :pause_if_needed
exit /b 1


rem ============================================================
rem  stop
rem ============================================================

:stop_all
echo [..] stopping backend and frontend ...
call :stop_by_pidfile "%RUN_DIR%\backend.pid" backend
call :stop_by_pidfile "%RUN_DIR%\frontend.pid" frontend
call :stop_by_port %BACKEND_PORT% backend
call :stop_by_port %FRONTEND_PORT% frontend
call :wait_ports_free
if errorlevel 1 exit /b 1
echo [OK] old processes stopped, ports released
exit /b 0

:stop_by_pidfile
rem %1 = pid file, %2 = label
if not exist "%~1" exit /b 0
set "PID="
for /f "usebackq delims=" %%P in ("%~1") do if not defined PID set "PID=%%P"
if not defined PID goto :stop_pidfile_clean
echo    [..] stop %~2 pid !PID!
taskkill /PID !PID! /T /F >nul 2>&1
:stop_pidfile_clean
del /q "%~1" >nul 2>&1
exit /b 0

:stop_by_port
rem %1 = port, %2 = label
call :port_busy %~1
if errorlevel 1 exit /b 0
echo    [..] port %~1 still in use, killing %~2 pid !BUSY_PID!
taskkill /PID !BUSY_PID! /T /F >nul 2>&1
exit /b 0

:port_busy
rem %1 = port; busy: errorlevel 0 with BUSY_PID set, free: errorlevel 1
set "BUSY_PID="
for /f "tokens=5" %%P in ('netstat -ano ^| findstr /i "LISTENING" ^| findstr /c:":%~1 "') do set "BUSY_PID=%%P"
if defined BUSY_PID exit /b 0
exit /b 1

:wait_ports_free
set /a WAIT_ROUND=0
:wait_ports_loop
set /a WAIT_ROUND+=1
call :port_busy %BACKEND_PORT%
if not errorlevel 1 goto :wait_ports_next
call :port_busy %FRONTEND_PORT%
if errorlevel 1 exit /b 0
:wait_ports_next
if !WAIT_ROUND! geq 20 goto :wait_ports_timeout
ping -n 2 127.0.0.1 >nul
goto :wait_ports_loop
:wait_ports_timeout
echo    [ERR] ports %BACKEND_PORT% / %FRONTEND_PORT% not released, close them manually
exit /b 1


rem ============================================================
rem  start
rem ============================================================

:start_backend
if exist "%BACKEND_DIR%\.venv\Scripts\python.exe" goto :backend_launch
echo [ERR] venv not found: %BACKEND_DIR%\.venv
echo       run these first:
echo         cd backend
echo         python -m venv .venv
echo         .venv\Scripts\python.exe -m pip install -r requirements.txt
exit /b 1
:backend_launch
echo [..] starting backend ...
start "peixun-backend" /min /d "%BACKEND_DIR%" cmd /c ""%BACKEND_DIR%\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port %BACKEND_PORT% >> "%LOG_DIR%\backend.log" 2>&1"
call :wait_http "http://127.0.0.1:%BACKEND_PORT%/api/v1/time" %TIMEOUT_SEC%
if not errorlevel 1 goto :backend_ready
echo [ERR] backend failed to start, last log lines:
call :tail "%LOG_DIR%\backend.log" 15
exit /b 1
:backend_ready
call :save_pid %BACKEND_PORT% "%RUN_DIR%\backend.pid"
if not errorlevel 1 goto :backend_saved
echo [ERR] backend is not listening on port %BACKEND_PORT%
exit /b 1
:backend_saved
echo [OK] backend ready: http://127.0.0.1:%BACKEND_PORT%/docs  pid !LISTEN_PID!
exit /b 0

:start_frontend
where npm >nul 2>&1
if errorlevel 1 goto :npm_not_found
if exist "%FRONTEND_DIR%\node_modules" goto :frontend_launch
echo [..] node_modules missing, running npm install - can take a while
pushd "%FRONTEND_DIR%"
call npm install --no-fund --no-audit
set "INSTALL_RC=!errorlevel!"
popd
if not "!INSTALL_RC!"=="0" goto :npm_install_failed
:frontend_launch
echo [..] starting frontend ...
start "peixun-frontend" /min /d "%FRONTEND_DIR%" cmd /c "npm run dev -- --host 0.0.0.0 --port %FRONTEND_PORT% >> "%LOG_DIR%\frontend.log" 2>&1"
call :wait_http "http://127.0.0.1:%FRONTEND_PORT%/" %TIMEOUT_SEC%
if not errorlevel 1 goto :frontend_ready
echo [ERR] frontend failed to start, last log lines:
call :tail "%LOG_DIR%\frontend.log" 15
exit /b 1
:frontend_ready
call :save_pid %FRONTEND_PORT% "%RUN_DIR%\frontend.pid"
if not errorlevel 1 goto :frontend_saved
echo [ERR] frontend is not listening on port %FRONTEND_PORT%
exit /b 1
:frontend_saved
echo [OK] frontend ready: http://127.0.0.1:%FRONTEND_PORT%/  pid !LISTEN_PID!
exit /b 0
:npm_not_found
echo [ERR] npm not found, install Node.js 18+ first
exit /b 1
:npm_install_failed
echo [ERR] npm install failed, check network or registry settings
exit /b 1


rem ============================================================
rem  helpers
rem ============================================================

:wait_http
rem %1 = url, %2 = timeout seconds
set /a WAIT_LEFT=%~2
:wait_http_loop
set "HTTP_CODE="
curl.exe -s -o NUL -m 2 -w "%%{http_code}" "%~1" > "%TEMP%\peixun_http.tmp" 2>nul
if not exist "%TEMP%\peixun_http.tmp" goto :wait_http_next
set /p HTTP_CODE=<"%TEMP%\peixun_http.tmp"
:wait_http_next
if "!HTTP_CODE!"=="200" goto :wait_http_ok
set /a WAIT_LEFT-=1
if !WAIT_LEFT! leq 0 exit /b 1
ping -n 2 127.0.0.1 >nul
goto :wait_http_loop
:wait_http_ok
del /q "%TEMP%\peixun_http.tmp" >nul 2>&1
exit /b 0

:save_pid
rem %1 = port, %2 = pid file
set "LISTEN_PID="
for /f "tokens=5" %%P in ('netstat -ano ^| findstr /i "LISTENING" ^| findstr /c:":%~1 "') do set "LISTEN_PID=%%P"
if not defined LISTEN_PID exit /b 1
>"%~2" echo !LISTEN_PID!
exit /b 0

:tail
rem %1 = file, %2 = lines
if not exist "%~1" exit /b 0
set "LINE_INFO="
for /f "delims=" %%A in ('find /c /v "" ^< "%~1"') do set "LINE_INFO=%%A"
set "TOTAL="
for %%B in (!LINE_INFO!) do set "TOTAL=%%B"
if not defined TOTAL exit /b 0
set /a FROM=TOTAL-%~2
if !FROM! lss 0 set "FROM=0"
echo ----- %~1 - last %~2 lines -----
more +!FROM! "%~1"
echo ------------------------------
exit /b 0

:pause_if_needed
rem keep a short pause so double-click users can read the urls.
rem do NOT echo %cmdcmdline%: it may contain < > which become redirections.
echo Tip: services keep running in the two minimized windows.
echo This window returns to prompt in 8 seconds.
ping -n 9 127.0.0.1 >nul
exit /b 0
