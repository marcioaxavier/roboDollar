# -*- coding: utf-8 -*-
"""
fix_bt_logs.py — saneia CSVs de backtest para evitar ParserError no simulador.

Ajusta:
  - logs/bt_trades.csv     → garante colunas padrão (inclui 'Simulacao') e corrige linhas tortas
  - logs/bt_resumo.csv     → idem; se faltar 'Data' e/ou 'Simulacao', acrescenta e marca como BT

Não altera o restante do projeto.
"""

import os, csv, sys
from datetime import datetime

ROOT     = r"C:\Projetos\RoboMiniDolar"
LOGS_DIR = os.path.join(ROOT, "logs")

TRADES_CSV = os.path.join(LOGS_DIR, "bt_trades.csv")
RESUMO_CSV = os.path.join(LOGS_DIR, "bt_resumo.csv")

ENC = "utf-8"
SEP = ";"

# Colunas-padrão que o simulador espera
TRADES_COLS = [
    "Data","Estrategia","Simulacao","Trade","Entrada_hora","Preco_entrada","Side",
    "Stop_ticks","Take_ticks","Saida_hora","Preco_saida","Exit_reason","Ticks","Pontos"
]
RESUMO_COLS = ["Data","Estrategia","Simulacao","Trades","Pontos","WinRate%","AvgTicks"]

def _read_raw_csv(path):
    rows = []
    if not os.path.exists(path):
        return rows, []
    with open(path, "r", encoding=ENC, newline="") as f:
        # leitura tolerante: não usa csv.DictReader para aguentar linhas com colunas a mais/menos
        reader = csv.reader(f, delimiter=SEP)
        for i, row in enumerate(reader):
            if i == 0:
                header = row
                continue
            rows.append(row)
    return rows, header if 'header' in locals() else []

def _write_csv(path, header, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding=ENC, newline="") as f:
        writer = csv.writer(f, delimiter=SEP)
        writer.writerow(header)
        writer.writerows(rows)

def _coerce_row_to_cols(row, target_cols, fallback_values=None):
    """
    Ajusta uma linha arbitrária (lista) para o número de colunas em target_cols.
    - Trunca se vierem colunas demais
    - Preenche faltantes com fallback_values (ou string vazia)
    """
    out = list(row[:len(target_cols)])
    if len(out) < len(target_cols):
        for c in target_cols[len(out):]:
            v = ""
            if fallback_values and c in fallback_values:
                v = fallback_values[c]
            out.append(v)
    return out

def _sanitize_trades():
    if not os.path.exists(TRADES_CSV):
        print(f"[bt_trades] arquivo não existe, nada a fazer ({TRADES_CSV})")
        return

    raw_rows, raw_header = _read_raw_csv(TRADES_CSV)
    if not raw_rows and not raw_header:
        print(f"[bt_trades] vazio. Vou criar com header padrão.")
        _write_csv(TRADES_CSV, TRADES_COLS, [])
        return

    # Detectar se falta 'Simulacao' na origem antiga
    # Exemplos antigos: ["Data","Estrategia","Trade",...,"Pontos"] (13 colunas)
    # Queremos 14 colunas, com "Simulacao" na posição 2 (índice 2)
    fixed_rows = []

    # Tentar descobrir o índice onde inserir "Simulacao" se faltou
    has_sim = ("Simulacao" in raw_header) if raw_header else False

    if not has_sim and raw_header:
        # Inserir "Simulacao" depois de "Estrategia"
        try:
            idx = raw_header.index("Estrategia") + 1
        except ValueError:
            idx = 2  # fallback
        new_header = list(raw_header)
        new_header.insert(idx, "Simulacao")
        raw_header = new_header

        for r in raw_rows:
            rr = list(r)
            if len(rr) <= idx:
                rr = rr + [""]*(idx - len(rr) + 1)
            rr.insert(idx, "BT")  # marca como backtest
            fixed_rows.append(rr)
    else:
        fixed_rows = raw_rows

    # Agora mapeia por posição para TRADES_COLS (truncando ou preenchendo)
    coerced = []
    for r in fixed_rows:
        row = _coerce_row_to_cols(r, TRADES_COLS, {"Simulacao": "BT"})
        coerced.append(row)

    _write_csv(TRADES_CSV, TRADES_COLS, coerced)
    print(f"[bt_trades] saneado OK ({len(coerced)} linhas).")

def _sanitize_resumo():
    if not os.path.exists(RESUMO_CSV):
        print(f"[bt_resumo] arquivo não existe, nada a fazer ({RESUMO_CSV})")
        return

    raw_rows, raw_header = _read_raw_csv(RESUMO_CSV)
    if not raw_rows and not raw_header:
        print(f"[bt_resumo] vazio. Vou criar com header padrão.")
        _write_csv(RESUMO_CSV, RESUMO_COLS, [])
        return

    hdr = list(raw_header) if raw_header else []
    # Garante presença de Data e Simulacao
    if "Data" not in hdr:
        hdr = ["Data"] + hdr
        for i in range(len(raw_rows)):
            # tenta inferir data; se não der, usa vazio
            raw_rows[i] = [""] + list(raw_rows[i])

    if "Simulacao" not in hdr:
        # insere Simulacao depois de "Estrategia" se existir
        try:
            eidx = hdr.index("Estrategia") + 1
        except ValueError:
            eidx = 2 if len(hdr) >= 2 else len(hdr)
        hdr.insert(eidx, "Simulacao")
        for i in range(len(raw_rows)):
            r = list(raw_rows[i])
            if len(r) <= eidx:
                r = r + [""]*(eidx - len(r) + 1)
            r.insert(eidx, "BT")
            raw_rows[i] = r

    # Coerção final para RESUMO_COLS
    coerced = []
    for r in raw_rows:
        row = _coerce_row_to_cols(r, RESUMO_COLS, {"Simulacao": "BT"})
        coerced.append(row)

    _write_csv(RESUMO_CSV, RESUMO_COLS, coerced)
    print(f"[bt_resumo] saneado OK ({len(coerced)} linhas).")

def main():
    print("== Saneando CSVs de backtest ==")
    if not os.path.isdir(LOGS_DIR):
        print(f"Logs não encontrados: {LOGS_DIR}")
        return
    _sanitize_trades()
    _sanitize_resumo()
    print("Pronto. Agora rode novamente o script de 10 dias.")

if __name__ == "__main__":
    main()
