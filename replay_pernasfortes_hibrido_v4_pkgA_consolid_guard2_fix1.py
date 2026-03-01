
# -*- coding: utf-8 -*-
"""
replay_pernasfortes_hibrido.py

Replay S2_AGR — modo ADAPTATIVO + "pernas fortes" + reentrada HÍBRIDA (pullback + força + proximidade de rompimento)
- Lê CSV clean no formato: ts,price,qty,delta
- Constrói série 1s (last price, sum qty, sum delta)
- Features:
  d30     = sum(delta) 30s
  v5m     = sum(qty)   5m
  slope60 = price - price.shift(60)
  rng120  = range(120s) (max-min)
- Thresholds adaptativos por percentil em janela móvel de 60min (update a cada 90s):
  thr_d30 = pctl(|d30|)
  thr_v5m = pctl(v5m)
  thr_slope = pctl(|slope60|)
- Gate PERNA_FORTE: dir coerente + força >= thr + (v5m>=thr_v5m ou |d30|>=1.6*thr_d30)
- Execução:
  1 posição por vez
  TP/SL em pontos (TP=12, SL=4.5 por default; lê do params_active.json)
- Reentrada HÍBRIDA (após TP):
  exige pullback (adaptativo via rng120), depois retomada (retrace) e entrada quando preço está próximo do "rompimento" do último extremo.
  SELL:
    - last_extreme = menor preço após saída (inicialmente preço de saída)
    - armado quando preço >= last_extreme + pullback_pts
    - permite reentrada quando:
        price <= pb_peak - retrace_min  e  price <= last_extreme + proximity_pts
  BUY: simétrico.
  Obs: rearm só após TP (não após SL). Se sinal forte inverter direção, cancela rearm.
"""

import argparse
import json
import math
from dataclasses import dataclass
from typing import Optional, Tuple, List

import numpy as np
import pandas as pd


def clamp(x: float, a: float, b: float) -> float:
    return max(a, min(b, x))


@dataclass
class Trade:
    side: str
    entry_t: pd.Timestamp
    entry_px: float
    exit_t: Optional[pd.Timestamp] = None
    exit_px: Optional[float] = None
    reason: Optional[str] = None
    d30: Optional[float] = None
    v5m: Optional[float] = None
    slope60: Optional[float] = None
    thr_d30: Optional[float] = None
    thr_v5m: Optional[float] = None
    thr_slope: Optional[float] = None
    pullback_pts: Optional[float] = None
    pb_ref: Optional[float] = None
    last_extreme: Optional[float] = None


def load_params(params_active: str) -> Tuple[float, float]:
    try:
        with open(params_active, "r", encoding="utf-8") as f:
            p = json.load(f)
        tp = float(p.get("tp", 12.0))
        sl = float(p.get("sl", 4.5))
        return tp, sl
    except Exception:
        return 12.0, 4.5


def build_sec_series(csv_path: str) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    df["ts"] = pd.to_datetime(df["ts"])
    df = df.sort_values("ts")
    # filtro simples anti-outlier
    df = df[(df["price"] > 4000) & (df["price"] < 7000)].copy()
    df = df.set_index("ts")

    start = df.index.min().floor("s")
    end = df.index.max().floor("s")

    sec = df.resample("1s").agg(price=("price", "last"), qty=("qty", "sum"), delta=("delta", "sum")).loc[start:end]
    sec["price"] = sec["price"].ffill()
    sec[["qty", "delta"]] = sec[["qty", "delta"]].fillna(0)

    sec["d30"] = sec["delta"].rolling(30, min_periods=30).sum()
    sec["v5m"] = sec["qty"].rolling(300, min_periods=300).sum()
    sec["slope60"] = sec["price"] - sec["price"].shift(60)
    sec["abs_d30"] = sec["d30"].abs()
    sec["abs_slope60"] = sec["slope60"].abs()
    sec["rng120"] = sec["price"].rolling(120, min_periods=120).max() - sec["price"].rolling(120, min_periods=120).min()
    sec["rng300"] = sec["price"].rolling(300, min_periods=300).max() - sec["price"].rolling(300, min_periods=300).min()
    return sec


def compute_thresholds(sec: pd.DataFrame, t: pd.Timestamp, win_sec: int, pctl_d30: int, pctl_v5m: int, pctl_slope: int):
    w = sec.loc[t - pd.Timedelta(seconds=win_sec): t].dropna(subset=["abs_d30", "v5m", "abs_slope60"])
    if len(w) < 600:
        return None
    return (
        float(np.nanpercentile(w["abs_d30"], pctl_d30)),
        float(np.nanpercentile(w["v5m"], pctl_v5m)),
        float(np.nanpercentile(w["abs_slope60"], pctl_slope)),
    )


def replay(
    sec: pd.DataFrame,
    tp: float,
    sl: float,
    warmup_sec: int = 900,
    win_sec: int = 3600,
    update_every: int = 90,
    pctl_d30: int = 70,
    pctl_v5m: int = 50,
    pctl_slope: int = 65,
    proximity_pts: float = 1.0,
):
    idx = sec.index
    first_valid = sec.dropna(subset=["d30", "v5m", "slope60", "rng120"]).index[0]
    trade_start = max(idx[0] + pd.Timedelta(seconds=warmup_sec), first_valid)

    sec = sec.copy()
    # Trend bias for countertrend fail-closed: based on 10-min rolling extremes (structure-aware)
    sec["hi600"] = sec["price"].rolling(600, min_periods=600).max()
    sec["lo600"] = sec["price"].rolling(600, min_periods=600).min()
    cond_down = (sec["hi600"].notna()) & (sec["price"] <= sec["hi600"] - 6.0)
    cond_up = (sec["lo600"].notna()) & (sec["price"] >= sec["lo600"] + 6.0)
    bias = pd.Series(np.nan, index=sec.index, dtype="float64")
    bias.loc[cond_down] = -1.0
    bias.loc[cond_up] = 1.0
    sec["trend_dir"] = bias.ffill().fillna(0.0).values

    # Structure extremes for minimal break confirmation (90s window)
    sec["hi90"] = sec["price"].rolling(90, min_periods=90).max()
    sec["lo90"] = sec["price"].rolling(90, min_periods=90).min()

    # Pro-trend structure (Package A): breakout of last 60s extremes (shifted)
    sec["hi60_prev"] = sec["price"].rolling(60, min_periods=60).max().shift(1)
    sec["lo60_prev"] = sec["price"].rolling(60, min_periods=60).min().shift(1)


    trades: List[Trade] = []
    open_trade: Optional[Trade] = None

    # rearm state
    rearm_active = False
    rearm_dir = None  # 'SELL' or 'BUY'
    last_extreme = None
    pb_peak = None
    pb_trough = None
    pullback_pts = None
    retrace_min = None
    armed_pullback = False

    # countertrend confirmation (2 windows)
    ct_streak = 0
    ct_side = None

    thr = None
    next_update = trade_start

    # Package A: pro-trend confirmation streak state
    trend_streak = 0
    trend_side_streak = None

    for t in idx[idx.get_loc(trade_start):]:
        row = sec.loc[t]
        if thr is None or t >= next_update:
            thr = compute_thresholds(sec, t, win_sec, pctl_d30, pctl_v5m, pctl_slope)
            next_update = t + pd.Timedelta(seconds=update_every)
        if thr is None:
            continue

        thr_d30, thr_v5m, thr_slope = thr
        price = float(row["price"])
        rng120 = row["rng120"]

        # Atualiza tracking do rearm em TODO tick (mesmo quando não está "strong")
        if rearm_active and not pd.isna(rng120):
            rng120 = float(rng120)
            if pullback_pts is None:
                pullback_pts = clamp(0.35 * rng120, 1.5, 4.5)
                retrace_min = max(0.5, 0.2 * pullback_pts)

            if rearm_dir == "SELL":
                pb_peak = max(pb_peak, price)
                last_extreme = min(last_extreme, price)
                if (not armed_pullback) and (price >= last_extreme + pullback_pts):
                    armed_pullback = True
            else:
                pb_trough = min(pb_trough, price)
                last_extreme = max(last_extreme, price)
                if (not armed_pullback) and (price <= last_extreme - pullback_pts):
                    armed_pullback = True

        # Exit logic
        if open_trade is not None:
            if open_trade.side == "SELL":
                pnl = open_trade.entry_px - price
                if pnl >= tp:
                    open_trade.exit_t, open_trade.exit_px, open_trade.reason = t, price, "TP"
                elif pnl <= -sl:
                    open_trade.exit_t, open_trade.exit_px, open_trade.reason = t, price, "SL"
            else:
                pnl = price - open_trade.entry_px
                if pnl >= tp:
                    open_trade.exit_t, open_trade.exit_px, open_trade.reason = t, price, "TP"
                elif pnl <= -sl:
                    open_trade.exit_t, open_trade.exit_px, open_trade.reason = t, price, "SL"

            if open_trade.exit_t is not None:
                trades.append(open_trade)

                # Rearm apenas após TP
                if open_trade.reason == "TP":
                    rearm_active = True
                    rearm_dir = open_trade.side
                    last_extreme = open_trade.exit_px
                    pb_peak = last_extreme
                    pb_trough = last_extreme
                    pullback_pts = None
                    retrace_min = None
                    armed_pullback = False
                else:
                    rearm_active = False

                open_trade = None
            continue

        # Entry gate (perna forte)
        d30 = row["d30"]
        v5m = row["v5m"]
        slope60 = row["slope60"]
        if pd.isna(d30) or pd.isna(v5m) or pd.isna(slope60) or pd.isna(rng120):
            continue

        d30 = float(d30)
        v5m = float(v5m)
        slope60 = float(slope60)
        # Consolidação guard (mínimo e seguro): bloqueia apenas quando o mercado está "sem espaço" E sem força
        rng300 = row.get("rng300", np.nan)
        if not pd.isna(rng300):
            if float(rng300) < (0.75 * tp):
                if (abs(slope60) < thr_slope) and (abs(d30) < thr_d30):
                    continue
        

        dir_ok = (np.sign(d30) == np.sign(slope60)) and (np.sign(d30) != 0)
        if not dir_ok:
            continue

        strong = (abs(d30) >= thr_d30) and (abs(slope60) >= thr_slope) and ((v5m >= thr_v5m) or (abs(d30) >= thr_d30 * 1.6))
        if not strong:
            continue

        side = "BUY" if slope60 > 0 else "SELL"

        trend_side = None
        td = row.get("trend_dir", 0.0)
        try:
            td = float(td)
        except Exception:
            td = 0.0
        if td > 0:
            trend_side = "BUY"
        elif td < 0:
            trend_side = "SELL"
        is_counter = (trend_side is not None) and (side != trend_side)

        if is_counter:
            # Fail-closed contra-tendência: precisa ser MUITO mais forte + 2 confirmações + quebra mínima de estrutura
            hi90 = row.get("hi90", np.nan)
            lo90 = row.get("lo90", np.nan)

            struct_ok = False
            if side == "BUY" and not pd.isna(hi90):
                struct_ok = price >= float(hi90)
            elif side == "SELL" and not pd.isna(lo90):
                struct_ok = price <= float(lo90)

            force_ok = (abs(d30) >= thr_d30 * 1.8) and (abs(slope60) >= thr_slope * 1.4) and ((v5m >= thr_v5m * 1.1) or (abs(d30) >= thr_d30 * 2.4))
            ok = force_ok and struct_ok

            if ok and ct_side == side:
                ct_streak += 1
            elif ok:
                ct_side = side
                ct_streak = 1
            else:
                ct_side = None
                ct_streak = 0

            if ct_streak < 2:
                continue
        else:
            ct_side = None
            ct_streak = 0

            # Package A: evitar entradas falsas pró-tendência
            if trend_side is None:
                # sem tendência definida -> fail-closed
                trend_streak = 0
                trend_side_streak = None
                continue
            if side != trend_side:
                # não é pró-tendência (se trend_side existe, isso seria contra)
                trend_streak = 0
                trend_side_streak = None
                continue
            hi60_prev = row.get("hi60_prev", np.nan)
            lo60_prev = row.get("lo60_prev", np.nan)
            struct_trend_ok = False
            if side == "BUY" and not pd.isna(hi60_prev):
                struct_trend_ok = price >= float(hi60_prev)
            elif side == "SELL" and not pd.isna(lo60_prev):
                struct_trend_ok = price <= float(lo60_prev)
            if not struct_trend_ok:
                trend_streak = 0
                trend_side_streak = None
                continue
            # 2 confirmações seguidas
            if trend_side_streak == side:
                trend_streak += 1
            else:
                trend_side_streak = side
                trend_streak = 1
            if trend_streak < 2:
                continue

        # cancela rearm se direção inverter com força
        if rearm_active and side != rearm_dir and (abs(d30) >= thr_d30 * 1.2) and (abs(slope60) >= thr_slope):
            rearm_active = False

        if rearm_active:
            allow = False
            if armed_pullback and side == rearm_dir:
                if side == "SELL":
                    allow = (price <= pb_peak - retrace_min) and (price <= last_extreme + proximity_pts)
                else:
                    allow = (price >= pb_trough + retrace_min) and (price >= last_extreme - proximity_pts)

            if allow:
                open_trade = Trade(
                    side=side,
                    entry_t=t,
                    entry_px=price,
                    d30=d30,
                    v5m=v5m,
                    slope60=slope60,
                    thr_d30=thr_d30,
                    thr_v5m=thr_v5m,
                    thr_slope=thr_slope,
                    pullback_pts=pullback_pts,
                    pb_ref=(pb_peak if side == "SELL" else pb_trough),
                    last_extreme=last_extreme,
                )
                rearm_active = False
        else:
            open_trade = Trade(
                side=side,
                entry_t=t,
                entry_px=price,
                d30=d30,
                v5m=v5m,
                slope60=slope60,
                thr_d30=thr_d30,
                thr_v5m=thr_v5m,
                thr_slope=thr_slope,
            )

    return trades


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True, help="Caminho para DOLPRO_clean.csv (ts,price,qty,delta)")
    ap.add_argument("--params-active", default="params_active.json", help="params_active.json (tp/sl)")
    ap.add_argument("--warmup-sec", type=int, default=900)
    ap.add_argument("--win-sec", type=int, default=3600)
    ap.add_argument("--update-every", type=int, default=90)
    ap.add_argument("--pctl-d30", type=int, default=70)
    ap.add_argument("--pctl-v5m", type=int, default=50)
    ap.add_argument("--pctl-slope", type=int, default=65)
    ap.add_argument("--proximity-pts", type=float, default=1.0)
    args = ap.parse_args()

    tp, sl = load_params(args.params_active)
    sec = build_sec_series(args.csv)
    trades = replay(
        sec,
        tp=tp,
        sl=sl,
        warmup_sec=args.warmup_sec,
        win_sec=args.win_sec,
        update_every=args.update_every,
        pctl_d30=args.pctl_d30,
        pctl_v5m=args.pctl_v5m,
        pctl_slope=args.pctl_slope,
        proximity_pts=args.proximity_pts,
    )

    tp_n = sum(1 for t in trades if t.reason == "TP")
    sl_n = sum(1 for t in trades if t.reason == "SL")
    pnl = sum((t.entry_px - t.exit_px) if t.side == "SELL" else (t.exit_px - t.entry_px) for t in trades)

    print("============================================================")
    print("REPLAY PERNAS FORTES — MODO HÍBRIDO (pullback + força + proximidade)")
    print("============================================================")
    print(f"CSV: {args.csv}")
    print(f"TP={tp:.1f} | SL={sl:.1f}")
    print(f"Warmup={args.warmup_sec}s | Janela={args.win_sec}s | Update={args.update_every}s")
    print(f"Percentis: d30={args.pctl_d30} | v5m={args.pctl_v5m} | slope={args.pctl_slope}")
    print(f"Trades: {len(trades)} | TP: {tp_n} | SL: {sl_n} | PnL: {pnl:.1f} pts")
    print("------------------------------------------------------------")
    for i, t in enumerate(trades, 1):
        pb = "" if t.pullback_pts is None else f" | pb={t.pullback_pts:.2f} | last_ext={t.last_extreme:.1f}"
        print(
            f"{i:02d} {t.side:4s}  ENTR {t.entry_t} @ {t.entry_px:.1f}  ->  SAIR {t.exit_t} @ {t.exit_px:.1f}  ({t.reason})"
            f" | d30={t.d30:.0f} v5m={t.v5m:.0f} slope60={t.slope60:.1f}"
            f" | thr_d30={t.thr_d30:.0f} thr_v5m={t.thr_v5m:.0f} thr_slope={t.thr_slope:.1f}{pb}"
        )


if __name__ == "__main__":
    main()