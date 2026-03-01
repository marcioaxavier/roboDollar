@echo off
setlocal
chcp 65001 >nul

set "ROOT=C:\Projetos\RoboMiniDolar"
set "PY=C:\Users\marci\AppData\Local\Programs\Python\Python313\python.exe"

REM Mostra info
echo ============================================
"%PY%" -V
echo ROOT: %ROOT%
echo Robô (modulo): core.robo_pivos_main
echo PYTHONPATH: %ROOT%;
echo ============================================

REM Garante PYTHONPATH
set "PYTHONPATH=%ROOT%;"

pushd "%ROOT%"
echo [INFO] Abrindo o robô (janela separada)...
start "PIVOS (core.robo_pivos_main)" "%PY%" -u -m core.robo_pivos_main
popd

echo.
echo (Se a janela do robo NAO abrir, copie e cole este comando manualmente:)
echo   "%PY%" -u -m core.robo_pivos_main
echo.
endlocal
