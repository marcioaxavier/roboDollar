# -*- coding: utf-8 -*-
"""
replay_S2_AGR_identico_robo.py
=========================================================
Replay do setup S2_AGR (breakout d30+v5m+slope60) com GATES idênticos ao robô AO VIVO
(ROBO_S2_AGR_replay_live).

O que este replay faz:
- Lê DOLPRO_clean em dois formatos:
  (A) Schema FINAL (vírgula): ts,price,qty,delta   (gerado por DOLPRO_clean.py)
  (B) Schema "bruto/antigo" (ponto-e-vírgula): Hora;Tipo;Categoria;Preco;Quantidade;...;Agente
- Constrói série 1s: last price, sum vol, sum delta
- Calcula features: d30, v5m, slope60
- Aplica exatamente os mesmos gates do robô:
  * breakout thresholds (thr_d30, thr_v5m, thr_slope60)
  * midday multipliers (se ativado)
  * CLIMAX_CAP (D30_CAP_FRAC)
  * DOM_FAIL_CLOSED (histerese dom_enter/dom_hold, mas com dom_score constante do dia)
  * SLOPE_SIGN_GATE
  * DOMINANT_GATE (only_with_dominant + allow_countertrend)
  * cooldown_sec

Modo de thresholds:
- Por padrão, usa percentis do próprio dia (padrão do analyzer/replay antigo).
- Se passar --params-active, usa os thresholds do params_active.json (igual ao robô live).

Saídas:
- CSV de trades: reports/S2_AGR_1x3_trades_<dd_mm_yyyy>.csv
- JSON setup: reports/trendday_setup_<dd_mm_yyyy>.json

Observação:
Este arquivo é focado em "idêntico ao robô" no GATE de entrada.
A simulação de trade é 1s (como o replay antigo) e não replica micro-ticks intrassegundo do live.
"""
from __future__ import annotations

import os, glob, json, argparse, math, re
from dataclasses import dataclass
from datetime import datetime, date
import datetime as _dt
from typing import Dict, List, Tuple, Optional

import pandas as pd
import numpy as np

# =============================
# Constantes iguais ao robô
# =============================
WIN_D30_S = 30
WIN_V5M_S = 300
WIN_SLOPE_S = 60

# --- Anti-clímax / alinhamento de inclinação ---
D30_CAP_FRAC = 2.20   # bloqueia se |Δ30s| > (2.2 * thr_d30)
SLOPE_SIGN_MIN = 0.00 # BUY exige slope60 > 0, SELL exige slope60 < 0

# =============================
# Helpers
# =============================
def _date_slug(d: date) -> str:
    return f"{d.day:02d}_{d.month:02d}_{d.year:04d}"

def _ensure_reports_dir(root: str) -> str:
    p = os.path.join(root, "reports")
    os.makedirs(p, exist_ok=True)
    return p

def _infer_date_from_ts(df: pd.DataFrame, fallback: Optional[date]) -> date:
    try:
        if "ts" in df.columns and len(df) > 0:
            ts0 = pd.to_datetime(df["ts"].iloc[0], errors="coerce")
            if pd.notna(ts0):
                return ts0.date()
    except Exception:
        pass
    if fallback is None:
        raise ValueError("Não foi possível inferir a data. Passe --date dd/mm/yyyy.")
    return fallback

def _read_one_csv(path: str, d: Optional[date]) -> pd.DataFrame:
    """
    Suporta:
    (A) ts,price,qty,delta (csv com vírgula)
    (B) Hora;...;Preco;Quantidade;Agente (csv com ;)
    """
    # sniff rápido
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        head = f.readline().strip().lower()

    if "ts,price,qty,delta" in head:
        df = pd.read_csv(path, sep=",", engine="python", on_bad_lines="skip")
        # normaliza
        df["ts"] = pd.to_datetime(df["ts"], errors="coerce")
        df["price"] = pd.to_numeric(df["price"], errors="coerce")
        df["qty"] = pd.to_numeric(df["qty"], errors="coerce")
        df["delta"] = pd.to_numeric(df["delta"], errors="coerce")
        df = df.dropna(subset=["ts", "price", "qty", "delta"])
        return df[["ts","price","qty","delta"]]

    # formato antigo (;)
    df = pd.read_csv(path, sep=";", engine="python", on_bad_lines="skip")
    # filtro "Tipo" quando existe
    if "Tipo" in df.columns:
        df = df[df["Tipo"].astype(str).str.lower() == "trade"]

    if "Hora" not in df.columns:
        raise KeyError(f"CSV sem coluna 'Hora' (formato antigo): {path}")

    if d is None:
        raise ValueError("Para CSV antigo (Hora;...), passe --date dd/mm/yyyy (ou use arquivos com ts,price,qty,delta).")

    hora = df["Hora"].astype(str).str.replace(r"^(\d{2}:\d{2}:\d{2}):(\d{1,3})$", r"\1.\2", regex=True)
    df["ts"] = pd.to_datetime(
        f"{d.year:04d}-{d.month:02d}-{d.day:02d} " + hora,
        errors="coerce"
    )
    df = df.dropna(subset=["ts"])

    if "Preco" not in df.columns or "Quantidade" not in df.columns:
        raise KeyError(f"CSV antigo sem colunas 'Preco'/'Quantidade': {path}")

    df["price"] = pd.to_numeric(df["Preco"], errors="coerce")
    df["qty"] = pd.to_numeric(df["Quantidade"], errors="coerce")
    df = df.dropna(subset=["price","qty"])

    # delta por agressor (fallback simples)
    if "Agente" in df.columns:
        ag = df["Agente"].astype(str).str.lower()
        side = np.where(ag.str.contains("compr"), 1, np.where(ag.str.contains("vend"), -1, 0))
    else:
        side = np.zeros(len(df), dtype=int)
    df["delta"] = df["qty"] * side

    return df[["ts","price","qty","delta"]]

def load_trades(glob_pattern: str, d: Optional[date]) -> pd.DataFrame:
    files = sorted(glob.glob(glob_pattern))
    if not files:
        raise FileNotFoundError(f"Nenhum arquivo encontrado para glob: {glob_pattern}")
    parts = []
    for fp in files:
        parts.append(_read_one_csv(fp, d))
    out = pd.concat(parts, ignore_index=True)
    out = out.sort_values("ts").reset_index(drop=True)
    return out

def build_1s_series(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby(pd.Grouper(key="ts", freq="1s"))
    df1 = g.agg(price=("price","last"), vol=("qty","sum"), delta=("delta","sum")).dropna(subset=["price"])
    return df1.reset_index()

def add_features(df1: pd.DataFrame) -> pd.DataFrame:
    df1 = df1.copy()
    df1["d30"] = df1["delta"].rolling(WIN_D30_S, min_periods=WIN_D30_S).sum()
    df1["v5m"] = df1["vol"].rolling(WIN_V5M_S, min_periods=WIN_V5M_S).sum()
    df1["slope60"] = df1["price"] - df1["price"].shift(WIN_SLOPE_S)
    df1["abs_d30"] = df1["d30"].abs()
    df1["abs_slope60"] = df1["slope60"].abs()
    return df1

@dataclass
class DayStats:
    start_ts: datetime
    end_ts: datetime
    lo: float
    hi: float
    amp: float
    thr_d30: float
    thr_v5m: float
    thr_slope60: float
    dominant: str
    dom_score: float

def compute_day_stats(df1f: pd.DataFrame,
                      pctl_d30: float,
                      pctl_v5m: float,
                      pctl_slope60: float,
                      min_dom_score: float,
                      dominant_override: str = "AUTO") -> DayStats:
    dff = df1f.dropna(subset=["d30","v5m","slope60"])
    start_ts = df1f["ts"].iloc[0].to_pydatetime()
    end_ts = df1f["ts"].iloc[-1].to_pydatetime()
    lo = float(df1f["price"].min())
    hi = float(df1f["price"].max())
    amp = float(hi - lo)
    amp = amp if amp > 1e-9 else 1e-9

    thr_d30 = float(np.nanpercentile(dff["abs_d30"].values, pctl_d30))
    thr_v5m = float(np.nanpercentile(dff["v5m"].values, pctl_v5m))
    thr_s60 = float(np.nanpercentile(dff["abs_slope60"].values, pctl_slope60))

    net = float(df1f["price"].iloc[-1] - df1f["price"].iloc[0])
    dom_score = net / amp

    if dominant_override in ("UP","DOWN"):
        dominant = dominant_override
    else:
        if dom_score >= min_dom_score:
            dominant = "UP"
        elif dom_score <= -min_dom_score:
            dominant = "DOWN"
        else:
            dominant = "NEUTRAL"

    return DayStats(
        start_ts=start_ts, end_ts=end_ts, lo=lo, hi=hi, amp=amp,
        thr_d30=thr_d30, thr_v5m=thr_v5m, thr_slope60=thr_s60,
        dominant=dominant, dom_score=float(dom_score)
    )

def _load_params(path: str) -> Dict[str, object]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _extract_robo_thr(params: Dict[str, object]) -> Dict[str, object]:
    """
    Extrai os campos relevantes no mesmo formato do robô live.
    """
    out = {
        "tp": 12.0,
        "sl": 4.5,
        "cooldown_sec": 60,
        "midday_filter": False,
        "midday_start": "11:30",
        "midday_end": "13:30",
        "midday_mult_d30": 1.00,
        "midday_mult_vol": 1.05,
        "midday_mult_slope": 1.05,
        "thr_d30": None,
        "thr_v5m": None,
        "thr_slope60": None,
        "dominant": None,
        "dom_score": None,
        "allow_countertrend": False,
        "only_with_dominant": True,
        "min_dom_score_breakout": 0.40,
        "dom_enter": None,
        "dom_hold": None,
        "dom_hyst": 0.10,
    }

    if isinstance(params.get("breakout"), dict):
        b = params["breakout"]
        if "thr_d30" in b: out["thr_d30"] = float(b["thr_d30"])
        if "thr_vol5m" in b: out["thr_v5m"] = float(b["thr_vol5m"])
        if "thr_slope60" in b: out["thr_slope60"] = float(b["thr_slope60"])
        if "thr_slope60" not in b and "thr_slope60" in b:  # compat
            out["thr_slope60"] = float(b["thr_slope60"])

    if isinstance(params.get("dominant"), dict):
        d = params["dominant"]
        if "dominant" in d: out["dominant"] = str(d["dominant"]).upper()
        if "dom_score" in d: out["dom_score"] = float(d["dom_score"])
        if "allow_countertrend" in d: out["allow_countertrend"] = bool(d["allow_countertrend"])
        if "only_with_dominant" in d: out["only_with_dominant"] = bool(d["only_with_dominant"])
        if "min_dom_score_breakout" in d: out["min_dom_score_breakout"] = float(d["min_dom_score_breakout"])
        if "dom_enter" in d: out["dom_enter"] = float(d["dom_enter"])
        if "dom_hold" in d: out["dom_hold"] = float(d["dom_hold"])
        if "dom_hyst" in d: out["dom_hyst"] = float(d["dom_hyst"])

    # overrides top-level (igual ao robô)
    for k in list(out.keys()):
        if k in params and params[k] is not None:
            if k in ("midday_filter","allow_countertrend","only_with_dominant"):
                out[k] = bool(params[k])
            elif k in ("midday_start","midday_end","dominant"):
                out[k] = str(params[k]).upper()
            else:
                try:
                    out[k] = float(params[k]) if k != "cooldown_sec" else int(params[k])
                except Exception:
                    pass

    if out["dom_enter"] is None:
        out["dom_enter"] = float(out["min_dom_score_breakout"])
    if out["dom_hold"] is None:
        out["dom_hold"] = max(0.0, float(out["dom_enter"]) - float(out["dom_hyst"]))
    if out["dom_hold"] > out["dom_enter"]:
        out["dom_hold"] = out["dom_enter"]

    return out

def simulate_trade(df1: pd.DataFrame, i: int, side: int, tp: float, sl: float, max_hold_sec: int = 1800) -> Tuple[int,float,float,str]:
    entry_px = float(df1.at[i, "price"])
    target = entry_px + side * tp
    stop = entry_px - side * sl
    end = min(len(df1)-1, i + max_hold_sec)
    for j in range(i+1, end+1):
        px = float(df1.at[j, "price"])
        if side == 1:
            if px <= stop:  return j, px, (px - entry_px), "SL"
            if px >= target:return j, px, (px - entry_px), "TP"
        else:
            if px >= stop:  return j, px, (entry_px - px), "SL"
            if px <= target:return j, px, (entry_px - px), "TP"
    px = float(df1.at[end, "price"])
    pnl = (px - entry_px) if side == 1 else (entry_px - px)
    return end, px, pnl, "TIME"

def run_breakout_identico(df1: pd.DataFrame,
                          stats: DayStats,
                          thr: Dict[str, object]) -> pd.DataFrame:
    """
    Replica o mesmo gate do robô live (linha por linha), mas rodando em df1 (1s).
    """
    dff = add_features(df1).dropna(subset=["d30","v5m","slope60"]).reset_index(drop=True)

    tp = float(thr["tp"])
    sl = float(thr["sl"])
    cooldown_sec = int(thr["cooldown_sec"])

    # thresholds (do params_active ou do stats)
    thr_d30 = float(thr["thr_d30"]) if thr.get("thr_d30") is not None else float(stats.thr_d30)
    thr_v5m = float(thr["thr_v5m"]) if thr.get("thr_v5m") is not None else float(stats.thr_v5m)
    thr_slope = float(thr["thr_slope60"]) if thr.get("thr_slope60") is not None else float(stats.thr_slope60)

    dominant = str(thr.get("dominant") or stats.dominant).upper()
    dom_score = float(thr["dom_score"]) if thr.get("dom_score") is not None else float(stats.dom_score)

    dom_enter = float(thr["dom_enter"])
    dom_hold  = float(thr["dom_hold"])
    dom_on = (abs(dom_score) >= dom_enter)  # dom_score é constante no replay

    allow_ct = bool(thr.get("allow_countertrend", False))
    only_with_dom = bool(thr.get("only_with_dominant", True))

    last_entry_ts: Optional[pd.Timestamp] = None
    rows = []
    diag = {"total": len(dff), "signals": 0, "blocked_ct": 0, "blocked_midday": 0,
            "blocked_slope_sign": 0, "blocked_climax": 0, "blocked_dom": 0, "blocked_cooldown": 0}

    for idx in range(len(dff)):
        ts = dff.at[idx, "ts"]

        # cooldown
        if last_entry_ts is not None and (ts - last_entry_ts).total_seconds() < cooldown_sec:
            diag["blocked_cooldown"] += 1
            continue

        # midday multipliers (igual ao robô)
        thr_d30_i, thr_v5m_i, thr_slope_i = thr_d30, thr_v5m, thr_slope
        if bool(thr.get("midday_filter", False)):
            hhmm = pd.to_datetime(ts).strftime("%H:%M")
            if str(thr.get("midday_start","11:30")) <= hhmm <= str(thr.get("midday_end","13:30")):
                thr_d30_i *= float(thr.get("midday_mult_d30", 1.00))
                thr_v5m_i *= float(thr.get("midday_mult_vol", 1.05))
                thr_slope_i *= float(thr.get("midday_mult_slope", 1.05))

        d30 = float(dff.at[idx,"d30"])
        v5m = float(dff.at[idx,"v5m"])
        slope60 = float(dff.at[idx,"slope60"])
        abs_d30 = abs(d30)
        abs_slope = abs(slope60)

        # breakout
        if (abs_d30 < thr_d30_i) or (v5m < thr_v5m_i) or (abs_slope < thr_slope_i):
            continue

        diag["signals"] += 1

        # climax cap
        if abs_d30 > (D30_CAP_FRAC * thr_d30_i):
            diag["blocked_climax"] += 1
            continue

        # dom fail-closed
        if not dom_on:
            diag["blocked_dom"] += 1
            continue

        sig_side = 1 if d30 >= 0 else -1
        side_str = "BUY" if sig_side == 1 else "SELL"

        # slope sign gate
        if (sig_side == 1 and slope60 <= SLOPE_SIGN_MIN) or (sig_side == -1 and slope60 >= -SLOPE_SIGN_MIN):
            diag["blocked_slope_sign"] += 1
            continue

        # dominant gate
        if dominant != "NEUTRAL" and only_with_dom and (not allow_ct):
            if (dominant == "UP" and sig_side < 0) or (dominant == "DOWN" and sig_side > 0):
                diag["blocked_ct"] += 1
                continue

        exit_idx, exit_px, pnl, reason = simulate_trade(dff, idx, sig_side, tp=tp, sl=sl)
        entry_px = float(dff.at[idx,"price"])

        rows.append({
            "entry_ts": ts,
            "exit_ts": dff.at[exit_idx,"ts"],
            "side": side_str,
            "entry_px": entry_px,
            "exit_px": float(exit_px),
            "tp_pts": float(tp),
            "sl_pts": float(sl),
            "pnl_pts": float(pnl),
            "reason": reason,
            "d30": d30,
            "v5m": v5m,
            "slope60": slope60,
            "dominant": dominant,
            "dom_score": dom_score,
            "thr_d30": thr_d30_i,
            "thr_v5m": thr_v5m_i,
            "thr_slope60": thr_slope_i,
        })
        last_entry_ts = ts

    print(f"[DIAG] total={diag['total']} | signals={diag['signals']} | blocked_ct={diag['blocked_ct']} | "
          f"blocked_slope_sign={diag['blocked_slope_sign']} | blocked_climax={diag['blocked_climax']} | "
          f"blocked_dom={diag['blocked_dom']} | blocked_cooldown={diag['blocked_cooldown']} | trades={len(rows)}")
    return pd.DataFrame(rows)

def summarize(trades: pd.DataFrame) -> Tuple[int,float,float]:
    if trades.empty:
        return 0, 0.0, 0.0
    n = len(trades)
    total = float(trades["pnl_pts"].sum())
    wr = float((trades["pnl_pts"] > 0).mean() * 100.0)
    return n, wr, total

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--glob", required=True)
    ap.add_argument("--date", default=None, help="dd/mm/yyyy (obrigatório apenas para CSV antigo com 'Hora;...')")
    ap.add_argument("--trend-day", action="store_true", help="Roda o replay e grava trades CSV.")
    ap.add_argument("--analyze-day", action="store_true", help="Apenas grava setup JSON (stats/thresholds).")

    # replay / setup
    ap.add_argument("--tp", type=float, default=12.0)
    ap.add_argument("--sl", type=float, default=4.5)
    ap.add_argument("--cooldown-sec", type=int, default=60)

    # percentis (modo analyzer)
    ap.add_argument("--breakout-pctl-d30", type=float, default=70.0)
    ap.add_argument("--breakout-pctl-vol", type=float, default=65.0)
    ap.add_argument("--breakout-pctl-slope", type=float, default=75.0)

    ap.add_argument("--dominant-trend", choices=["AUTO","UP","DOWN"], default="AUTO")
    ap.add_argument("--min-dom-score", type=float, default=0.10)

    # dom fail-closed (igual robô)
    ap.add_argument("--min-dom-score-breakout", type=float, default=0.40)
    ap.add_argument("--dom-enter", type=float, default=None)
    ap.add_argument("--dom-hold", type=float, default=None)
    ap.add_argument("--dom-hyst", type=float, default=0.10)

    ap.add_argument("--allow-countertrend", action="store_true")
    ap.add_argument("--no-only-with-dominant", action="store_true")

    # midday (igual robô)
    ap.add_argument("--midday-filter", action="store_true")
    ap.add_argument("--midday-start", type=str, default="11:30")
    ap.add_argument("--midday-end", type=str, default="13:30")
    ap.add_argument("--midday-mult-d30", type=float, default=1.00)
    ap.add_argument("--midday-mult-vol", type=float, default=1.05)
    ap.add_argument("--midday-mult-slope", type=float, default=1.05)

    # modo idêntico ao robô: carregar params_active.json
    ap.add_argument("--params-active", type=str, default=None,
                    help="Se informado, usa thresholds/dominant/dom_score igual ao robô live (params_active.json).")

    args = ap.parse_args()

    d = datetime.strptime(args.date, "%d/%m/%Y").date() if args.date else None

    reports_dir = _ensure_reports_dir(args.root)

    df_raw = load_trades(args.glob, d)
    # se veio em schema final, inferimos data do próprio ts
    d_eff = _infer_date_from_ts(df_raw, d)

    print(f"[OK] {len(df_raw):,} trades carregados.")
    df1 = build_1s_series(df_raw)
    print(f"[OK] Série 1s: {len(df1):,} pontos ({df1['ts'].iloc[0].time()} → {df1['ts'].iloc[-1].time()}).")

    df1f = add_features(df1)
    stats = compute_day_stats(
        df1f,
        pctl_d30=args.breakout_pctl_d30,
        pctl_v5m=args.breakout_pctl_vol,
        pctl_slope60=args.breakout_pctl_slope,
        min_dom_score=args.min_dom_score,
        dominant_override=args.dominant_trend
    )

    # thresholds base (analyzer)
    thr = {
        "tp": float(args.tp),
        "sl": float(args.sl),
        "cooldown_sec": int(args.cooldown_sec),
        "midday_filter": bool(args.midday_filter),
        "midday_start": str(args.midday_start),
        "midday_end": str(args.midday_end),
        "midday_mult_d30": float(args.midday_mult_d30),
        "midday_mult_vol": float(args.midday_mult_vol),
        "midday_mult_slope": float(args.midday_mult_slope),
        "thr_d30": stats.thr_d30,
        "thr_v5m": stats.thr_v5m,
        "thr_slope60": stats.thr_slope60,
        "dominant": stats.dominant,
        "dom_score": stats.dom_score,
        "allow_countertrend": bool(args.allow_countertrend),
        "only_with_dominant": (not bool(args.no_only_with_dominant)),
        "min_dom_score_breakout": float(args.min_dom_score_breakout),
        "dom_enter": args.dom_enter,
        "dom_hold": args.dom_hold,
        "dom_hyst": float(args.dom_hyst),
    }

    # histerese defaults
    if thr["dom_enter"] is None:
        thr["dom_enter"] = float(thr["min_dom_score_breakout"])
    if thr["dom_hold"] is None:
        thr["dom_hold"] = max(0.0, float(thr["dom_enter"]) - float(thr["dom_hyst"]))
    if thr["dom_hold"] > thr["dom_enter"]:
        thr["dom_hold"] = thr["dom_enter"]

    # Se params-active foi passado, sobrepõe igual ao robô
    if args.params_active:
        p = _load_params(args.params_active)
        t2 = _extract_robo_thr(p)
        # aplica tp/sl/cooldown/midday também (igual live)
        thr.update(t2)
        # garante fallbacks para dominante/dom_score se não vierem do params
        if thr.get("dominant") is None:
            thr["dominant"] = stats.dominant
        if thr.get("dom_score") is None:
            thr["dom_score"] = stats.dom_score
        print(f"[MODE] usando params_active: {args.params_active}")

    print("\n=== STATS DO DIA ===")
    print(f"Data: {d_eff.strftime('%d/%m/%Y')}")
    print(f"Janela: {stats.start_ts.time()} → {stats.end_ts.time()}")
    print(f"Amplitude: {stats.amp:.1f} pts | dom_score={stats.dom_score:.3f} | dominant={stats.dominant}")
    print(f"thr_d30={float(thr.get('thr_d30') or stats.thr_d30):.1f} | thr_v5m={float(thr.get('thr_v5m') or stats.thr_v5m):.1f} | thr_slope60={float(thr.get('thr_slope60') or stats.thr_slope60):.2f}")
    print(f"dom_enter={thr['dom_enter']:.2f} dom_hold={thr['dom_hold']:.2f} | only_with_dominant={thr['only_with_dominant']} allow_ct={thr['allow_countertrend']}")

    setup = {
        "date": d_eff.strftime("%d/%m/%Y"),
        "tp": float(thr["tp"]),
        "sl": float(thr["sl"]),
        "cooldown_sec": int(thr["cooldown_sec"]),
        "midday_filter": {
            "enabled": bool(thr["midday_filter"]),
            "start": str(thr["midday_start"]),
            "end": str(thr["midday_end"]),
            "mult_d30": float(thr["midday_mult_d30"]),
            "mult_vol": float(thr["midday_mult_vol"]),
            "mult_slope": float(thr["midday_mult_slope"]),
        },
        "breakout": {
            "thr_d30": float(thr.get("thr_d30") or stats.thr_d30),
            "thr_vol5m": float(thr.get("thr_v5m") or stats.thr_v5m),
            "thr_slope60": float(thr.get("thr_slope60") or stats.thr_slope60),
            "pctl_d30": float(args.breakout_pctl_d30),
            "pctl_vol": float(args.breakout_pctl_vol),
            "pctl_slope": float(args.breakout_pctl_slope),
        },
        "dominant": {
            "dominant": str(thr.get("dominant") or stats.dominant),
            "dom_score": float(thr.get("dom_score") if thr.get("dom_score") is not None else stats.dom_score),
            "min_dom_score_breakout": float(thr["min_dom_score_breakout"]),
            "dom_enter": float(thr["dom_enter"]),
            "dom_hold": float(thr["dom_hold"]),
            "dom_hyst": float(thr["dom_hyst"]),
            "only_with_dominant": bool(thr["only_with_dominant"]),
            "allow_countertrend": bool(thr["allow_countertrend"]),
        }
    }

    setup_path = os.path.join(reports_dir, f"trendday_setup_{_date_slug(d_eff)}.json")
    with open(setup_path, "w", encoding="utf-8") as f:
        json.dump(setup, f, ensure_ascii=False, indent=2)
    print(f"[OK] setup salvo: {setup_path}")

    if args.analyze_day and not args.trend_day:
        return

    if args.trend_day:
        trades = run_breakout_identico(df1, stats, thr)
        n, wr, total = summarize(trades)
        print("\n=== REPLAY (idêntico ao robô) ===")
        print(f"N trades: {n}")
        print(f"WR: {wr:.1f}% | Total pts: {total:.2f}")

        out_path = os.path.join(reports_dir, f"S2_AGR_1x3_trades_{_date_slug(d_eff)}.csv")
        trades.to_csv(out_path, index=False, encoding="utf-8")
        print(f"[OK] Trades salvos em: {out_path}")

if __name__ == "__main__":
    main()
