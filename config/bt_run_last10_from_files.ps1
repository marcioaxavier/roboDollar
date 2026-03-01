# bt_run_last10_from_files.ps1 — últimos 10 dias úteis (DOLPRO_*.csv) com diagnóstico e continuidade
$ErrorActionPreference = 'Stop'

# === Caminhos / Config ===
$Root    = 'C:\Projetos\RoboMiniDolar'
$PyExe   = 'C:\Users\marci\AppData\Local\Programs\Python\Python313\python.exe'
$Follow  = Join-Path $Root 'simulador_follow_from_clean.py'
$Tool    = Join-Path $Root 'tools\bt_show_last10.py'
$LogsDir = Join-Path $Root 'logs'

$OutLog   = Join-Path $LogsDir 'bt_last10_run_out.txt'
$ErrLog   = Join-Path $LogsDir 'bt_last10_run_err.txt'
$PanelTxt = Join-Path $LogsDir 'bt_last10.txt'

# Força UTF-8 (acentos)
$env:PYTHONUTF8 = '1'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# === Checagens ===
if (-not (Test-Path $PyExe))  { throw "Python não encontrado em $PyExe" }
if (-not (Test-Path $Follow)) { throw "simulador_follow_from_clean.py não encontrado em $Follow" }
if (-not (Test-Path $Tool))   { throw "bt_show_last10.py não encontrado em $Tool" }

New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
# zera logs
'' | Out-File -FilePath $OutLog -Encoding utf8 -Force
'' | Out-File -FilePath $ErrLog -Encoding utf8 -Force

# === Feriados B3 (2025) — ajuste/expanda se quiser
$B3Holidays = @(
  '2025-01-01','2025-02-03','2025-02-04','2025-03-03','2025-04-18','2025-04-21',
  '2025-05-01','2025-06-19','2025-09-07','2025-10-12','2025-11-02','2025-11-15',
  '2025-11-20','2025-12-24','2025-12-25','2025-12-31'
) | ForEach-Object { [datetime]::ParseExact($_,'yyyy-MM-dd',$null) }

function Is-B3BusinessDay([datetime]$d) {
  if ($d.DayOfWeek -eq 'Saturday' -or $d.DayOfWeek -eq 'Sunday') { return $false }
  foreach($h in $B3Holidays){ if ($d.Date -eq $h.Date) { return $false } }
  return $true
}

# === Coleta de arquivos DOLPRO_* (dd_MM_yyyy OU yyyy-MM-dd)
$files = Get-ChildItem -LiteralPath $Root -Filter 'DOLPRO_*.csv' -File -ErrorAction SilentlyContinue
if (-not $files) { Write-Host "Nenhum DOLPRO_*.csv encontrado em $Root"; exit 0 }

$dates = @()
foreach($f in $files){
  $name = $f.BaseName
  if ($name -match '^DOLPRO_(\d{2})_(\d{2})_(\d{4})$') {
    $dates += [datetime]::ParseExact("$($Matches[1])/$($Matches[2])/$($Matches[3])",'dd/MM/yyyy',$null)
    continue
  }
  if ($name -match '^DOLPRO_(\d{4})-(\d{2})-(\d{2})$') {
    $dates += [datetime]::ParseExact("$($Matches[1])-$($Matches[2])-$($Matches[3])",'yyyy-MM-dd',$null)
    continue
  }
}

if (-not $dates) { Write-Host "Nenhuma data válida encontrada nos nomes."; exit 0 }

$uniqDates = $dates | Sort-Object -Unique
$bizDates  = $uniqDates | Where-Object { Is-B3BusinessDay $_ }
if (-not $bizDates) { Write-Host "Nenhum dia útil encontrado."; exit 0 }

$last10 = $bizDates | Sort-Object -Descending | Select-Object -First 10 | Sort-Object

"== DIAS A SIMULAR ==" | Tee-Object -FilePath $OutLog -Append | Out-Null
$last10 | ForEach-Object { $_.ToString('yyyy-MM-dd') } | Tee-Object -FilePath $OutLog -Append | Out-Null
"`n" | Tee-Object -FilePath $OutLog -Append | Out-Null

# === Função helper para rodar um dia com Start-Process (sem NativeCommandError)
function Invoke-DaySim([string]$py, [string]$scriptPath, [string]$isoDate, [string]$outLog, [string]$errLog) {
  $args = @('-u', $scriptPath, '--date', $isoDate)
  'CMD: "{0}" {1}' -f $py, ($args -join ' ') | Tee-Object -FilePath $outLog -Append | Out-Null

  $p = Start-Process -FilePath $py `
                     -ArgumentList $args `
                     -NoNewWindow `
                     -Wait `
                     -PassThru `
                     -RedirectStandardOutput $outLog `
                     -RedirectStandardError  $errLog
  return $p.ExitCode
}

# === Loop principal
$fail = @()
foreach($d in $last10) {
  $dIso   = $d.ToString('yyyy-MM-dd')
  $dHuman = $d.ToString('dd/MM/yyyy')
  Write-Host "▶️  Simulando dia $dHuman (bruto → clean interno via context_engine)."

  try {
    $code = Invoke-DaySim -py $PyExe -scriptPath $Follow -isoDate $dIso -outLog $OutLog -errLog $ErrLog
    if ($code -ne 0) {
      $fail += $dIso
      Write-Warning ("Falhou {0} (ExitCode={1}). Últimas linhas do erro:" -f $dIso,$code)
      if (Test-Path $ErrLog) {
        Get-Content $ErrLog -Tail 40 | Write-Host
      }
    } else {
      Write-Host "✅ Concluído ( $dHuman )."
    }
  } catch {
    $fail += $dIso
    # >>> aqui estava o erro: $dIso: ...  — corrigido usando $($dIso)
    Write-Warning ("Exceção ao rodar {0}: {1}" -f $dIso, $_.Exception.Message)
    if (Test-Path $ErrLog) {
      Get-Content $ErrLog -Tail 40 | Write-Host
    }
  }
}

# === Painel agregador
"== PAINEL 10 DIAS ==" | Tee-Object -FilePath $OutLog -Append | Out-Null
& "$PyExe" "$Tool" 1>> "$OutLog" 2>> "$ErrLog"

if (Test-Path $PanelTxt) {
  Start-Process notepad.exe "`"$PanelTxt`""
} else {
  Write-Host "Painel não encontrou dados; veja os logs."
}

Write-Host "`n[FIM] Veja também:"
Write-Host " - $OutLog"
Write-Host " - $ErrLog"
if ($fail.Count -gt 0) {
  Write-Host ("⚠️  Falhou em: {0}" -f ($fail -join ', '))
}


