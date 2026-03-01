# -*- coding: utf-8 -*-
"""
replay_setup_S2_AGR_1x3_trendday_v3n.py
=========================================================
Trend Day Analyzer + Replay (DOLPRO_clean) — Breakout Trend-Follow

Objetivo (v3n):
- Manter o que funcionou no v3k (breakout por d30+vol5m+slope60)
- Evitar entradas contra o movimento dominante (trend-follow), a menos que explicitamente permitido
- Loader robusto para DOLPRO_clean em fatias (múltiplos CSVs)

Entrada:
  --root ROOT
  --glob GLOB                ex: C:\\Projetos\\RoboMiniDolar\\historico\\DOLPRO_clean_10_12_2025_*.csv
  --date dd/mm/yyyy
Modos:
  --analyze-day              apenas analisa e grava setup JSON
  --trend-day                roda o replay
Breakout:
  --enable-breakout          ativa lógica breakout (default ON em --trend-day)
  --tp 12 --sl 4.5
  --cooldown-sec 60
  --breakout-pctl-d30 70
  --breakout-pctl-vol 65
  --breakout-pctl-slope 75
Dominância:
  --dominant-trend AUTO|UP|DOWN
  --min-dom-score 0.10
  --allow-countertrend       permite operar contra dominante
  --no-only-with-dominant     desliga bloqueio por dominante (equivalente ao comportamento permissivo)

Saídas:
  reports/trendday_setup_<date>.json
  reports/S2_AGR_1x3_trades_<date>.csv
"""
from __future__ import annotations


# --- Anti-clímax / alinhamento de inclinação (reduz stops em trend-day) ---
# Em dias de tendência, picos extremos de Δ30s costumam ocorrer perto de exaustão (blow-off),
# e entradas logo após esse pico tendem a devolver e estopar com SL 4.5.
# Estas travas são propositalmente simples e "baratas" (só usam métricas já calculadas).
D30_CAP_FRAC = 2.20   # bloqueia entrada se |Δ30s| > (D30_CAP_FRAC * thr_d30)  (≈ topo do dia)
SLOPE_SIGN_MIN = 0.00 # exige slope60 alinhado ao lado (BUY: slope60 > 0, SELL: slope60 < 0)
import os, glob, json, argparse, math, re
from dataclasses import dataclass
from datetime import datetime, date
import datetime as _dt
from typing import Dict, List, Tuple, Optional

import pandas as pd
import numpy as np

BOOT = True

# -----------------------------
# Helpers
# -----------------------------
def _date_slug(d: date) -> str:
    return f"{d.day:02d}_{d.month:02d}_{d.year:04d}"

def _ensure_reports_dir(root: str) -> str:
    p = os.path.join(root, "reports")
    os.makedirs(p, exist_ok=True)
    return p

# --- Time helpers (janela de miolo do dia) ---

def _parse_hhmm(s: str) -> Tuple[int, int]:
    """Parse 'HH:MM' -> (hour, minute)."""
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(s).strip())
    if not m:
        raise ValueError(f"Hora inválida (esperado HH:MM): {s}")
    h = int(m.group(1))
    mi = int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ValueError(f"Hora fora do intervalo: {s}")
    return h, mi

def _in_intraday_window(ts: pd.Timestamp, start_hhmm: str, end_hhmm: str) -> bool:
    """Retorna True se ts (horário) está dentro de [start, end). Não suporta janela que vira o dia."""
    sh, sm = _parse_hhmm(start_hhmm)
    eh, em = _parse_hhmm(end_hhmm)
    start = _dt.time(sh, sm)
    end = _dt.time(eh, em)
    t = ts.to_pydatetime().time()
    if end <= start:
        # janela que vira o dia não é suportada nesta versão (por simplicidade)
        return False
    return (t >= start) and (t < end)

def _read_one_csv(path: str) -> pd.DataFrame:
    # DOLPRO_clean normalmente vem com ; e colunas:
    # Hora;Tipo;Categoria;Preco;Preco_fmt;Quantidade;Codigo_Agressao_raw;Codigo_Corretora_raw;Agente
    df = pd.read_csv(path, sep=";", engine="python")
    return df

def load_trades(glob_pattern: str, d: date) -> pd.DataFrame:
    files = sorted(glob.glob(glob_pattern))
    if not files:
        raise FileNotFoundError(f"Nenhum arquivo encontrado para glob: {glob_pattern}")
    parts = []
    for fp in files:
        df = _read_one_csv(fp)
        # filtro "Tipo" quando existe
        if "Tipo" in df.columns:
            df = df[df["Tipo"].astype(str).str.lower() == "trade"]
        # ts
        if "Hora" not in df.columns:
            raise KeyError(f"CSV sem coluna 'Hora': {fp}")
        # Hora pode ser HH:MM:SS:ms
        # normaliza separador de ms para "."
        hora = df["Hora"].astype(str).str.replace(r"^(\d{2}:\d{2}:\d{2}):(\d{1,3})$", r"\1.\2", regex=True)
        df["ts"] = pd.to_datetime(
            f"{d.year:04d}-{d.month:02d}-{d.day:02d} " + hora,
            errors="coerce"
        )
        df = df.dropna(subset=["ts"])
        # preço e quantidade
        if "Preco" not in df.columns or "Quantidade" not in df.columns:
            raise KeyError(f"CSV sem colunas esperadas 'Preco'/'Quantidade': {fp}")
        df["price"] = pd.to_numeric(df["Preco"], errors="coerce")
        df["qty"] = pd.to_numeric(df["Quantidade"], errors="coerce")
        df = df.dropna(subset=["price", "qty"])
        # delta por agressor
        if "Agente" in df.columns:
            ag = df["Agente"].astype(str).str.lower()
            side = np.where(ag.str.contains("compr"), 1, np.where(ag.str.contains("vend"), -1, 0))
        else:
            side = np.zeros(len(df), dtype=int)
        df["delta"] = df["qty"] * side
        parts.append(df[["ts","price","qty","delta"]])

    out = pd.concat(parts, ignore_index=True)
    out = out.sort_values("ts").reset_index(drop=True)
    return out

def build_1s_series(df: pd.DataFrame) -> pd.DataFrame:
    # agrega por 1s: last price, sum qty, sum delta
    g = df.groupby(pd.Grouper(key="ts", freq="1s"))
    df1 = g.agg(price=("price","last"), vol=("qty","sum"), delta=("delta","sum")).dropna(subset=["price"])
    df1 = df1.reset_index()
    return df1

def add_features(df1: pd.DataFrame) -> pd.DataFrame:
    # rolling sums
    df1 = df1.copy()
    df1["d30"] = df1["delta"].rolling(30, min_periods=30).sum()
    df1["d15"] = df1["delta"].rolling(15, min_periods=15).sum()
    df1["v5m"] = df1["vol"].rolling(300, min_periods=300).sum()
    # slope60 in points
    df1["slope60"] = (df1["price"] - df1["price"].shift(60))
    # abs helpers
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
    pctl_d30: float
    pctl_v5m: float
    pctl_slope60: float
    dominant: str         # UP/DOWN/NEUTRAL
    dom_score: float      # signed fraction of amplitude

def compute_day_stats(df1: pd.DataFrame,
                      pctl_d30: float,
                      pctl_v5m: float,
                      pctl_slope60: float,
                      min_dom_score: float,
                      dominant_override: str = "AUTO") -> DayStats:
    dff = df1.dropna(subset=["d30","v5m","slope60"])
    start_ts = df1["ts"].iloc[0].to_pydatetime()
    end_ts = df1["ts"].iloc[-1].to_pydatetime()
    lo = float(df1["price"].min())
    hi = float(df1["price"].max())
    amp = float(hi - lo)
    amp = amp if amp > 1e-9 else 1e-9

    thr_d30 = float(np.nanpercentile(dff["abs_d30"].values, pctl_d30))
    thr_v5m = float(np.nanpercentile(dff["v5m"].values, pctl_v5m))
    thr_s60 = float(np.nanpercentile(dff["abs_slope60"].values, pctl_slope60))

    # dominante por deslocamento líquido / amplitude
    net = float(df1["price"].iloc[-1] - df1["price"].iloc[0])
    dom_score = net / amp  # [-1, +1]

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
        pctl_d30=thr_d30, pctl_v5m=thr_v5m, pctl_slope60=thr_s60,
        dominant=dominant, dom_score=float(dom_score)
    )

def simulate_trade(df1: pd.DataFrame, i: int, side: int, tp: float, sl: float, max_hold_sec: int = 1800) -> Tuple[int,float,float,str]:
    """
    side: +1 BUY, -1 SELL
    Retorna: exit_index, exit_price, pnl_pts, reason
    """
    entry_px = float(df1.at[i, "price"])
    target = entry_px + side * tp
    stop = entry_px - side * sl

    # percorre futuros segundos
    end = min(len(df1)-1, i + max_hold_sec)
    for j in range(i+1, end+1):
        px = float(df1.at[j, "price"])
        # BUY: stop se px <= stop; tp se px >= target
        # SELL: stop se px >= stop; tp se px <= target
        if side == 1:
            if px <= stop:
                return j, px, (px - entry_px), "SL"
            if px >= target:
                return j, px, (px - entry_px), "TP"
        else:
            if px >= stop:
                return j, px, (entry_px - px), "SL"
            if px <= target:
                return j, px, (entry_px - px), "TP"

    # time exit
    px = float(df1.at[end, "price"])
    pnl = (px - entry_px) if side == 1 else (entry_px - px)
    return end, px, pnl, "TIME"

def run_breakout(df1: pd.DataFrame,
                 stats: DayStats,
                 tp: float,
                 sl: float,
                 cooldown_sec: int,
                 allow_countertrend: bool,
                 only_with_dominant: bool,
                 midday_filter: bool,
                 midday_start: str,
                 midday_end: str,
                 midday_mult_d30: float,
                 midday_mult_vol: float,
                 midday_mult_slope: float,
                                  min_dom_score_breakout: float = 0.40) -> pd.DataFrame:
    dff = add_features(df1).dropna(subset=["d30","v5m","slope60"]).reset_index(drop=True)
    dominant = stats.dominant

    last_entry_ts = None
    rows = []
    signals = blocked_ct = blocked_gap = blocked_slope_sign = blocked_climax = blocked_cooldown = blocked_dom = 0

    for idx in range(len(dff)):
        ts = dff.at[idx, "ts"]
        # cooldown
        if last_entry_ts is not None:
            if (ts - last_entry_ts).total_seconds() < cooldown_sec:
                blocked_cooldown += 1
                continue

        # breakout condition
        if (dff.at[idx,"abs_d30"] < stats.pctl_d30) or (dff.at[idx,"v5m"] < stats.pctl_v5m) or (dff.at[idx,"abs_slope60"] < stats.pctl_slope60):
            continue

        signals += 1
        if abs(stats.dom_score) < min_dom_score_breakout:
            blocked_dom += 1
            continue
        d30 = float(dff.at[idx,"d30"])
        sig_side = 1 if d30 >= 0 else -1

        # bloqueio por dominante
        if dominant != "NEUTRAL" and only_with_dominant and (not allow_countertrend):
            if (dominant == "UP" and sig_side < 0) or (dominant == "DOWN" and sig_side > 0):
                blocked_ct += 1
                continue

        
        # Filtro de miolo do dia (midday): dentro da janela, exige breakout mais forte (multiplicadores).
        if midday_filter:
            try:
                ts_val = dff.at[idx, "ts"] if "ts" in dff.columns else dff.index[idx]
                ts_dt = pd.to_datetime(ts_val)
                hhmm = ts_dt.strftime("%H:%M")
                if midday_start <= hhmm <= midday_end:
                    thr_d30_m = float(stats.pctl_d30) * float(midday_mult_d30)
                    thr_v5m_m = float(stats.pctl_v5m) * float(midday_mult_vol)
                    thr_slope_m = float(stats.pctl_slope60) * float(midday_mult_slope)
                    if (float(dff.at[idx, "abs_d30"]) < thr_d30_m) or (float(dff.at[idx, "v5m"]) < thr_v5m_m) or (float(dff.at[idx, "abs_slope60"]) < thr_slope_m):
                        blocked_gap += 1
                        continue
            except Exception:
                # Fail-open: se não conseguirmos avaliar o horário/thresholds, não bloqueia.
                pass

        # Anti-clímax: evita entrar em pico extremo de Δ30s (exaustão)
        if abs(d30) > (D30_CAP_FRAC * float(stats.pctl_d30)):
            blocked_climax += 1
            continue

        # Alinhamento simples com a inclinação (evita BUY com slope60 negativo e vice-versa)
        slope60_now = float(dff.at[idx, "slope60"]) if "slope60" in dff.columns else 0.0
        if (sig_side == 1 and slope60_now <= SLOPE_SIGN_MIN) or (sig_side == -1 and slope60_now >= -SLOPE_SIGN_MIN):
            blocked_slope_sign += 1
            continue

# executa trade
        exit_idx, exit_px, pnl, reason = simulate_trade(dff, idx, sig_side, tp=tp, sl=sl)
        entry_px = float(dff.at[idx,"price"])
        side_str = "BUY" if sig_side==1 else "SELL"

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
            "d30": float(dff.at[idx,"d30"]),
            "v5m": float(dff.at[idx,"v5m"]),
            "slope60": float(dff.at[idx,"slope60"]),
            "dominant": dominant,
            "dom_score": float(stats.dom_score),
        })
        last_entry_ts = ts

    out = pd.DataFrame(rows)
    print(f"[DIAG] total={len(dff)} | signals={signals} | blocked_ct={blocked_ct} | blocked_gap={blocked_gap} | blocked_slope_sign={blocked_slope_sign} | blocked_climax={blocked_climax} | blocked_dom={blocked_dom} | blocked_cooldown={blocked_cooldown} | trades={len(out)}")
    return out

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
    ap.add_argument("--date", required=True, help="dd/mm/yyyy")
    ap.add_argument("--analyze-day", action="store_true")
    ap.add_argument("--trend-day", action="store_true")

    ap.add_argument("--tp", type=float, default=12.0)
    ap.add_argument("--sl", type=float, default=4.5)

    ap.add_argument("--enable-breakout", action="store_true", help="Ativa modo breakout (recomendado no trend-day).")
    ap.add_argument("--cooldown-sec", type=int, default=60)

    # --- Filtro de miolo do dia (reduz trades ruins no meio do pregão) ---
    ap.add_argument("--midday-filter", action="store_true",
                    help="Se ativado, aumenta as exigências de breakout dentro da janela intradiária (ex.: 11:30–13:30).")
    ap.add_argument("--midday-start", type=str, default="11:30")
    ap.add_argument("--midday-end", type=str, default="13:30")
    ap.add_argument("--midday-mult-d30", type=float, default=1.00,
                    help="Multiplicador sobre thr_d30 dentro da janela. Ex.: 1.10 exige 10% mais." )
    ap.add_argument("--midday-mult-vol", type=float, default=1.05,
                    help="Multiplicador sobre thr_vol5m dentro da janela. Ex.: 1.10 exige 10% mais." )
    ap.add_argument("--midday-mult-slope", type=float, default=1.05,
                    help="Multiplicador sobre thr_slope60 dentro da janela. Ex.: 1.10 exige 10% mais." )

    ap.add_argument("--breakout-pctl-d30", type=float, default=70.0)
    ap.add_argument("--breakout-pctl-vol", type=float, default=65.0)
    ap.add_argument("--breakout-pctl-slope", type=float, default=75.0)

    ap.add_argument("--dominant-trend", choices=["AUTO","UP","DOWN"], default="AUTO")
    ap.add_argument("--min-dom-score", type=float, default=0.10)
    ap.add_argument("--min-dom-score-breakout", type=float, default=0.40,
                   help="Só operar breakout se abs(dom_score) >= este valor (gate fail-closed).")

    ap.add_argument("--dom-enter", type=float, default=None,
                    help="Histerese (A): liga o gate DOM quando abs(dom_score) >= dom_enter. Default: min_dom_score_breakout.")
    ap.add_argument("--dom-hold", type=float, default=None,
                    help="Histerese (A): mantém o gate DOM ligado enquanto abs(dom_score) >= dom_hold. Default: dom_enter - dom_hyst.")
    ap.add_argument("--dom-hyst", type=float, default=0.10,
                    help="Histerese (A): gap entre dom_enter e dom_hold (default 0.10).")
    ap.add_argument("--allow-countertrend", action="store_true")
    ap.add_argument("--no-only-with-dominant", action="store_true",
                    help="Se ativado, não bloqueia entradas contra o dominante (mesmo com allow-countertrend=OFF).")

    args = ap.parse_args()

    # --- Sujeitão A: Histerese no gate de dominância (DOM) ---
    # dom_enter: liga o gate; dom_hold: mantém ligado com limiar menor (evita ping-pong do score).
    if getattr(args, "dom_enter", None) is None:
        args.dom_enter = float(getattr(args, "min_dom_score_breakout", 0.40))
    if getattr(args, "dom_hyst", None) is None:
        args.dom_hyst = 0.10
    if getattr(args, "dom_hold", None) is None:
        args.dom_hold = max(0.0, float(args.dom_enter) - float(args.dom_hyst))
    # Garantias
    if args.dom_hold > args.dom_enter:
        args.dom_hold = args.dom_enter


    if BOOT:
        print("[BOOT] trendday_v3n carregado.")
        print("========================================================================")
        print("REPLAY S2_AGR_1x3 — Trend Day Analyzer / Replay (Delta por Agente) — v3n")
        print("========================================================================")

    d = datetime.strptime(args.date, "%d/%m/%Y").date()
    reports_dir = _ensure_reports_dir(args.root)

    df_raw = load_trades(args.glob, d)
    print(f"[OK] {len(df_raw):,} trades carregados (pós-filtro Trade quando possível).")
    df1 = build_1s_series(df_raw)
    print(f"[OK] Série 1s construída: {len(df1):,} pontos ({df1['ts'].iloc[0].time()} → {df1['ts'].iloc[-1].time()}).")

    df1f = add_features(df1)
    stats = compute_day_stats(
        df1f,
        pctl_d30=args.breakout_pctl_d30,
        pctl_v5m=args.breakout_pctl_vol,
        pctl_slope60=args.breakout_pctl_slope,
        min_dom_score=args.min_dom_score,
        dominant_override=args.dominant_trend
    )

    print("\n=== TREND DAY ANALYZER ===")
    print(f"Janela: {stats.start_ts.time()} → {stats.end_ts.time()}")
    # min/max
    ts_lo = df1.loc[df1["price"].idxmin(), "ts"]
    ts_hi = df1.loc[df1["price"].idxmax(), "ts"]
    print(f"Mínima: {stats.lo:.1f} @ {ts_lo.time()} | Máxima: {stats.hi:.1f} @ {ts_hi.time()} | Amplitude: {stats.amp:.1f} pts")
    print(f"[PCTL] |Δ30s| p{int(args.breakout_pctl_d30)} = {stats.pctl_d30:.1f}")
    print(f"[PCTL] Vol_5m p{int(args.breakout_pctl_vol)} = {stats.pctl_v5m:.1f}")
    print(f"[PCTL] |slope60| p{int(args.breakout_pctl_slope)} = {stats.pctl_slope60:.2f}")
    print(f"[DOM]  dominant={stats.dominant} | score={stats.dom_score:.3f} | allow_countertrend={bool(args.allow_countertrend)}")

    setup = {
        "date": args.date,
        "tp": args.tp,
        "sl": args.sl,
        "cooldown_sec": args.cooldown_sec,
        "midday_filter": {
            "enabled": bool(args.midday_filter),
            "start": args.midday_start,
            "end": args.midday_end,
            "mult_d30": float(args.midday_mult_d30),
            "mult_vol": float(args.midday_mult_vol),
            "mult_slope": float(args.midday_mult_slope),
        },
        "breakout": {
            "pctl_d30": args.breakout_pctl_d30,
            "pctl_vol": args.breakout_pctl_vol,
            "pctl_slope": args.breakout_pctl_slope,
            "thr_d30": stats.pctl_d30,
            "thr_vol5m": stats.pctl_v5m,
            "thr_slope60": stats.pctl_slope60,
        },
        "dominant": {
            "mode": args.dominant_trend,
            "min_dom_score": args.min_dom_score,
            "dominant": stats.dominant,
            "dom_score": stats.dom_score,
        }
    }

    setup_path = os.path.join(reports_dir, f"trendday_setup_{_date_slug(d)}.json")
    with open(setup_path, "w", encoding="utf-8") as f:
        json.dump(setup, f, ensure_ascii=False, indent=2)
    print(f"[OK] setup salvo:        {setup_path}")

    if args.analyze_day and not args.trend_day:
        return

    if args.trend_day:
        # breakout default ON no trend-day
        enable_breakout = True if args.enable_breakout or True else False
        if not enable_breakout:
            print("[WARN] --trend-day sem --enable-breakout não faz nada nesta versão.")
            return

        only_with_dom = (not args.no_only_with_dominant)
        trades = run_breakout(
            df1, stats,
            tp=float(args.tp), sl=float(args.sl),
            cooldown_sec=int(args.cooldown_sec),
            allow_countertrend=bool(args.allow_countertrend),
            only_with_dominant=bool(only_with_dom),
            midday_filter=bool(args.midday_filter),
            midday_start=str(args.midday_start),
            midday_end=str(args.midday_end),
            midday_mult_d30=float(args.midday_mult_d30),
            midday_mult_vol=float(args.midday_mult_vol),
            midday_mult_slope=float(args.midday_mult_slope),
            min_dom_score_breakout=float(args.min_dom_score_breakout),
        )
        n, wr, total = summarize(trades)
        print("\n=== REPLAY (breakout d30+vol + slope) ===")
        print(f"N trades: {n}")
        print(f"WR: {wr:.1f}% | Total pts: {total:.2f}")

        out_path = os.path.join(reports_dir, f"S2_AGR_1x3_trades_{_date_slug(d)}.csv")
        try:
            trades.to_csv(out_path, index=False, encoding="utf-8")
        except PermissionError:
            # Arquivo provavelmente aberto (Excel). Salva com sufixo para não travar o replay.
            import time as _time
            alt = out_path.replace(".csv", f"_alt_{_time.strftime('%H%M%S')}.csv")
            trades.to_csv(alt, index=False, encoding="utf-8")
            out_path = alt

        print(f"[OK] Trades salvos em: {out_path}")

if __name__ == "__main__":
    main()