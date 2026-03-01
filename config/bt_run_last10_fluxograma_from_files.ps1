# bt_run_last10_fluxograma_from_files.ps1
$ErrorActionPreference = 'Stop'

# ==== CONFIG ====
$Root   = 'C:\Projetos\RoboMiniDolar'
$PyExe  = 'C:\Users\marci\AppData\Local\Programs\Python\Python313\python.exe'
$Sim    = Join-Path $Root 'simulador_fluxograma.py'
$Panel  = Join-Path $Root 'tools\bt_show_last10.py'

$LogsDir = Join-Path $Root 'logs'
$OutLog  = Join-Path $LogsDir 'bt_fluxo_last10_run_out.txt'
$ErrLog  = Join-Path $LogsDir 'bt_fluxo_last10_run_err.txt'

if (-not (Test-Path $PyExe)) { throw "Python nao encontrado em $PyExe" }
if (-not (Test-Path $Sim))   { throw "Simulador nao encontrado em $Sim" }
if (-not (Test-Path $Panel)) { throw "Painel 10d nao encontrado em $Panel" }

New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
if (Test-Path $OutLog) { Remove-Item $OutLog -Force }
if (Test-Path $ErrLog) { Remove-Item $ErrLog -Force }

# ==== FERIADOS B3 2025 (ajuste se quiser) ====
# Use datas no formato yyyy-MM-dd
$Feriados = @(
  '2025-01-01','2025-03-03','2025-03-04','2025-04-18','2025-04-21',
  '2025-05-01','2025-06-19','2025-09-07','2025-10-12','2025-11-02',
  '2025-11-15','2025-12-24','2025-12-25','2025-12-31'
) | ForEach-Object { [datetime]::ParseExact($_,'yyyy-MM-dd',$null) }

function Is-B3BusinessDay([datetime]$d) {
  return ($d.DayOfWeek -ne 'Saturday' -and
          $d.DayOfWeek -ne 'Sunday'  -and
          -not $Feriados.Contains($d.Date))
}

# ==== COLETA DOS ARQUIVOS EXISTENTES ====
$files = Get-ChildItem -Path $Root -Filter 'DOLPRO_*.csv' -File |
         Sort-Object LastWriteTime -Descending
if (-not $files) {
  Write-Warning "Nenhum DOLPRO_*.csv encontrado."
  exit 0
}

$dates = @()
foreach ($f in $files) {
  if ($f.Name -match 'DOLPRO_(\d{2})_(\d{2})_(\d{4})\.csv') {
    $d = [datetime]::ParseExact("$($Matches[1])-$($Matches[2])-$($Matches[3])",'dd-MM-yyyy',$null)
    if (Is-B3BusinessDay $d) { $dates += $d.Date }
  }
}
$dates = $dates | Sort-Object -Descending -Unique | Select-Object -First 10
if (-not $dates) {
  Write-Warning "Nenhum dia util (com arquivo) encontrado."
  exit 0
}

"`n== Dias que serao simulados (FLOW_CTX_V1) ==" | Tee-Object -FilePath $OutLog -Append
foreach ($d in $dates) { $d.ToString('yyyy-MM-dd') | Tee-Object -FilePath $OutLog -Append }

# ==== EXECUCAO ====
$failed = @()
foreach ($d in ($dates | Sort-Object)) {  # ordem cronologica
  $dIso = $d.ToString('yyyy-MM-dd')
  "Simulando dia $($d.ToString('dd/MM/yyyy')) (fluxograma)." | Tee-Object -FilePath $OutLog -Append
  try {
    # Nao interromper o script por stderr do Python; avaliar pelo exit code
    $oldEA = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & "$PyExe" -u "$Sim" --date "$dIso" 1>> "$OutLog" 2>> "$ErrLog"
    $code = $LASTEXITCODE
    $ErrorActionPreference = $oldEA

    if ($code -ne 0) {
      Write-Warning "Falhou $dIso (ExitCode=$code). Veja logs."
      $failed += $dIso
    } else {
      "Concluido ( $($d.ToString('dd/MM/yyyy')) )." | Tee-Object -FilePath $OutLog -Append
    }
  } catch {
    Write-Warning ("Excecao ao rodar {0}: {1}" -f $dIso, $_.Exception.Message)
    $failed += $dIso
  }
}

# ==== MOSTRA O PAINEL 10d ====
try {
  & "$PyExe" "$Panel" 1>> "$OutLog" 2>> "$ErrLog"
} catch {
  Write-Warning ("Erro ao abrir painel: {0}" -f $_.Exception.Message)
}

"`n[FIM] Veja tambem:`n - $OutLog`n - $ErrLog" | Tee-Object -FilePath $OutLog -Append
if ($failed.Count -gt 0) {
  Write-Host ("Falhou em: {0}" -f ($failed -join ', ')) -ForegroundColor Yellow
}


