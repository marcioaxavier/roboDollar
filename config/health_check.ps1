# health_check.ps1
# Verifica pré-requisitos do Robô Pivôs (paths, Python, pacotes, escrita em pastas, arquivos críticos)
# Uso:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\health_check.ps1 -Root "C:\Projetos\RoboMiniDolar" -Py "C:\...\python.exe" [-Quiet]
param(
  [Parameter(Mandatory=$true)][string]$Root,
  [Parameter(Mandatory=$true)][string]$Py,
  [switch]$Quiet
)

$ErrorActionPreference = 'Stop'

function Log($msg, [string]$lvl="INFO") {
  if ($Quiet) { return }
  $ts = (Get-Date).ToString("HH:mm:ss")
  Write-Host "[$lvl $ts] $msg"
}

function Ok($msg)    { Log $msg " OK " }
function Warn($msg)  { Log $msg "WARN" }
function Fail($msg)  { Log $msg "FAIL" }

# ---- 1) Paths e diretórios básicos ----
try {
  Log "Root: $Root"
  Log "Python: $Py"
  if (-not (Test-Path -LiteralPath $Root)) { throw "Root não existe: $Root" }
  if (-not (Test-Path -LiteralPath $Py))   { throw "Python não encontrado: $Py" }

  $folders = @("$Root\logs", "$Root\config", "$Root\tools", "$Root\core")
  foreach ($f in $folders) {
    if (-not (Test-Path -LiteralPath $f)) {
      New-Item -ItemType Directory -Path $f -Force | Out-Null
      Ok "Criado: $f"
    } else {
      Ok "Existe: $f"
    }
  }
} catch {
  Fail $_.Exception.Message
  exit 1
}

# ---- 2) Arquivos críticos ----
$filesRequired = @(
  "$Root\DOLPRO_clean.py",
  "$Root\robo_pivos_main.py",
  "$Root\simulador_follow_from_clean.py",
  "$Root\bt_30d_report.py",
  "$Root\context_engine.py",
  "$Root\bt_context_router.py"
)
$executor = "$Root\superdom_exec.py"
if (-not (Test-Path -LiteralPath $executor)) { $executor = "$Root\superdom.py" }

$missing = @()
foreach ($f in $filesRequired) {
  if (-not (Test-Path -LiteralPath $f)) { $missing += $f }
}
if (-not (Test-Path -LiteralPath $executor)) {
  $missing += "$Root\superdom_exec.py/superdom.py"
}

if ($missing.Count -gt 0) {
  $missing | ForEach-Object { Fail "Faltando: $_" }
  exit 1
} else {
  Ok "Todos os scripts principais encontrados."
  Ok "Executor: $executor"
}

# ---- 3) Coordenadas do executor (aviso) ----
$coords = "$Root\config\coordenadas.json"
if (-not (Test-Path -LiteralPath $coords)) {
  Warn "Arquivo de coordenadas ausente: $coords (o executor pode não focar o SuperDOM)"
} else {
  Ok "coords ok: $coords"
}

# ---- 4) Teste de escrita em logs/config/tools ----
try {
  $probeLog = Join-Path "$Root\logs" "probe_write.txt"
  "probe $(Get-Date -Format s)" | Out-File -Encoding UTF8 -FilePath $probeLog -Force
  Ok "Escrita em logs ok."
} catch {
  Fail "Falha ao escrever em logs: $($_.Exception.Message)"; exit 1
}

try {
  $probeCfg = Join-Path "$Root\config" "probe_write.txt"
  "probe $(Get-Date -Format s)" | Out-File -Encoding UTF8 -FilePath $probeCfg -Force
  Ok "Escrita em config ok."
} catch {
  Fail "Falha ao escrever em config: $($_.Exception.Message)"; exit 1
}

# ---- 5) Verificar Python e versão ----
try {
  $ver = & "$Py" -V 2>&1
  Ok "Python version: $ver"
} catch {
  Fail "Não consegui executar o Python: $($_.Exception.Message)"
  exit 1
}

# ---- 6) Verificar import do pacote 'core' (PYTHONPATH + estrutura) ----
$env:PYTHONPATH = "$Root;$env:PYTHONPATH"
try {
  $tmpFile = Join-Path $env:TEMP "check_core_import.py"
  @"
import sys
sys.path.insert(0, r'$Root')
import core, core.constants, core.utils, core.loader, core.pivots, core.exec_queue, core.strategy, core.bandit, core.adapt, core.vdc
print('OK_IMPORT')
"@ | Out-File -FilePath $tmpFile -Encoding utf8

  $out = & "$Py" $tmpFile 2>&1
  Remove-Item $tmpFile -ErrorAction SilentlyContinue

  if ($out -match "OK_IMPORT") {
    Ok "Import de 'core' bem-sucedido."
  } else {
    Warn "Import de 'core' não confirmou 'OK_IMPORT'. Saída: $out"
  }
} catch {
  Fail "Falha no import do pacote 'core': $($_.Exception.Message)"
  exit 1
}


# ---- 7) CSVs esperados (somente checagem de cabeçalhos mínimos) ----
$csvs = @(
  "$Root\rt_multi_sinais.csv",
  "$Root\rt_multi_candidates.csv",
  "$Root\rt_multi_trades.csv",
  "$Root\rt_multi_resumo.csv",
  "$Root\rt_multi_noentry.csv",
  "$Root\rt_latency.csv",
  "$Root\rt_auto_adapt.csv",
  "$Root\logs\bandit_metrics.csv"
)
foreach ($csv in $csvs) {
  if (-not (Test-Path -LiteralPath $csv)) {
    # cria vazio (não-erro)
    try { New-Item -ItemType File -Path $csv -Force | Out-Null; Ok "Criado placeholder: $csv" } catch { Warn "Não consegui criar: $csv" }
  } else {
    Ok "CSV presente: $csv"
  }
}

# ---- 8) Verificação rápida de arquivo de dados (opcional) ----
# Procura um DOLPRO_*.csv recente para validar leitura básica
$recentData = Get-ChildItem -LiteralPath $Root -Filter "DOLPRO_*.csv" -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $recentData) {
  Warn "Nenhum DOLPRO_*.csv encontrado em $Root (ok se ainda não tem coleta hoje)"
} else {
  Ok "Encontrado arquivo de dados: $($recentData.Name)"
}

# ---- 9) Checagem de processos conflitantes (informativa) ----
try {
  $procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'"
  $interesting = @()
  foreach ($p in $procs) {
    $cmd = $p.CommandLine
    if ($cmd -match 'DOLPRO_clean\.py' -or
        $cmd -match 'superdom(_exec)?\.py' -or
        $cmd -match 'robo_pivos_main\.py' -or
        $cmd -match 'ROBO_pivos_multi\.py' -or
        $cmd -match 'simulador_follow_from_clean\.py' -or
        $cmd -match 'context_engine\.py' -or
        $cmd -match 'bt_context_router\.py') {
      $interesting += $p
    }
  }
  if ($interesting.Count -gt 0) {
    Warn "Já existem instâncias rodando (apenas informativo):"
    foreach ($p in $interesting) {
      Write-Host ("  PID {0,-7} | {1}" -f $p.ProcessId, $p.CommandLine)
    }
  } else {
    Ok "Nenhum processo do robô detectado em execução."
  }
} catch {
  Warn "Não consegui inspecionar processos: $($_.Exception.Message)"
}

# ---- 10) Resumo final ----
Ok "Health-check concluído."
exit 0
