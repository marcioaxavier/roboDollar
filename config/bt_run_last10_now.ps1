# bt_run_last10_now.ps1 — robusto (PS 5.1), sem cmd.exe /K
$ErrorActionPreference = 'Stop'

# === Caminhos / Config ===
$Root   = 'C:\Projetos\RoboMiniDolar'
$PyExe  = 'C:\Users\marci\AppData\Local\Programs\Python\Python313\python.exe'
$Follow = Join-Path $Root 'simulador_follow_from_clean.py'

$LogsDir = Join-Path $Root 'logs'
$OutLog  = Join-Path $LogsDir 'bt_last10_run_out.txt'
$ErrLog  = Join-Path $LogsDir 'bt_last10_run_err.txt'

if (-not (Test-Path $PyExe))   { throw "Python não encontrado em $PyExe" }
if (-not (Test-Path $Follow))  { throw "simulador_follow_from_clean.py não encontrado em $Follow" }

New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
if (Test-Path $OutLog) { Remove-Item $OutLog -Force }
if (Test-Path $ErrLog) { Remove-Item $ErrLog -Force }

# === Feriados B3 (ajuste/expanda) ===
$B3 = @(
  '2025-01-01','2025-01-20','2025-02-03','2025-02-04','2025-03-03','2025-04-18',
  '2025-04-21','2025-05-01','2025-06-19','2025-09-07','2025-10-12','2025-11-02',
  '2025-11-15','2025-11-20','2025-12-24','2025-12-25','2025-12-31'
) | ForEach-Object { [DateTime]::ParseExact($_, 'yyyy-MM-dd', $null) }

# === Coleta os 10 dias úteis mais recentes (pula sáb/dom/feriados B3) ===
$dates = New-Object System.Collections.Generic.List[datetime]
$cur = (Get-Date).Date.AddDays(-1)
while ($dates.Count -lt 10) {
  if ( ($cur.DayOfWeek -ne 'Saturday') -and ($cur.DayOfWeek -ne 'Sunday') -and (-not ($B3 -contains $cur)) ) {
    $dates.Add($cur)
  }
  $cur = $cur.AddDays(-1)
}
$dates = $dates | Sort-Object

"`n[RUN_LAST10_NOW] Dias a simular:`n" | Tee-Object -FilePath $OutLog -Append | Out-Null
$dates | ForEach-Object { $_.ToString('yyyy-MM-dd') } | Tee-Object -FilePath $OutLog -Append | Out-Null
"`n" | Tee-Object -FilePath $OutLog -Append | Out-Null

# === Executa o simulador por DIA (offline, --date), sem abortar em erro ===
foreach ($d in $dates) {
  $dIso = $d.ToString('yyyy-MM-dd')
  "`n=== Simulando $($d.ToString('dd/MM/yyyy')) (--date $dIso) ===`n" | Tee-Object -FilePath $OutLog -Append | Out-Null

  $args = @('-u', $Follow, '--date', $dIso)

  Start-Process -FilePath $PyExe `
                -ArgumentList $args `
                -NoNewWindow `
                -Wait `
                -RedirectStandardOutput $OutLog `
                -RedirectStandardError  $ErrLog

  "ExitCode: $LASTEXITCODE`n" | Tee-Object -FilePath $OutLog -Append | Out-Null
}

# === Gera (se não existir) a ferramenta de painel e roda uma vez ===
$Tool = Join-Path $Root 'tools\bt_show_last10.py'
$PanelTxt = Join-Path $LogsDir 'bt_last10.txt'

if (-not (Test-Path $Tool)) {
  New-Item -ItemType Directory -Force -Path (Split-Path $Tool) | Out-Null
@"
# -*- coding: utf-8 -*-
import os, sys, pandas as pd
from datetime import datetime
ROOT = r"$Root"
LOGS = os.path.join(ROOT, "logs")
CSV  = os.path.join(LOGS, "bt_resumo.csv")
OUT  = os.path.join(LOGS, "bt_last10.txt")

def _parse_date_any(s):
    for fmt in ("%d/%m/%Y","%Y-%m-%d"):
        try:
            return datetime.strptime(str(s).strip(), fmt).date()
        except:
            pass
    return None

if not os.path.exists(CSV):
    print("bt_resumo.csv nao encontrado em", CSV); sys.exit(0)

df = pd.read_csv(CSV, sep=";")
if df.empty:
    print("bt_resumo.csv vazio"); sys.exit(0)

df = df[df["Simulacao"].astype(str).str.upper().eq("BT")].copy()
if df.empty:
    print("Sem linhas BT no bt_resumo.csv"); sys.exit(0)

df["Data_dt"] = df["Data"].apply(_parse_date_any)
df = df.dropna(subset=["Data_dt"]).copy()
days = sorted(df["Data_dt"].unique())[-10:]
if not days:
    print("Sem dias para mostrar."); sys.exit(0)

df10 = df[df["Data_dt"].isin(days)].copy()
for col in ("Trades","Pontos","WinRate%","AvgTicks"):
    if col in df10.columns:
        df10[col] = pd.to_numeric(df10[col], errors="coerce")

buf = []
buf.append("====== ULTIMOS %d DIAS (por estrategia) ======" % len(days))
total_geral = 0.0

for d in days:
    dstr = d.strftime("%d/%m/%Y")
    g = df10[df10["Data_dt"].eq(d)].copy().sort_values(["Estrategia"])
    dia_pontos = pd.to_numeric(g.get("Pontos", 0), errors="coerce").fillna(0).sum()
    total_geral += float(dia_pontos)
    buf.append("")
    buf.append(f"** {dstr} **  (Pontos do dia: {dia_pontos:+.1f})")
    header = "Estrategia".ljust(26)+"Trades".rjust(8)+"Pontos".rjust(10)+"WinRate".rjust(10)+"AvgTicks".rjust(10)
    buf.append(header)
    for _,r in g.iterrows():
        est = str(r.get("Estrategia","-"))
        tr  = ("" if pd.isna(r.get("Trades")) else str(int(r["Trades"]))).rjust(8)
        pt  = ("" if pd.isna(r.get("Pontos")) else f"{float(r['Pontos']):+.1f}").rjust(10)
        wr  = ("" if pd.isna(r.get("WinRate%")) else f"{float(r['WinRate%']):.1f}%").rjust(10)
        av  = ("" if pd.isna(r.get("AvgTicks")) else f"{float(r['AvgTicks']):.1f}").rjust(10)
        buf.append(est.ljust(26)+tr+pt+wr+av)

rank = df10.groupby("Estrategia", dropna=False)["Pontos"].sum().sort_values(ascending=False)
buf.append("")
buf.append("====== RANKING por estrategia (10d) ======")
for est, pts in rank.items():
    buf.append(f"{est.ljust(26)} {pts:+.1f} pts")

buf.append("")
buf.append(f"====== TOTAL GERAL (10d): {total_geral:+.1f} pts ======")

text = "\n".join(buf)
os.makedirs(LOGS, exist_ok=True)
with open(OUT, "w", encoding="utf-8") as f:
    f.write(text+"\n")
print(text)
print("\n(Arquivo salvo em: " + OUT + ")")
"@ | Out-File -FilePath $Tool -Encoding utf8 -Force
}

# Roda o gerador do painel uma vez (stdout/stderr em log)
& "$PyExe" "$Tool" >> "$OutLog" 2>> "$ErrLog"

# Abre o arquivo de painel no Notepad (janela visível e permanece aberta)
if (Test-Path $PanelTxt) {
  Start-Process -WindowStyle Normal -FilePath "notepad.exe" -ArgumentList "$PanelTxt"
} else {
  Write-Host "Aviso: $PanelTxt não foi gerado."
  Start-Process -WindowStyle Normal -FilePath "notepad.exe"
}



