# -*- coding: utf-8 -*-
"""
fix_fluxo_dupes.py — limpa duplicatas do FLOW_CTX_V1 e tolera CSV "torto".

Faz:
- Lê bt_fluxo_resumo.csv e bt_fluxo_trades.csv com parser tolerante a linhas
  com colunas a mais/menos (usa csv.reader).
- Garante cabeçalhos padronizados e preenche 'Simulacao' com FLOW_CTX_V1 quando faltar.
- Mantém apenas a ÚLTIMA linha por (Data,Estrategia,Simulacao) no resumo.
- Filtra trades para manter somente datas presentes no resumo.

Depois rode o painel (bt_show_last10.py).
"""

import os, csv
from datetime import datetime
import pandas as pd

ROOT = r"C:\Projetos\RoboMiniDolar"
LOGS = os.path.join(ROOT, "logs")
ENC  = "utf-8"
SEP  = ";"

RES = os.path.join(LOGS, "bt_fluxo_resumo.csv")
TRD = os.path.join(LOGS, "bt_fluxo_trades.csv")

EST = "FLOW_CTX_V1"
SIM = "FLOW_CTX_V1"

RES_COLS = ["Data","Estrategia","Simulacao","Trades","Pontos","WinRate%","AvgTicks"]
TRD_COLS = ["Data","Estrategia","Simulacao","Trade","Entrada_hora","Preco_entrada","Side",
            "Stop_ticks","Take_ticks","Saida_hora","Preco_saida","Exit_reason","Ticks","Pontos"]

def _read_loose_csv(path):
    """Lê CSV com ; tolerando linhas com número errado de colunas.
       Retorna (header:list[str], rows:list[list[str]]) ou ([],[]) se vazio/ausente."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return [], []
    rows = []
    header = []
    with open(path, "r", encoding=ENC, newline="") as f:
        rdr = csv.reader(f, delimiter=SEP)
        for i, row in enumerate(rdr):
            if i == 0:
                header = row
            else:
                # remove espaços e \ufeff se houver
                row = [c.strip().replace("\ufeff", "") for c in row]
                # ignora linhas vazias
                if not any(cell for cell in row):
                    continue
                rows.append(row)
    return header, rows

def _coerce_table(header, rows, wanted_cols, defaults=None):
    """
    Ajusta tabela qualquer (header+rows) para o conjunto wanted_cols.
    - Mapeia por nome quando possível; se faltar coluna, usa default ou vazio;
    - Se vier coluna extra, ignora.
    """
    defaults = defaults or {}
    name_to_idx = {h: i for i, h in enumerate(header)}

    fixed = []
    for r in rows:
        out = []
        for col in wanted_cols:
            if col in name_to_idx and name_to_idx[col] < len(r):
                out.append(r[name_to_idx[col]])
            else:
                out.append(defaults.get(col, ""))
        fixed.append(out)
    return wanted_cols[:], fixed

def _normalize_date_str(s):
    """Converte para YYYY-MM-DD, aceita 'YYYY-MM-DD' ou 'DD/MM/YYYY'."""
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            d = datetime.strptime(s, fmt).date()
            return d.strftime("%Y-%m-%d")
        except Exception:
            pass
    return ""  # não consegui interpretar

def _write_csv(path, header, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding=ENC, newline="") as f:
        w = csv.writer(f, delimiter=SEP)
        w.writerow(header)
        for r in rows:
            w.writerow(r)

def main():
    # === RESUMO ===
    h_res, rows_res = _read_loose_csv(RES)
    if not rows_res and not h_res:
        print("bt_fluxo_resumo.csv vazio/ausente — nada a fazer.")
    else:
        # injeta colunas ausentes por nome
        if "Estrategia" not in h_res:
            h_res = ["Estrategia"] + h_res
            rows_res = [[EST] + r for r in rows_res]
        if "Data" not in h_res:
            h_res = ["Data"] + h_res
            rows_res = [[""] + r for r in rows_res]
        if "Simulacao" not in h_res:
            # insere Simulacao após Estrategia se houver
            try:
                idx = h_res.index("Estrategia") + 1
            except ValueError:
                idx = 2 if len(h_res) >= 2 else len(h_res)
            h_res = h_res[:idx] + ["Simulacao"] + h_res[idx:]
            rows_tmp = []
            for r in rows_res:
                rr = list(r)
                if len(rr) < len(h_res) - 1:  # espaço para inserir
                    rr += [""] * (len(h_res) - 1 - len(rr))
                rr.insert(idx, SIM)
                rows_tmp.append(rr)
            rows_res = rows_tmp

        # Coerção final para RES_COLS
        h_res, rows_res = _coerce_table(h_res, rows_res, RES_COLS, {"Estrategia": EST, "Simulacao": SIM})

        # Pandas para dedupe/ordenar
        df_res = pd.DataFrame(rows_res, columns=h_res)
        df_res["Data"] = df_res["Data"].map(_normalize_date_str)
        df_res["Estrategia"] = df_res["Estrategia"].replace("", EST)
        df_res["Simulacao"]  = df_res["Simulacao"].replace("", SIM)

        # Mantém apenas FLOW_CTX_V1
        df_res = df_res[df_res["Estrategia"] == EST].copy()

        # Deduplica (Data,Estrategia,Simulacao) mantendo a ÚLTIMA ocorrência (geralmente a boa)
        df_res = df_res.drop_duplicates(subset=["Data","Estrategia","Simulacao"], keep="last")
        df_res = df_res.sort_values("Data")

        _write_csv(RES, RES_COLS, df_res[RES_COLS].values.tolist())
        print(f"[OK] bt_fluxo_resumo.csv limpo: {len(df_res)} linhas.")

    # === TRADES ===
    h_trd, rows_trd = _read_loose_csv(TRD)
    if not rows_trd and not h_trd:
        print("bt_fluxo_trades.csv vazio/ausente — nada a fazer.")
        return

    # Garante colunas mínimas
    if "Estrategia" not in h_trd:
        h_trd = ["Estrategia"] + h_trd
        rows_trd = [[EST] + r for r in rows_trd]
    if "Data" not in h_trd:
        h_trd = ["Data"] + h_trd
        rows_trd = [[""] + r for r in rows_trd]
    if "Simulacao" not in h_trd:
        try:
            idx = h_trd.index("Estrategia") + 1
        except ValueError:
            idx = 2 if len(h_trd) >= 2 else len(h_trd)
        h_trd = h_trd[:idx] + ["Simulacao"] + h_trd[idx:]
        rows_tmp = []
        for r in rows_trd:
            rr = list(r)
            if len(rr) < len(h_trd) - 1:
                rr += [""] * (len(h_trd) - 1 - len(rr))
            rr.insert(idx, SIM)
            rows_tmp.append(rr)
        rows_trd = rows_tmp

    # Coerção final para TRD_COLS
    h_trd, rows_trd = _coerce_table(h_trd, rows_trd, TRD_COLS, {"Estrategia": EST, "Simulacao": SIM})

    df_trd = pd.DataFrame(rows_trd, columns=h_trd)
    df_trd["Data"] = df_trd["Data"].map(_normalize_date_str)
    df_trd["Estrategia"] = df_trd["Estrategia"].replace("", EST)
    df_trd["Simulacao"]  = df_trd["Simulacao"].replace("", SIM)

    # Se limpamos o resumo acima, restrinja trades às datas que ficaram lá
    if os.path.exists(RES) and os.path.getsize(RES) > 0:
        df_res_ok = pd.read_csv(RES, sep=SEP, encoding=ENC)
        keep_dates = set(df_res_ok["Data"].astype(str).unique())
        df_trd = df_trd[(df_trd["Estrategia"]==EST) & (df_trd["Simulacao"]==SIM) & (df_trd["Data"].isin(keep_dates))]

    df_trd = df_trd.sort_values(["Data","Entrada_hora"])
    _write_csv(TRD, TRD_COLS, df_trd[TRD_COLS].values.tolist())
    print(f"[OK] bt_fluxo_trades.csv limpo: {len(df_trd)} linhas.")

if __name__ == "__main__":
    main()
