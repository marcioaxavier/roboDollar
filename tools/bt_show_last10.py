# -*- coding: utf-8 -*-
"""
bt_show_last10.py — painel textual (últimos 10 dias)

Agora lê de duas fontes:
  - logs/bt_resumo.csv              (simuladores antigos/geral)
  - logs/bt_fluxo_resumo.csv        (simulador_fluxograma)

Foco: estratégias do fluxograma (Simulacao == FLOW_CTX_V1),
com comparativo geral no final.

Saídas:
  - logs/bt_last10.txt
  - logs/bt_last10_fluxo.txt
"""

import os
import sys
from datetime import datetime
import pandas as pd

ROOT = r"C:\Projetos\RoboMiniDolar"
LOGS = os.path.join(ROOT, "logs")

CSV_RESUMO_GERAL = os.path.join(LOGS, "bt_resumo.csv")
CSV_RESUMO_FLUXO = os.path.join(LOGS, "bt_fluxo_resumo.csv")  # NOVO: fonte do simulador_fluxograma

OUT_MAIN  = os.path.join(LOGS, "bt_last10.txt")
OUT_FLUXO = os.path.join(LOGS, "bt_last10_fluxo.txt")

SEP = ";"
ENC = "utf-8"

BASE_COLS = ["Data","Estrategia","Simulacao","Trades","Pontos","WinRate%","AvgTicks"]

def _fmt_num(x, signed=False, dec=1):
    try:
        v = float(x)
    except:
        return x
    s = f"{v:.{dec}f}"
    if signed and not s.startswith("-"):
        s = "+" + s
    return s

def _coerce_df(df, default_sim="LEGACY"):
    if df is None or df.empty:
        return pd.DataFrame(columns=BASE_COLS + ["Data_dt","Trades_n","Pontos_n","WinRate_n","AvgTicks_n"])
    df = df.copy()
    for c in ["Data","Estrategia","Trades","Pontos","WinRate%","AvgTicks"]:
        if c not in df.columns:
            df[c] = ""
    if "Simulacao" not in df.columns:
        df["Simulacao"] = default_sim

    def _to_date(s):
        s = str(s).strip()
        if not s:
            return None
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                return datetime.strptime(s, fmt).date()
            except:
                pass
        return None

    def _to_float(s):
        if pd.isna(s): return 0.0
        ss = str(s).strip().replace(",", ".")
        try: return float(ss)
        except: return 0.0

    def _to_intlike(s):
        if pd.isna(s): return 0
        ss = str(s).strip().replace(",", ".")
        try: return int(float(ss))
        except: return 0

    df["Data_dt"]   = df["Data"].map(_to_date)
    df["Trades_n"]  = df["Trades"].map(_to_intlike)
    df["Pontos_n"]  = df["Pontos"].map(_to_float)
    df["WinRate_n"] = df["WinRate%"].map(_to_float)
    df["AvgTicks_n"]= df["AvgTicks"].map(_to_float)
    return df

def _read_csv_safe(path):
    if not os.path.exists(path):
        return None
    try:
        return pd.read_csv(path, sep=SEP, encoding=ENC, dtype=str)
    except Exception as e:
        print(f"[aviso] falha ao ler {os.path.basename(path)}: {e}")
        return None

def _table_day(df_day):
    header = "{:<28s} {:>7s} {:>7s} {:>7s} {:>8s}".format("Estrategia", "Trades", "Pontos", "WinRate", "AvgTicks")
    lines = [header]
    total = 0.0
    for _, r in df_day.sort_values(["Estrategia"]).iterrows():
        estr = str(r["Estrategia"])[:28]
        tr   = str(r["Trades_n"])
        pts  = _fmt_num(r["Pontos_n"], signed=True, dec=1)
        wr   = _fmt_num(r["WinRate_n"], signed=False, dec=1) + "%"
        at   = _fmt_num(r["AvgTicks_n"], signed=False, dec=1)
        line = "{:<28s} {:>7s} {:>7s} {:>7s} {:>8s}".format(estr, tr, pts, wr, at)
        lines.append(line)
        total += float(r["Pontos_n"])
    return lines, total

def _section_last10(df, title_prefix="ULTIMOS 10 DIAS"):
    out = []
    dias = sorted(df["Data_dt"].dropna().unique(), reverse=True)[:10]
    dias = list(sorted(dias))
    title = "====== {} (por estrategia) ======".format(title_prefix)
    out.append(title)
    if not dias:
        out.append("")
        out.append("Sem dias para mostrar.")
        return out, [], 0.0

    daily_totals = []
    for d in dias:
        df_day = df[df["Data_dt"] == d].copy()
        if df_day.empty:
            continue
        lines, day_sum = _table_day(df_day)
        out.append("")
        out.append("** {} **  (Pontos do dia: {})".format(d.strftime("%d/%m/%Y"), _fmt_num(day_sum, signed=True, dec=1)))
        out.extend(lines)
        daily_totals.append((d, day_sum))

    rank = df.groupby("Estrategia", as_index=False)["Pontos_n"].sum().sort_values("Pontos_n", ascending=False)
    out.append("")
    out.append("====== RANKING por estrategia (10d) ======")
    if rank.empty:
        out.append("(vazio)")
    else:
        for _, r in rank.iterrows():
            out.append("{:<28s} {:>7s}".format(str(r["Estrategia"])[:28], _fmt_num(r["Pontos_n"], signed=True, dec=1)))
    total_geral = float(df["Pontos_n"].sum()) if not df.empty else 0.0
    out.append("")
    out.append("====== TOTAL GERAL (10d): {} ======".format(_fmt_num(total_geral, signed=True, dec=1)))
    return out, daily_totals, total_geral

def main():
    # Lê fontes
    df_geral_raw = _read_csv_safe(CSV_RESUMO_GERAL)
    df_fluxo_raw = _read_csv_safe(CSV_RESUMO_FLUXO)

    df_geral = _coerce_df(df_geral_raw, default_sim="LEGACY")
    df_fluxo = _coerce_df(df_fluxo_raw, default_sim="FLOW_CTX_V1")

    # Se a fonte do fluxo não tiver Simulacao corretamente, força:
    if not df_fluxo.empty:
        df_fluxo["Simulacao"] = "FLOW_CTX_V1"

    # Junta para comparativo geral (sem duplicar linhas idênticas)
    # Damos prioridade a colunas coerçadas
    df_all = pd.concat([df_geral, df_fluxo], ignore_index=True)

    out_lines = []
    out_lines.append("")
    out_lines.append("====== PAINEL — FLUXOGRAMA (FLOW_CTX_V1) ======")
    out_lines.append("")

    fluxo = df_all[df_all["Simulacao"].astype(str).str.upper().eq("FLOW_CTX_V1")].copy()
    if fluxo.empty:
        out_lines.append("(Sem linhas FLOW_CTX_V1 ainda. Rode o simulador_fluxograma.)")
    else:
        sec, _, _ = _section_last10(fluxo, title_prefix="ULTIMOS 10 DIAS (FLOW_CTX_V1)")
        out_lines.extend(sec)

    out_lines.append("")
    out_lines.append("====== COMPARATIVO GERAL (todas simulacoes) ======")
    sec_all, _, _ = _section_last10(df_all, title_prefix="ULTIMOS 10 DIAS (GERAL)")
    out_lines.extend(sec_all)

    text = "\n".join(out_lines)
    print(text)
    for p in (OUT_MAIN, OUT_FLUXO):
        try:
            with open(p, "w", encoding=ENC) as f:
                f.write(text + "\n")
        except Exception as e:
            print(f"[aviso] falha ao salvar {p}: {e}")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("ERRO no bt_show_last10.py:", repr(e))
        import traceback; traceback.print_exc()
        sys.exit(1)

