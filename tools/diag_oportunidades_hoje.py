
# -*- coding: utf-8 -*-
r"""
diag_oportunidades_hoje.py — Diagnóstico de oportunidades vs. entradas (dia único)

v2 — robusto (ROOT e ROOT\logs), com fallbacks e relatório de fontes usadas
- Procura arquivos em **ROOT\logs** e **ROOT** (ambos).
- Trades: rt_multi_trades.csv, rt_trades.csv, rt_trades_ext.csv, bt_fluxo_trades.csv,
  + qualquer "rt_*trades*.csv".
- Executor: exec_queue.csv, executor_superdom.(csv|log|txt) e similares (globs).
- Se não houver CSV de trades do dia, **usa o executor** (BUY(F1)/SELL(F4)).
- Filtro por **--date YYYY-MM-DD** (opcional). Se omitido, tenta inferir data.
- Gera: report_oportunidades.md, diag_summary.csv, diag_blocks_by_gate.csv,
        diag_blocks_timeline.csv, funnel.png, blocks_over_time.png

Uso:
  python diag_oportunidades_hoje.py --root "C:\Projetos\RoboMiniDolar" --date 2025-10-30
"""
import argparse, os, re, sys, math, glob
import pandas as pd
import numpy as np
from pathlib import Path
from datetime import datetime, date, timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# ---------------------------- utilidades ----------------------------

def _dirs_to_search(root: Path):
    logs = root / "logs"
    dirs = []
    if logs.exists(): dirs.append(logs)
    dirs.append(root)
    return dirs, logs if logs.exists() else root

def _read_csv_flexible(path: Path, **kwargs):
    if not path.exists(): return None
    for sep in [",",";","\t","|"]:
        try:
            df = pd.read_csv(path, sep=sep, engine="python", **kwargs)
            if df.shape[1] == 1 and any(ch in df.columns[0] for ch in [",",";","\t","|"]):
                continue
            return df
        except Exception:
            continue
    if path.suffix.lower() in (".xlsx",".xls"):
        try: return pd.read_excel(path, **kwargs)
        except Exception: return None
    if path.suffix.lower() in (".log",".txt"):
        try:
            # tenta CSV-like; se não der, retorna None (não parseado)
            return pd.read_csv(path, sep=None, engine="python", names=["line"], header=None)
        except Exception:
            return None
    return None

def _read_text_gate_trace(path: Path):
    rows = []
    if not path.exists(): return None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for ln in f:
                ln = ln.strip()
                if not ln or "gate=" not in ln or "ok=" not in ln: continue
                d = {"raw": ln}
                m_ts = re.search(r'(\d{2}:\d{2}:\d{2})', ln)
                d["ts"] = m_ts.group(1) if m_ts else None
                for key in ["gate","ok","side"]:
                    m = re.search(rf'{key}=([^\s]+)', ln)
                    if m: d[key] = m.group(1)
                rows.append(d)
        if not rows: return None
        df = pd.DataFrame(rows)
        today = date.today().strftime("%Y-%m-%d")
        if "ts" in df.columns and df["ts"].notna().any():
            df["ts"] = pd.to_datetime(today+" "+df["ts"].fillna("00:00:00"), errors="coerce")
        return df
    except Exception:
        return None

def _coerce_time_columns(df):
    if df is None or df.empty: return df
    for c in df.columns:
        if re.search(r"(ts|time|hora|entrada|saida|timestamp|date)", c, re.I):
            try: df[c] = pd.to_datetime(df[c])
            except Exception:
                try: df[c] = pd.to_datetime(df[c].astype(str).str.slice(0,8), format="%H:%M:%S")
                except Exception: pass
    return df

def _filter_date_df(df, target_date):
    if df is None or df.empty or target_date is None: return df
    dt_target = pd.to_datetime(target_date).date()
    mask_any = None
    for col in df.columns:
        if np.issubdtype(df[col].dtype, np.datetime64):
            m = df[col].dt.date == dt_target
            mask_any = m if mask_any is None else (mask_any | m)
    if mask_any is not None:
        return df[mask_any]
    # tenta Data+Hora
    cols = [c.lower() for c in df.columns]
    if "data" in cols and "hora" in cols:
        try:
            dcol = df.columns[cols.index("data")]
            hcol = df.columns[cols.index("hora")]
            dt = pd.to_datetime((df[dcol].astype(str)+" "+df[hcol].astype(str)).str.strip(), errors="coerce")
            m = dt.dt.date == dt_target
            return df[m]
        except Exception: pass
    return df  # não conseguiu filtrar -> retorna inteiro (melhor que 0)

def _infer_trading_date_from(df_list):
    cands = []
    for df in df_list:
        if df is None or df.empty: continue
        for col in df.columns:
            if np.issubdtype(df[col].dtype, np.datetime64):
                s = df[col].dropna()
                if not s.empty:
                    try: cands.append(s.dt.date.mode().values[0])
                    except Exception: pass
    return max(cands) if cands else None

# ---------------------------- busca de arquivos ----------------------------

def _find_first(dirs, patterns):
    for d in dirs:
        for pat in patterns:
            for p in sorted(d.glob(pat)):
                if p.exists():
                    return p
    return None

def _find_all(dirs, patterns):
    found = []
    for d in dirs:
        for pat in patterns:
            for p in sorted(d.glob(pat)):
                if p.exists():
                    found.append(p)
    # remover duplicados mantendo ordem
    seen=set(); uniq=[]
    for p in found:
        if str(p) not in seen:
            uniq.append(p); seen.add(str(p))
    return uniq

# ---------------------------- carregamento ----------------------------

def load_all(root: Path, target_date: str|None):
    search_dirs, logs_dir = _dirs_to_search(root)

    # GATE
    gate = _find_first(search_dirs, ["gate_trace.csv","gate_trace.txt"])
    df_gate = _read_csv_flexible(gate) if gate and gate.suffix.lower()==".csv" else _read_text_gate_trace(gate) if gate else None

    # NOENTRY
    noentry = _find_first(search_dirs, ["rt_multi_noentry.csv"])
    df_noentry = _read_csv_flexible(noentry) if noentry else None

    # TRADES (tenta várias)
    trade_files = _find_all(search_dirs, [
        "rt_multi_trades.csv","rt_trades.csv","rt_trades_ext.csv","bt_fluxo_trades.csv",
        "rt_*trades*.csv"
    ])
    df_trades = None
    trades_used = None
    for f in trade_files:
        df = _read_csv_flexible(f)
        if df is not None and not df.empty:
            df_trades = df; trades_used = f; break

    # STATUS/BANDIT
    status = _find_first(search_dirs, ["rt_status.csv"])
    df_status = _read_csv_flexible(status) if status else None
    bandit = _find_first(search_dirs, ["bandit_metrics.csv"])
    df_bandit = _read_csv_flexible(bandit) if bandit else None

    # EXECUTOR (tenta várias no ROOT e logs)
    exec_files = _find_all(search_dirs, [
        "exec_queue.csv",
        "executor_superdom.csv","executor_superdom.log","executor_superdom.txt",
        "exec*superdom*.csv","exec*superdom*.log","exec*superdom*.txt",
        "executor_*.csv","executor_*.log"
    ])
    df_exec = None; exec_used = None
    for f in exec_files:
        df = _read_csv_flexible(f)
        if df is not None and not df.empty:
            df_exec = df; exec_used = f; break

    # Coerção tempo
    for name,df in [("gate",df_gate),("noentry",df_noentry),("trades",df_trades),
                    ("status",df_status),("bandit",df_bandit),("exec",df_exec)]:
        _coerce_time_columns(df)

    # Data alvo
    if target_date is None:
        inferred = _infer_trading_date_from([df_gate, df_trades, df_status, df_exec])
        target_date = inferred.isoformat() if inferred else None

    # Filtro por data (quando possível)
    df_gate_f   = _filter_date_df(df_gate, target_date)
    df_noentry_f= _filter_date_df(df_noentry, target_date)
    df_trades_f = _filter_date_df(df_trades, target_date)
    df_status_f = _filter_date_df(df_status, target_date)
    df_exec_f   = _filter_date_df(df_exec, target_date)

    meta = {
        "logs_dir": logs_dir,
        "date": target_date,
        "trades_used": str(trades_used) if trades_used else "(nenhum)",
        "exec_used": str(exec_used) if exec_used else "(nenhum)",
        "gate_used": str(gate) if gate else "(nenhum)"
    }

    return {
        "meta": meta,
        "gate": df_gate_f,
        "noentry": df_noentry_f,
        "trades": df_trades_f,
        "status": df_status_f,
        "exec": df_exec_f,
        "bandit": df_bandit
    }

# ---------------------------- análise/sumário ----------------------------

def summarize(payload: dict):
    meta    = payload["meta"]
    out_dir = meta["logs_dir"]
    d       = meta["date"]
    gate    = payload["gate"]
    trades  = payload["trades"]
    exec_df = payload["exec"]
    status  = payload["status"]

    # ---------- Bloqueios por gate ----------
    total_cand = passed = np.nan
    blocks_by_gate = None
    if gate is not None and not gate.empty:
        g = gate.copy()
        g.columns = [c.lower() for c in g.columns]
        gate_col = next((c for c in g.columns if c in ("gate","gatename")), None)
        ok_col   = next((c for c in g.columns if c in ("ok","pass","approved")), None)
        if ok_col:
            g["ok_bin"] = pd.to_numeric(g[ok_col], errors="coerce")
            # Normaliza strings
            g.loc[g["ok_bin"].isna() & g[ok_col].astype(str).str.match(r"(?i)true|ok|1"), "ok_bin"] = 1
            g.loc[g["ok_bin"].isna() & g[ok_col].astype(str).str.match(r"(?i)false|nok|0"), "ok_bin"] = 0
            g["ok_bin"] = pd.to_numeric(g["ok_bin"], errors="coerce").fillna(0).astype(int)

        if gate_col and ok_col:
            blocks_by_gate = g.groupby([gate_col,"ok_bin"]).size().unstack(fill_value=0)
            if 0 not in blocks_by_gate.columns: blocks_by_gate[0]=0
            if 1 not in blocks_by_gate.columns: blocks_by_gate[1]=0
            blocks_by_gate = blocks_by_gate.rename(columns={0:"NOK",1:"OK"})
            blocks_by_gate = blocks_by_gate.sort_values(by=["NOK","OK"], ascending=False)
            blocks_by_gate.to_csv(out_dir / "diag_blocks_by_gate.csv", encoding="utf-8")

            cand = g[g[gate_col].astype(str).str.contains("gate_block|pivo_antigo", case=False, regex=True)]
            total_cand = len(cand)
            passed     = cand[cand["ok_bin"]==1].shape[0]

        # timeline
        ts_col = next((c for c in g.columns if re.search(r"(ts|time|hora)", c)), None)
        if ts_col:
            g["minute"] = pd.to_datetime(g[ts_col]).dt.floor("min")
            tl = g.groupby(["minute", gate_col, ok_col]).size().reset_index(name="n")
            timeline = tl.pivot_table(index="minute", columns=[gate_col, ok_col], values="n", fill_value=0)
            timeline.to_csv(out_dir / "diag_blocks_timeline.csv", encoding="utf-8")
            nok_cols = [c for c in timeline.columns if (isinstance(c, tuple) and str(c[1]) in ("0","False","false"))]
            if nok_cols:
                nok_series = timeline[nok_cols].sum(axis=1)
                plt.figure(); nok_series.plot(kind="line")
                plt.title("Bloqueios por minuto (NOK)"); plt.xlabel("Hora"); plt.ylabel("Qtd bloqueios")
                plt.tight_layout(); plt.savefig(out_dir / "blocks_over_time.png"); plt.close()

    # ---------- Trades executados ----------
    n_trades_csv = int(trades.shape[0]) if (trades is not None and not trades.empty) else 0

    # Fallback via executor
    n_trades_exec = 0
    if (n_trades_csv == 0) and exec_df is not None and not exec_df.empty:
        df = exec_df.copy()
        # tenta 'action'|"acao"|"mensagem"|"line"|qualquer que contenha Executando:
        msg_col = next((c for c in df.columns if df[c].astype(str).str.contains("Executando:", na=False).any()), None)
        if msg_col is None:
            msg_col = next((c for c in df.columns if re.search(r"(action|acao|mensagem|msg|line)", c, re.I)), None)
        if msg_col is None:
            df["__line__"] = df.astype(str).agg(" ".join, axis=1); msg_col="__line__"
        s = df[msg_col].astype(str)
        n_trades_exec = int(
            s.str.contains(r"BUY.*F1", flags=re.I, regex=True).sum() +
            s.str.contains(r"SELL.*F4", flags=re.I, regex=True).sum() +
            s.str.fullmatch(r"BUY|SELL", case=False).sum()
        )

    # ---------- Funil ----------
    n_trades = n_trades_csv if n_trades_csv>0 else n_trades_exec
    df_funnel = pd.DataFrame({
        "stage": ["Candidatos","Aprovados pelos gates","Trades executados"],
        "count": [int(total_cand) if not pd.isna(total_cand) else np.nan,
                  int(passed) if not pd.isna(passed) else np.nan,
                  n_trades]
    })
    df_funnel.to_csv(out_dir / "diag_summary.csv", index=False, encoding="utf-8")

    # gráfico funil
    try:
        plt.figure(); plt.bar(df_funnel["stage"], df_funnel["count"])
        plt.title("Funil: candidatos → gates → trades"); plt.ylabel("Contagem")
        plt.tight_layout(); plt.savefig(out_dir / "funnel.png"); plt.close()
    except Exception: pass

    # ---------- Dicas rápidas ----------
    tips = []
    if blocks_by_gate is not None and not blocks_by_gate.empty:
        def pass_rate(idx):
            if idx in blocks_by_gate.index:
                row = blocks_by_gate.loc[idx]; tot = row["NOK"]+row["OK"]
                return (row["OK"]/tot) if tot>0 else None
            return None
        rr_pass = pass_rate("gate_rr_guard") or pass_rate("RR_GUARD")
        mom_pass= pass_rate("gate_momentum") or pass_rate("MOMENTUM_GATE")
        if rr_pass is not None and rr_pass < 0.25:
            tips.append("Muitos bloqueios no RR-Guard → reduza RR_min por regime (ex.: 1.2 trend / 1.5 neutro) ou aumente 'room'.")
        if mom_pass is not None and mom_pass < 0.35:
            tips.append("Momentum rígido vs. dia → use Δ_min/Vol_min por percentis rolantes (p65/p60, janela 25–30min, com clamps).")
        if "pivo_antigo" in blocks_by_gate.index and blocks_by_gate.loc["pivo_antigo","NOK"] > 20000:
            tips.append("Cooldown de pivô alto → reduza PIVO_COOLDOWN_S (6s→3s) e resete ao flip de regime.")

    # ---------- Report ----------
    md = []
    md.append(f"# Diagnóstico do dia {d or '(não inferido)'}\n")
    md.append("## Fontes usadas")
    md.append(f"- gate: {meta['gate_used']}")
    md.append(f"- trades: {meta['trades_used']}")
    md.append(f"- executor: {meta['exec_used']}")
    md.append("")
    md.append("## Funil")
    for _,r in df_funnel.iterrows():
        md.append(f"- **{r['stage']}**: {int(r['count']) if pd.notna(r['count']) else '—'}")
    md.append("")
    if blocks_by_gate is not None and not blocks_by_gate.empty:
        md.append("## Bloqueios por gate (OK/NOK)\n")
        md.append(blocks_by_gate.to_string())
        md.append("")
    if tips:
        md.append("## Dicas rápidas")
        for t in tips: md.append(f"- {t}")
        md.append("")
    md.append("_Arquivos gerados_: diag_summary.csv, diag_blocks_by_gate.csv, diag_blocks_timeline.csv, funnel.png, blocks_over_time.png\n")

    with open(out_dir / "report_oportunidades.md", "w", encoding="utf-8") as f:
        f.write("\n".join(md))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=str, default=r"C:\Projetos\RoboMiniDolar", help="Pasta raiz do projeto")
    ap.add_argument("--date", type=str, default=None, help="YYYY-MM-DD (opcional; se omitido, tenta inferir)")
    args = ap.parse_args()

    root = Path(args.root)
    payload = load_all(root, args.date)
    summarize(payload)
    print("OK: relatório gerado em", payload["meta"]["logs_dir"])

if __name__ == "__main__":
    main()
