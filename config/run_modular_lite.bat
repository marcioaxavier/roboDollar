@echo off
setlocal
chcp 65001 >nul
title Robo Pivos — MODULAR LITE (DEBUG)

rem ===== Raiz e Python =====
set "ROOT=C:\Projetos\RoboMiniDolar"
set "PY=C:\Users\marci\AppData\Local\Programs\Python\Python313\python.exe"

rem ===== Ambiente Python =====
set "PYTHONUNBUFFERED=1"
set "PYTHONIOENCODING=UTF-8"
set "PYTHONPATH=%ROOT%;"

rem ===== Arquivos =====
set "CLEAN=DOLPRO_clean.py"
set "PIVOS=robo_pivos_main.py"

rem ===== Descobrir executor =====
set "EXEC=superdom.py"
if exist "%ROOT%\superdom_exec.py" set "EXEC=superdom_exec.py"

rem ===== Flags do executor =====
set "EXEC_FLAGS=--window-title SuperDOM --coords-file %ROOT%\config\coordenadas.json --focus-mode click --min-gap-same-side 0.30 --warmup-sec 1 --max-stale-sec 30 --focus-retries 8 --post-focus-sleep 0.00 --poll-sleep 0.005 --focus-cooldown-s 0.30 --mark-failed-on-focus"
rem set "EXEC_FLAGS=%EXEC_FLAGS% --pre-esc"

rem ===== Checagens =====
if not exist "%PY%"                 ( echo [ERRO] Python nao encontrado: "%PY%" & pause & exit /b 1 )
if not exist "%ROOT%\%CLEAN%"       ( echo [ERRO] Nao encontrei: %ROOT%\%CLEAN% & pause & exit /b 1 )
if not exist "%ROOT%\%PIVOS%"       ( echo [ERRO] Nao encontrei: %ROOT%\%PIVOS% & pause & exit /b 1 )
if not exist "%ROOT%\%EXEC%"        ( echo [ERRO] Nao encontrei: %ROOT%\%EXEC% & echo Candidatos: & dir /b "%ROOT%\superdom*.py" & pause & exit /b 1 )

if not exist "%ROOT%\logs"   mkdir "%ROOT%\logs"
if not exist "%ROOT%\config" mkdir "%ROOT%\config"

set "PIVOS_OUT=%ROOT%\logs\pivos_out.txt"
set "PIVOS_ERR=%ROOT%\logs\pivos_err.txt"
if exist "%PIVOS_OUT%" del /q "%PIVOS_OUT%"
if exist "%PIVOS_ERR%" del /q "%PIVOS_ERR%"

echo ============================================
"%PY%" -V
echo Pasta do projeto: %ROOT%
echo CLEAN:  %CLEAN%
echo EXEC:   %EXEC%
echo PIVOS:  %PIVOS%
echo PYTHONPATH: %PYTHONPATH%
echo ============================================

pushd "%ROOT%"

echo [INFO] Iniciando %CLEAN% (minimizado)...
start "CLEAN_DOLPRO" /ABOVENORMAL /MIN "%PY%" -u "%ROOT%\%CLEAN%"

echo [INFO] Iniciando %EXEC% (minimizado, alta prioridade)...
start "EXEC_SUPERDOM" /HIGH /MIN "%PY%" "%ROOT%\%EXEC%" %EXEC_FLAGS%

rem ========= PIVOS em console PRESO (cmd /K) + logs =========
echo [INFO] Iniciando %PIVOS% (DEBUG: console preso + logs)...
start "PIVOS_DEBUG" cmd /K ""%PY%" -u "%ROOT%\%PIVOS%" 1>"%PIVOS_OUT%" 2>"%PIVOS_ERR%" & echo( & echo ========= ENCERRADO (exit %%errorlevel%%) ========= & echo Logs: & echo   %PIVOS_OUT% & echo   %PIVOS_ERR%"

popd
endlocal
