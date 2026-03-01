# -*- coding: utf-8 -*-
"""
diag_bt_sources.py — diagnóstico dos arquivos de backtest
Mostra o que existe em:
  logs\bt_resumo.csv
  logs\bt_daily_history.csv
  logs\bt_trades.csv
e explica por que o painel dos "últimos 10 dias" pode estar vazio.
"""

import os, csv, sys
from datetime import datetime
from collections import Counter, defaultdict

ROOT = r"C:\Projetos\RoboMiniDolar"
LOGS = os.path.join(ROOT, "logs")
P_RESUMO = os.path.join(LOGS, "bt_resumo.csv")
P_DAILYH = os.path.join(LOGS, "bt_daily_history.csv")
P_TRADES = os.path.join(LOGS, "bt_trades.csv")

def parse_date_any(s):
    if not s: return None
    t = str(s).strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt).date()
        except Exception:
            pass
    return None

def to_float(x):
    try: return float(str(x).replace(",", "."))
    except: return None

def head_tail(path, n=3):
    # devolve primeiras e últimas N linhas (conteúdo bruto)
    try:
        with open(path, "r", encoding="utf-8") as f:
            rows = f.read().splitlines()
        if not rows: return [], []
        if len(rows) <= 1:
            return rows[:n], rows[-n:]
        return rows[:n], rows[-n:]
    except Exception:
        return [], []

def scan_resumo(path):
    info = {"exists": os.path.exists(path), "rows": 0, "has_date": False,
            "has_sim": False, "bt_rows": 0, "days": set(), "cols": []}
    if not info["exists"]: return info
    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            rd = csv.DictReader(f, delimiter=";")
            info["cols"] = rd.fieldnames or []
            info["has_date"] = "Data" in (info["cols"] or [])
            info["has_sim"]  = "Simulacao" in (info["cols"] or [])
            for row in rd:
                info["rows"] += 1
                simok = True
                if info["has_sim"]:
                    simok = str(row.get("Simulacao","")).strip().upper() == "BT"
                if simok:
                    info["bt_rows"] += 1
                    d = parse_date_any(row.get("Data") if info["has_date"] else None)
                    if d: info["days"].add(d)
    except Exception as e:
        info["error"] = repr(e)
    return info

def scan_dailyh(path):
    info = {"exists": os.path.exists(path), "rows": 0, "bt_rows": 0,
            "days": set(), "cols": []}
    if not info["exists"]: return info
    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            rd = csv.DictReader(f, delimiter=";")
            info["cols"] = rd.fieldnames or []
            for row in rd:
                info["rows"] += 1
                sim = str(row.get("Simulacao","")).strip().upper()
                if sim == "BT":
                    info["bt_rows"] += 1
                    d = parse_date_any(row.get("Data"))
                    if d: info["days"].add(d)
    except Exception as e:
        info["error"] = repr(e)
    return info

def scan_trades(path):
    info = {"exists": os.path.exists(path), "rows": 0, "bt_rows": 0,
            "days": set(), "sim_vals": Counter(), "cols": []}
    if not info["exists"]: return info
    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            rd = csv.DictReader(f, delimiter=";")
            info["cols"] = rd.fieldnames or []
            for row in rd:
                info["rows"] += 1
                sim = str(row.get("Simulacao","")).strip().upper()
                info["sim_vals"][sim] += 1
                if sim == "BT":
                    info["bt_rows"] += 1
                    d = parse_date_any(row.get("Data"))
                    if d: info["days"].add(d)
    except Exception as e:
        info["error"] = repr(e)
    return info

def main():
    print("== DIAGNÓSTICO DOS ARQUIVOS BT ==")
    print("Pasta logs:", LOGS)
    print()

    # Resumo
    r = scan_resumo(P_RESUMO)
    print("[bt_resumo.csv]")
    print("  existe:", r["exists"])
    if r.get("error"): print("  erro:", r["error"])
    if r["exists"]:
        print("  colunas:", r.get("cols"))
        print("  linhas totais:", r["rows"], "| com Simulacao=BT:", r["bt_rows"])
        print("  possui coluna Data?:", r["has_date"], " / Simulacao?:", r["has_sim"])
        print("  dias únicos (BT):", sorted(list(r["days"]))[-10:])
        h, t = head_tail(P_RESUMO)
        if h: print("  HEAD:", *h, sep="\n    ")
        if t: print("  TAIL:", *t, sep="\n    ")
    print()

    # Daily history
    d = scan_dailyh(P_DAILYH)
    print("[bt_daily_history.csv]")
    print("  existe:", d["exists"])
    if d.get("error"): print("  erro:", d["error"])
    if d["exists"]:
        print("  colunas:", d.get("cols"))
        print("  linhas totais:", d["rows"], "| com Simulacao=BT:", d["bt_rows"])
        print("  dias únicos (BT):", sorted(list(d["days"]))[-10:])
        h, t = head_tail(P_DAILYH)
        if h: print("  HEAD:", *h, sep="\n    ")
        if t: print("  TAIL:", *t, sep="\n    ")
    print()

    # Trades
    t = scan_trades(P_TRADES)
    print("[bt_trades.csv]")
    print("  existe:", t["exists"])
    if t["exists"]:
        print("  colunas:", t.get("cols"))
        print("  linhas totais:", t["rows"], "| Simulacao buckets:", dict(t["sim_vals"]))
        print("  linhas BT:", t["bt_rows"])
        print("  dias únicos (BT):", sorted(list(t["days"]))[-10:])
        h, tail = head_tail(P_TRADES)
        if h: print("  HEAD:", *h, sep="\n    ")
        if tail: print("  TAIL:", *tail, sep="\n    ")

    # Conclusão rápida
    print("\n== CONCLUSÃO ==")
    reasons = []
    if not r["exists"] and not d["exists"] and not t["exists"]:
        reasons.append("- Nenhum dos arquivos padrão existe (bt_resumo/daily_history/bt_trades). Rode o simulador com --date.")
    if t["exists"] and t["bt_rows"] == 0:
        reasons.append("- bt_trades.csv existe, mas não há linhas com Simulacao=BT (só REAL?). Rode o simulador.")
    if r["exists"] and r["bt_rows"] == 0 and not r["has_date"]:
        reasons.append("- bt_resumo.csv tem colunas sem 'Data'/'Simulacao', impossibilitando agrupar por dia (o painel já tenta fallback).")
    if (t["exists"] and t["bt_rows"] > 0) or (d["exists"] and d["bt_rows"] > 0) or (r["exists"] and r["bt_rows"] > 0):
        reasons.append("- Há dados BT disponíveis; se o painel segue vazio, o problema é mapeamento de datas/colunas (me envie a saída acima).")
    if not reasons:
        reasons.append("- Preciso da saída acima para orientar o próximo passo.")
    print("\n".join(reasons))
    return 0

if __name__ == "__main__":
    sys.exit(main())
