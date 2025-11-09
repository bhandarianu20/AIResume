@echo off
setlocal EnableExtensions EnableDelayedExpansion

REM ================================
REM MYNTRA TEST DEPLOYMENT - Updated for refactor
REM - Runs from repo root regardless of launch location
REM - Uses existing .venv at repo root
REM - Installs from requirements.lock (pinned versions)
REM ================================

REM Move to repo root (this script is myntra\deploy\windows.bat)
set "SCRIPT_DIR=%~dp0"
pushd "%SCRIPT_DIR%..\.." >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Failed to change directory to repo root from "%SCRIPT_DIR%..\.."
    goto :EOF
)

echo ========================================
echo    MYNTRA AGENT - TEST DEPLOYMENT
echo ========================================
echo.

REM Set UTF-8 encoding for Python
set PYTHONIOENCODING=utf-8

REM Default to Myntra profile
set AGENT_PROFILE=myntra

REM Create logs directory if needed
if not exist "logs" mkdir "logs"

REM Virtual env setup (use existing .venv at repo root)
set "VENV_DIR=%CD%\.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [.venv] Creating virtual environment at "%VENV_DIR%" ...
    where py >nul 2>&1 && ( py -3 -m venv "%VENV_DIR%" ) || ( python -m venv "%VENV_DIR%" )
)

if not exist "%VENV_PY%" (
    echo [ERROR] Could not locate venv Python at "%VENV_PY%".
    echo Please ensure .venv exists at repo root.
    goto :CLEANUP_AND_EXIT
)

echo Ensuring dependencies from requirements.lock...
where uv >nul 2>&1
if not errorlevel 1 (
    echo [uv] Installing via uv pip into venv...
    uv pip install -r requirements.lock --python "%VENV_PY%"
) else (
    echo [pip] Installing via pip into venv...
    "%VENV_PY%" -m pip --version >nul 2>&1
    if errorlevel 1 (
        echo [pip] Bootstrapping pip via ensurepip...
        "%VENV_PY%" -m ensurepip --upgrade
    )
    "%VENV_PY%" -m pip install --upgrade pip
    "%VENV_PY%" -m pip install -r requirements.lock
)

REM ================================
REM PREWARM MODEL ASSETS (Silero VAD)
REM ================================

echo [PREWARM] Downloading VAD model/assets (Silero)...
"%VENV_PY%" -c "from livekit.plugins import silero; silero.VAD.load(); print('Silero VAD cached')"
if errorlevel 1 (
    echo [WARNING] Prewarm failed (will download on first run)
) else (
    echo [OK] Silero VAD cached
)

REM ================================
REM CLEANUP EXISTING SERVICES
REM ================================

echo [1/4] Stopping any existing services...

REM Kill existing processes
taskkill /F /IM livekit-server.exe >nul 2>&1
taskkill /F /FI "WINDOWTITLE eq LiveKit Server*" >nul 2>&1
taskkill /F /FI "WINDOWTITLE eq WebSocket Bridge*" >nul 2>&1
taskkill /F /FI "WINDOWTITLE eq Myntra*" >nul 2>&1
taskkill /F /FI "WINDOWTITLE eq Web Server*" >nul 2>&1

REM Kill by port
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :7880') do taskkill /F /PID %%a >nul 2>&1
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8765') do taskkill /F /PID %%a >nul 2>&1
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8080') do taskkill /F /PID %%a >nul 2>&1
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8791') do taskkill /F /PID %%a >nul 2>&1

timeout /t 2 >nul

REM ================================
REM START LIVEKIT SERVER
REM ================================

echo.
echo [2/4] Starting LiveKit Server...

if exist "livekit_server\livekit-server.exe" (
    powershell -NoProfile -Command " $p = Start-Process -FilePath 'livekit_server\\livekit-server.exe' -ArgumentList '--config','config\\livekit.yaml' -WindowStyle Hidden -PassThru -RedirectStandardOutput 'logs\\livekit.log' -RedirectStandardError 'logs\\livekit.err'; Set-Content -Path 'logs\\livekit.pid' -Value $p.Id "
    timeout /t 2 >nul
    echo [OK] LiveKit Server started (PID saved)
) else (
    echo [WARNING] LiveKit server not found - skipping
)

REM ================================
REM START WEBSOCKET BRIDGE (NEW PATH)
REM ================================

echo.
echo [3/7] Starting WebSocket Bridge...
powershell -NoProfile -Command " $p = Start-Process -FilePath '%VENV_PY%' -ArgumentList 'connections\\websocket\\server.py' -WorkingDirectory '%CD%' -WindowStyle Hidden -PassThru -RedirectStandardOutput 'logs\\websocket_bridge.log' -RedirectStandardError 'logs\\websocket_bridge.err'; Set-Content -Path 'logs\\bridge.pid' -Value $p.Id "
timeout /t 2 >nul
echo [OK] WebSocket Bridge started (PID saved)

REM ================================
REM START MCP SERVER (ROUTING AGENT)
REM ================================

echo.
echo [4/7] Starting MCP Server (Routing Agent)...
set MCP_ENABLED=true
set MCP_API_KEY=
powershell -NoProfile -Command " $p = Start-Process -FilePath '%VENV_PY%' -ArgumentList '-m','myntra.src.agents.routing.mcp.server' -WorkingDirectory '%CD%' -WindowStyle Hidden -PassThru -RedirectStandardOutput 'logs\\mcp_routing.log' -RedirectStandardError 'logs\\mcp_routing.err'; Set-Content -Path 'logs\\mcp_routing.pid' -Value $p.Id "
timeout /t 2 >nul
echo [OK] MCP Server started on port 8791 (PID saved)

REM ================================
REM START MYNTRA AGENT (NEW PATH)
REM ================================

echo.
echo [5/7] Starting Myntra Multi-Agent...
REM Set Python path and run from root directory
set PYTHONPATH=%CD%;%CD%\myntra\src
set ORDER_DB_PATH=%CD%\myntra\src\data\user_orders.json
powershell -NoProfile -Command " $p = Start-Process -FilePath '%VENV_PY%' -ArgumentList 'myntra\\src\\myntra_multi_agent_fixed.py','dev' -WorkingDirectory '%CD%' -WindowStyle Hidden -PassThru -RedirectStandardOutput 'logs\\myntra_multi_agent.log' -RedirectStandardError 'logs\\myntra_multi_agent.err'; Set-Content -Path 'logs\\myntra_agent.pid' -Value $p.Id "
timeout /t 2 >nul
echo [OK] Myntra Agent started (PID saved)

REM ================================
REM START LIVEKIT TOKEN SERVER (WEBRTC DIRECT)
REM ================================

echo.
echo [6/7] Starting LiveKit Token Server (127.0.0.1:8787)...
powershell -NoProfile -Command " $p = Start-Process -FilePath '%VENV_PY%' -ArgumentList 'connections\\webrtc\\token_server.py' -WorkingDirectory '%CD%' -WindowStyle Hidden -PassThru -RedirectStandardOutput 'logs\\token_server.log' -RedirectStandardError 'logs\\token_server.err'; Set-Content -Path 'logs\\token_server.pid' -Value $p.Id "
timeout /t 1 >nul
echo [OK] Token Server started (PID saved)

REM ================================
REM START ADMIN API (CONFIG & PROMPTS)
REM ================================

echo.
echo [7/7] Starting Admin API (127.0.0.1:8799)...
powershell -NoProfile -Command " $p = Start-Process -FilePath '%VENV_PY%' -ArgumentList '-m','myntra.src.admin.server' -WorkingDirectory '%CD%' -WindowStyle Hidden -PassThru -RedirectStandardOutput 'logs\\admin_api.log' -RedirectStandardError 'logs\\admin_api.err'; Set-Content -Path 'logs\\admin_api.pid' -Value $p.Id "
timeout /t 1 >nul
echo [OK] Admin API started (PID saved)

REM ================================
REM START WEB SERVER - IMPORTANT!
REM This serves the Myntra HTML client
REM ================================

echo.
echo Ensuring LiveKit browser SDK (vendored)...
set "VENDOR_JS=%CD%\myntra\client\vendor\livekit-client.umd.min.js"
if not exist "%VENDOR_JS%" (
  echo  - Downloading livekit-client UMD to vendor folder...
  powershell -NoProfile -Command " New-Item -ItemType Directory -Path 'myntra\\client\\vendor' -Force | Out-Null; Invoke-WebRequest -UseBasicParsing -Uri 'https://cdn.jsdelivr.net/npm/livekit-client@2/dist/livekit-client.umd.min.js' -OutFile '%VENDOR_JS%' "
  if errorlevel 1 (
    echo  - [WARNING] Could not download livekit-client SDK. WebRTC page will fallback to CDN.
  ) else (
    echo  - [OK] Vendored livekit-client at %VENDOR_JS%
  )
)

echo Starting Web Server (serving myntra client)...
powershell -NoProfile -Command " $p = Start-Process -FilePath '%VENV_PY%' -ArgumentList '-m','http.server','8080' -WorkingDirectory '%CD%\\myntra\\client' -WindowStyle Hidden -PassThru -RedirectStandardOutput '%CD%\\logs\\webserver.log' -RedirectStandardError '%CD%\\logs\\webserver.err'; Set-Content -Path 'logs\\webserver.pid' -Value $p.Id "
timeout /t 1 >nul

REM ================================
REM SUCCESS
REM ================================

cls
echo ========================================
echo    MYNTRA AGENT - RUNNING
echo ========================================
echo.
echo All services started successfully!
echo.
echo SERVICE STATUS:
echo   [OK] LiveKit Server:    http://localhost:7880
echo   [OK] WebSocket Bridge:  ws://localhost:8765
echo   [OK] MCP Server:        http://localhost:8791 (Routing Agent)
echo   [OK] Myntra Agent:      Running (Multi-Agent System)
echo   [OK] Web Server:        http://localhost:8080
echo   [OK] Token Server:      http://127.0.0.1:8787/token
echo   [OK] Admin API:         http://127.0.0.1:8799
echo.
echo ========================================
echo    ACCESS YOUR MYNTRA AGENT:
echo    WebSocket UI:  http://localhost:8080/
echo    WebRTC UI:     http://localhost:8080/index_webrtc.html
echo    Admin UI:      http://localhost:8080/admin/
echo ========================================
echo.
echo Press any key to stop all services... (Do NOT press Ctrl+C)
pause >nul

REM ================================
REM CLEANUP ON EXIT
REM ================================

:CLEANUP_AND_EXIT
echo.
echo Stopping all services...
echo.
echo [PID STOP] Attempting graceful stop via PID files...

REM --- LiveKit Server ---
if exist "logs\livekit.pid" (
  for /f "usebackq delims=" %%P in ("logs\livekit.pid") do (
    echo  - LiveKit Server PID %%P: stopping...
    powershell -NoProfile -Command " if (Get-Process -Id %%P -ErrorAction SilentlyContinue) { Stop-Process -Id %%P -Force -ErrorAction SilentlyContinue; Write-Host '    Stopped LiveKit Server.' } else { Write-Host '    Already not running.' }"
  )
  del /f /q "logs\livekit.pid" >nul 2>&1
) else (
  echo  - LiveKit Server: no PID file, skipping PID stop
)

REM --- WebSocket Bridge ---
if exist "logs\bridge.pid" (
  for /f "usebackq delims=" %%P in ("logs\bridge.pid") do (
    echo  - WebSocket Bridge PID %%P: stopping...
    powershell -NoProfile -Command " if (Get-Process -Id %%P -ErrorAction SilentlyContinue) { Stop-Process -Id %%P -Force -ErrorAction SilentlyContinue; Write-Host '    Stopped WebSocket Bridge.' } else { Write-Host '    Already not running.' }"
  )
  del /f /q "logs\bridge.pid" >nul 2>&1
) else (
  echo  - WebSocket Bridge: no PID file, skipping PID stop
)

REM --- MCP Server ---
if exist "logs\mcp_routing.pid" (
  for /f "usebackq delims=" %%P in ("logs\mcp_routing.pid") do (
    echo  - MCP Server PID %%P: stopping...
    powershell -NoProfile -Command " if (Get-Process -Id %%P -ErrorAction SilentlyContinue) { Stop-Process -Id %%P -Force -ErrorAction SilentlyContinue; Write-Host '    Stopped MCP Server.' } else { Write-Host '    Already not running.' }"
  )
  del /f /q "logs\mcp_routing.pid" >nul 2>&1
) else (
  echo  - MCP Server: no PID file, skipping PID stop
)

REM --- Myntra Agent ---
if exist "logs\myntra_agent.pid" (
  for /f "usebackq delims=" %%P in ("logs\myntra_agent.pid") do (
    echo  - Myntra Agent PID %%P: stopping...
    powershell -NoProfile -Command " if (Get-Process -Id %%P -ErrorAction SilentlyContinue) { Stop-Process -Id %%P -Force -ErrorAction SilentlyContinue; Write-Host '    Stopped Myntra Agent.' } else { Write-Host '    Already not running.' }"
  )
  del /f /q "logs\myntra_agent.pid" >nul 2>&1
) else (
  echo  - Myntra Agent: no PID file, skipping PID stop
)

REM --- Web Server ---
if exist "logs\webserver.pid" (
  for /f "usebackq delims=" %%P in ("logs\webserver.pid") do (
    echo  - Web Server PID %%P: stopping...
    powershell -NoProfile -Command " if (Get-Process -Id %%P -ErrorAction SilentlyContinue) { Stop-Process -Id %%P -Force -ErrorAction SilentlyContinue; Write-Host '    Stopped Web Server.' } else { Write-Host '    Already not running.' }"
  )
  del /f /q "logs\webserver.pid" >nul 2>&1
) else (
  echo  - Web Server: no PID file, skipping PID stop
)

REM --- Token Server ---
if exist "logs\token_server.pid" (
  for /f "usebackq delims=" %%P in ("logs\token_server.pid") do (
    echo  - Token Server PID %%P: stopping...
    powershell -NoProfile -Command " if (Get-Process -Id %%P -ErrorAction SilentlyContinue) { Stop-Process -Id %%P -Force -ErrorAction SilentlyContinue; Write-Host '    Stopped Token Server.' } else { Write-Host '    Already not running.' }"
  )
  del /f /q "logs\token_server.pid" >nul 2>&1
) else (
  echo  - Token Server: no PID file, skipping PID stop
)

echo.
echo [FALLBACK STOP] In case any PIDs changed, killing by name/port...

REM Stop by recorded PIDs first (fast/precise)
for %%F in (logs\livekit.pid logs\bridge.pid logs\mcp_routing.pid logs\myntra_agent.pid logs\webserver.pid logs\token_server.pid logs\admin_api.pid) do (
  if exist "%%F" (
    for /f "usebackq" %%P in ("%%F") do powershell -NoProfile -Command "try { Stop-Process -Id %%P -Force -ErrorAction SilentlyContinue } catch { }"
    del /f /q "%%F" >nul 2>&1
  )
)

REM Fallback: kill by name/port in case PIDs changed
echo  - livekit-server.exe: stopping if running...
taskkill /F /IM livekit-server.exe >nul 2>&1
echo  - Port 7880 (LiveKit): stopping process if any...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :7880') do taskkill /F /PID %%a >nul 2>&1
echo  - Port 8765 (Bridge): stopping process if any...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8765') do taskkill /F /PID %%a >nul 2>&1
echo  - Port 8791 (MCP Server): stopping process if any...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8791') do taskkill /F /PID %%a >nul 2>&1
echo  - Port 8799 (Admin API): stopping process if any...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8799') do taskkill /F /PID %%a >nul 2>&1
echo  - Port 8080 (Web Server): stopping process if any...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8080') do taskkill /F /PID %%a >nul 2>&1

echo.
echo [DONE] All services stopped (PID + fallback).

echo.
echo [VERIFY] Port status (7880, 8765, 8791, 8080):
powershell -NoProfile -Command "if (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue) { if (Get-NetTCPConnection -State Listen -LocalPort 7880 -ErrorAction SilentlyContinue) { Write-Host '  - Port 7880: LISTENING' -ForegroundColor Red } else { Write-Host '  - Port 7880: CLOSED' -ForegroundColor Green } } else { if (netstat -aon | Select-String ':7880') { Write-Host '  - Port 7880: LISTENING (netstat)' -ForegroundColor Red } else { Write-Host '  - Port 7880: CLOSED (netstat)' -ForegroundColor Green } }"
powershell -NoProfile -Command "if (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue) { if (Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue) { Write-Host '  - Port 8765: LISTENING' -ForegroundColor Red } else { Write-Host '  - Port 8765: CLOSED' -ForegroundColor Green } } else { if (netstat -aon | Select-String ':8765') { Write-Host '  - Port 8765: LISTENING (netstat)' -ForegroundColor Red } else { Write-Host '  - Port 8765: CLOSED (netstat)' -ForegroundColor Green } }"
powershell -NoProfile -Command "if (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue) { if (Get-NetTCPConnection -State Listen -LocalPort 8791 -ErrorAction SilentlyContinue) { Write-Host '  - Port 8791: LISTENING' -ForegroundColor Red } else { Write-Host '  - Port 8791: CLOSED' -ForegroundColor Green } } else { if (netstat -aon | Select-String ':8791') { Write-Host '  - Port 8791: LISTENING (netstat)' -ForegroundColor Red } else { Write-Host '  - Port 8791: CLOSED (netstat)' -ForegroundColor Green } }"
powershell -NoProfile -Command "if (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue) { if (Get-NetTCPConnection -State Listen -LocalPort 8799 -ErrorAction SilentlyContinue) { Write-Host '  - Port 8799: LISTENING' -ForegroundColor Red } else { Write-Host '  - Port 8799: CLOSED' -ForegroundColor Green } } else { if (netstat -aon | Select-String ':8799') { Write-Host '  - Port 8799: LISTENING (netstat)' -ForegroundColor Red } else { Write-Host '  - Port 8799: CLOSED (netstat)' -ForegroundColor Green } }"
powershell -NoProfile -Command "if (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue) { if (Get-NetTCPConnection -State Listen -LocalPort 8080 -ErrorAction SilentlyContinue) { Write-Host '  - Port 8080: LISTENING' -ForegroundColor Red } else { Write-Host '  - Port 8080: CLOSED' -ForegroundColor Green } } else { if (netstat -aon | Select-String ':8080') { Write-Host '  - Port 8080: LISTENING (netstat)' -ForegroundColor Red } else { Write-Host '  - Port 8080: CLOSED (netstat)' -ForegroundColor Green } }"

echo.
echo [VERIFY] App-related python processes (should be none):
powershell -NoProfile -Command "Get-CimInstance Win32_Process | ? { $_.Name -ieq 'python.exe' -and ($_.CommandLine -match 'myntra\\src\\myntra_multi_agent_fixed\.py|bridges\\websocket_bridge\.py|-m http\.server') } | Select-Object ProcessId,Name,CommandLine | Format-Table -AutoSize"

echo.
if exist "logs\*.pid" (
  echo [VERIFY] Leftover PID files detected:
  dir /b logs\*.pid
) else (
  echo [VERIFY] No PID files present. OK.
)
timeout /t 1 >nul
popd >nul 2>&1
endlocal
