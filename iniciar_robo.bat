@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Robo S2_AGR — CLEAN + EXECUTOR + ROBO (LIVE)

rem ============================================================
rem [0] Auto-elevar para Administrador  (MANTIDO - funcional)
rem ============================================================
powershell -NoProfile -Command ^
 "if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)) { Start-Process -Verb RunAs -FilePath '%~f0'; exit 1 } else { exit 0 }"
if errorlevel 1 exit /b

echo ============================================================
echo [OK] Rodando como Administrador — %DATE% %TIME%
echo ============================================================

rem ============================================================
rem UTF-8 / Python flags
rem ============================================================
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYFLAGS=-X utf8 -u"

rem ============================================================
rem Paths principais (use past directory so script can be moved)
rem ============================================================
rem %~dp0 é a pasta onde este .bat reside, com \ no fim
set "ROOT=%~dp0"
set "PY=C:\Users\marci\AppData\Local\Programs\Python\Python313\python.exe"

rem ============================================================
rem Scripts usados
rem ============================================================
set "CLEAN=DOLPRO_clean.py"
set "EXEC=Superdom_exec.py"
set "ROBO=ROBO_S2_AGR_replay_live.py"

rem ============================================================
rem Flags do SuperDOM (ROBUSTO - alinhado ao teste que funcionou)
rem  - arm-ladder + pre-esc + foco sem cooldown para teste
rem ============================================================
set "EXEC_FLAGS=--window-title SuperDOM --coords-file %ROOT%\config\coordenadas.json --focus-mode click --warmup-sec 1 --max-stale-sec 30 --focus-retries 8 --poll-sleep 0.005 --focus-cooldown-s 0 --post-focus-sleep 0.05 --key-hold-s 0.03 --arm-ladder --arm-clicks 2 --pre-esc --mark-failed-on-focus"

rem ============================================================
rem Checagens críticas
rem ============================================================
if not exist "%ROOT%" (
  echo [ERRO] Pasta ROOT não encontrada: %ROOT%
  pause
  exit /b 1
)

if not exist "%PY%" (
  echo [ERRO] Python não encontrado: %PY%
  pause
  exit /b 1
)

if not exist "%ROOT%\%CLEAN%" (
  echo [ERRO] CLEAN não encontrado: %ROOT%\%CLEAN%
  pause
  exit /b 1
)

if not exist "%ROOT%\%EXEC%" (
  echo [ERRO] Executor não encontrado: %ROOT%\%EXEC%
  pause
  exit /b 1
)

if not exist "%ROOT%\%ROBO%" (
  echo [ERRO] ROBO não encontrado: %ROOT%\%ROBO%
  pause
  exit /b 1
)

if not exist "%ROOT%\config\coordenadas.json" (
  echo [ERRO] coordenadas.json não encontrado em %ROOT%\config
  pause
  exit /b 1
)

if not exist "%ROOT%\logs" mkdir "%ROOT%\logs"

pushd "%ROOT%"

echo [DBG] ROOT=%ROOT%
echo [DBG] PY=%PY%
echo [DBG] EXEC_FLAGS=%EXEC_FLAGS%

rem ============================================================
rem [1] CLEAN
rem ============================================================
echo [INFO] Iniciando CLEAN (minimizado)...
start "CLEAN_DOLPRO" /ABOVENORMAL /MIN ^
"%PY%" %PYFLAGS% "%ROOT%\%CLEAN%"

rem ============================================================
rem [2] EXECUTOR — SuperDOM
rem ============================================================
echo [INFO] Iniciando SuperDOM EXECUTOR (minimizado / HIGH)...
start "EXEC_SUPERDOM" /HIGH /MIN ^
"%PY%" %PYFLAGS% "%ROOT%\%EXEC%" %EXEC_FLAGS%

rem ============================================================
rem Aguarda executor estabilizar
rem ============================================================
timeout /t 2 /nobreak >nul

rem ============================================================
rem [3] ROBO — LIVE
rem ============================================================
echo [INFO] Iniciando ROBO (console visível)...
start "ROBO_S2_AGR" /HIGH ^
"%PY%" %PYFLAGS% "%ROOT%\%ROBO%"

popd

echo.
echo ============================================================
echo [OK] Robo iniciado com sucesso.
echo ============================================================
echo.

pause
exit /b 0





































