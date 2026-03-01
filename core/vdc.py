# -*- coding: utf-8 -*-
"""
vdc.py — Vento de Cauda: ajustes adaptativos (mercado + feedback) e gates
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Tuple, Optional
from datetime import datetime, timedelta
import numpy as np
import pandas as pd

from . import constants as C


# ------------------------------------------------------------
# Estado interno do VDC
# ------------------------------------------------------------

@dataclass
class VdcState:
    last_market_update: float = 0.0
    last_feedback_update: float = 0.0
    rr_min_adj: Optional[float] = None
    delta_min_adj: Optional[int] = None
    vol_min_adj: Optional[int] = None
    last_msg: str = "-"

VDC = VdcState()


def _clamp(v, lo, hi): 
    return max(lo, min(hi, v))


# ------------------------------------------------------------
# Camada 1 — Ajuste a partir do mercado em tempo real
# ------------------------------------------------------------

def vdc_from_market(ts1s: pd.DataFrame, prev_rr: float, prev_dm: int, prev_vol: int) -> Tuple[float,int,int]:
    """
    Ajusta (RR_min, Delta_min, Vol_min) conforme condições atuais do mercado.
    Opera em passos pequenos e em período definido por C.VDC_MARKET_UPDATE_PERIOD_S.
    """
    if not C.ENABLE_VDC_MARKET_ADAPTIVE:
        return prev_rr, prev_dm, max(prev_vol, 0)

    now = datetime.now().timestamp()
    if now - VDC.last_market_update < C.VDC_MARKET_UPDATE_PERIOD_S:
        rr = VDC.rr_min_adj if VDC.rr_min_adj is not None else prev_rr
        dm = VDC.delta_min_adj if VDC.delta_min_adj is not None else prev_dm
        vv = VDC.vol_min_adj if VDC.vol_min_adj is not None else prev_vol
        return rr, dm, max(vv, 0)

    if ts1s is None or ts1s.empty:
        return prev_rr, prev_dm, max(prev_vol, 0)

    d = ts1s.copy()
    vol5 = d["Vol"].rolling(5, min_periods=1).sum().fillna(0).values
    d5   = d["Delta"].rolling(5, min_periods=1).mean().fillna(0).abs().values
    tick = d["tick"].astype(int).values

    def p(x, q):
        try:
            return int(np.percentile(x, q)) if len(x) else 0
        except Exception:
            return 0

    vol_p40 = p(vol5, 40)
    vol_p60 = p(vol5, 60)
    d_p60   = p(d5, 60)

    def slope(win):
        if len(tick) < win + 1: 
            return 0
        return int(tick[-1] - tick[-win-1])

    slope15, slope60 = slope(15), slope(60)
    trend  = (slope15>0 and slope60>0) or (slope15<0 and slope60<0)
    strong = (np.median(d5[-60:]) >= 450) if len(d5) >= 60 else False

    # room vs stop (aprox) nos últimos W segundos
    W = C.W_ROOM_S
    seg = d[d["ts"] >= (d["ts"].iloc[-1] - pd.Timedelta(seconds=W))]
    room = int(seg["tick"].max() - seg["tick"].min()) if len(seg) >= 3 else 6
    stop_typ = max(C.STOP_MIN_TICKS, 6)
    rr_est   = _clamp(room / max(1, stop_typ), *C.VDC_MARKET_RR_BOUNDS)

    rr_tgt  = 2.6 if (trend and strong) else (2.4 if (not trend and (np.median(d5[-60:]) < 300 if len(d5)>=60 else False)) else 2.5)
    dm_tgt  = _clamp(max(150, d_p60), *C.VDC_MARKET_DELTA_BOUNDS)
    vol_tgt = vol_p60 if (trend and strong) else vol_p40

    rr_prop = (rr_tgt + rr_est) / 2.0

    def step_to(prev, tgt, step, lo, hi):
        if tgt > prev:  prev = min(prev + step, tgt)
        elif tgt < prev: prev = max(prev - step, tgt)
        return _clamp(prev, lo, hi)

    rr_new  = step_to(float(prev_rr), rr_prop, C.VDC_MARKET_STEP_RR, *C.VDC_MARKET_RR_BOUNDS)
    dm_new  = int(step_to(int(prev_dm),  dm_tgt,  C.VDC_MARKET_STEP_DELTA, *C.VDC_MARKET_DELTA_BOUNDS))
    vol_new = int(max(0, step_to(int(prev_vol), vol_tgt, C.VDC_MARKET_STEP_VOL, 0, 10**9)))

    VDC.rr_min_adj, VDC.delta_min_adj, VDC.vol_min_adj = rr_new, dm_new, vol_new
    VDC.last_market_update = now
    return rr_new, dm_new, vol_new


# ------------------------------------------------------------
# Camada 2 — Ajuste corretivo por feedback de barramentos/trades
# ------------------------------------------------------------

def _csv_tail_safe(path: str, max_rows: int = 4000) -> pd.DataFrame:
    try:
        if not (path and isinstance(path, str)) or not pd.io.common.file_exists(path):
            return pd.DataFrame()
        df = pd.read_csv(path, sep=";")
        if len(df) > max_rows:
            df = df.iloc[-max_rows:].reset_index(drop=True)
        return df
    except Exception:
        return pd.DataFrame()

def vdc_feedback_update(rr_base: float, dm_base: int, vol_base: int) -> Tuple[float,int,int]:
    """
    Ajuste reativo:
      - Se muitos bloqueios num gate específico, relaxa o parâmetro relacionado.
      - Se winrate recente ruim, aperta; se excelente, relaxa.
    Usa janelas de C.VDC_LOOKBACK_MIN minutos.
    """
    if not C.ENABLE_VDC_FEEDBACK_ADAPTIVE:
        return rr_base, dm_base, max(vol_base, C.VDC_VOL_MIN_FLOOR)

    now = datetime.now().timestamp()
    if now - VDC.last_feedback_update < C.VDC_ADAPT_PERIOD_S:
        rr = VDC.rr_min_adj if VDC.rr_min_adj is not None else rr_base
        dm = VDC.delta_min_adj if VDC.delta_min_adj is not None else dm_base
        vv = VDC.vol_min_adj if VDC.vol_min_adj is not None else vol_base
        return rr, dm, max(vv, C.VDC_VOL_MIN_FLOOR)

    since_dt = datetime.now() - timedelta(minutes=C.VDC_LOOKBACK_MIN)
    noentry = _csv_tail_safe(C.CSV_NOENTRY, max_rows=8000)
    trades  = _csv_tail_safe(C.CSV_TRADES,  max_rows=4000)

    # parse datas
    def _combine_dt(df, col_date="Data", col_time="Hora"):
        try:
            return pd.to_datetime(df[col_date] + " " + df[col_time], dayfirst=True, errors="coerce")
        except Exception:
            return pd.Series([pd.NaT]*len(df))

    if not noentry.empty and {"Data","Hora"}.issubset(noentry.columns):
        noentry["_dt"] = _combine_dt(noentry, "Data", "Hora")
        noentry = noentry[noentry["_dt"] >= since_dt]

    c_rr = c_mom = c_noise = 0
    if not noentry.empty and "Motivo" in noentry.columns:
        c_rr    = int((noentry["Motivo"] == "RR_GUARD").sum())
        c_mom   = int((noentry["Motivo"] == "MOMENTUM_GATE").sum())
        c_noise = int((noentry["Motivo"] == "NOISE_GATE").sum())

    wr = None
    if not trades.empty and {"Data","Entrada_hora","Exit_reason"}.issubset(trades.columns):
        try:
            trades["_dt"] = pd.to_datetime(trades["Data"] + " " + trades["Entrada_hora"], dayfirst=True, errors="coerce")
            trades = trades[trades["_dt"] >= since_dt]
        except Exception:
            pass
        if not trades.empty:
            n_all = len(trades)
            n_win = int((trades["Exit_reason"] == "TAKE_1xX").sum())
            wr = n_win / max(1, n_all)

    rr_min  = float(rr_base)
    d_min   = int(dm_base)
    vol_min = int(max(vol_base, C.VDC_VOL_MIN_FLOOR))

    # relaxamentos por excesso de bloqueios
    if c_mom >= 5 and d_min > C.VDC_DELTA_MIN_RANGE[0]:
        d_min  = max(C.VDC_DELTA_MIN_RANGE[0], d_min - C.VDC_STEP_DELTA)
        vol_min = max(C.VDC_VOL_MIN_FLOOR, vol_min - C.VDC_STEP_VOL)
        VDC.last_msg = f"Relax Momentum: Δ_min->{d_min}, Vol_min->{vol_min} (bloqueios={c_mom})"

    if c_rr >= 5 and rr_min > C.VDC_RR_MIN_RANGE[0]:
        rr_min = _clamp(rr_min - C.VDC_STEP_RR, *C.VDC_RR_MIN_RANGE)
        VDC.last_msg = f"Relax RR: RR_min->{rr_min:.1f} (bloqueios={c_rr})"

    if c_noise >= 5:
        vol_min = max(C.VDC_VOL_MIN_FLOOR, vol_min - C.VDC_STEP_VOL)
        VDC.last_msg = f"Relax Noise: Vol_min->{vol_min} (bloqueios={c_noise})"

    # ajuste por winrate
    if wr is not None:
        if wr <= 0.35:
            rr_min = _clamp(rr_min + C.VDC_STEP_RR, *C.VDC_RR_MIN_RANGE)
            d_min  = _clamp(d_min  + C.VDC_STEP_DELTA, *C.VDC_DELTA_MIN_RANGE)
            VDC.last_msg = f"Apertou (winrate {wr:.0%}): RR_min->{rr_min:.1f}, Δ_min->{d_min}"
        elif wr >= 0.65:
            rr_min = _clamp(rr_min - C.VDC_STEP_RR, *C.VDC_RR_MIN_RANGE)
            VDC.last_msg = f"Relax (winrate {wr:.0%}): RR_min->{rr_min:.1f}"

    VDC.rr_min_adj, VDC.delta_min_adj, VDC.vol_min_adj = rr_min, int(d_min), int(vol_min)
    VDC.last_feedback_update = now

    if VDC.last_msg != "-":
        print(f"🤖 VDC-ADAPT | {VDC.last_msg}")

    return rr_min, int(d_min), int(vol_min)


# ------------------------------------------------------------
# GATES — RR Guard, Momentum, Ruído
# ------------------------------------------------------------

def gate_rr_guard(ts1s: pd.DataFrame, entry_tick: int, side: str, stop_dist: int, w_room: int, rr_min: float) -> Tuple[bool, str]:
    """
    Garante razão mínima room/stop olhando a janela recente (W segundos).
    """
    if not C.ENABLE_VENTO_DE_CAUDA or not C.ENABLE_GATE_RR:
        return True, "off"
    if ts1s is None or ts1s.empty or stop_dist <= 0:
        return True, "insuficiente"

    last_ts = ts1s["ts"].iloc[-1]
    cutoff = last_ts - timedelta(seconds=w_room)
    seg = ts1s[ts1s["ts"] >= cutoff]
    if seg.empty:
        return True, "janela_curta"

    mx = int(seg["tick"].max())
    mn = int(seg["tick"].min())
    room = (mx - entry_tick) if side == "COMPRA" else (entry_tick - mn)

    if room <= 0:
        return False, f"sem_room room={room} stop={stop_dist}"

    ok = (room / max(1, stop_dist)) >= rr_min
    return ok, f"RR={room/max(1,stop_dist):.2f} (room={room}, stop={stop_dist}, rr_min={rr_min})"


def gate_momentum(ts1s: pd.DataFrame, side: str, delta_min: int, vol_min: int, t_slope: int) -> Tuple[bool, str]:
    """
    Confirma direção/sustentação do movimento por slope, média de Δ e volume.
    """
    if not C.ENABLE_VENTO_DE_CAUDA or not C.ENABLE_GATE_MOMENTUM:
        return True, "off"
    if ts1s is None or len(ts1s) < (t_slope + 2):
        return True, "janela_curta"

    tick = ts1s["tick"].astype(int)
    slope = int(tick.iloc[-1] - tick.iloc[-min(len(tick), t_slope)])
    ma_delta = float(ts1s["Delta"].rolling(C.MA_DELTA_S, min_periods=1).mean().iloc[-1])
    vol5 = float(ts1s["Vol"].rolling(C.MA_VOLUME_S, min_periods=1).sum().iloc[-1])

    if side == "COMPRA":
        ok = (slope > 0) and (ma_delta > +delta_min) and (vol5 >= vol_min)
        det = f"slope={slope} Δ5s={ma_delta:.0f}>{delta_min} vol5={vol5:.0f}>={vol_min}"
    else:
        ok = (slope < 0) and (ma_delta < -delta_min) and (vol5 >= vol_min)
        det = f"slope={slope} Δ5s={ma_delta:.0f}<-{delta_min} vol5={vol5:.0f}>={vol_min}"
    return ok, det


def gate_ruido(ts1s: pd.DataFrame) -> Tuple[bool, str]:
    """
    Reprova entradas quando há ruído (muitos flips em poucos segundos) sem amplitude.
    """
    if not C.ENABLE_VENTO_DE_CAUDA or not C.ENABLE_GATE_NOISE:
        return True, "off"
    if ts1s is None or len(ts1s) < (C.NOISE_S + 2):
        return True, "janela_curta"

    last_ts = ts1s["ts"].iloc[-1]
    seg = ts1s[ts1s["ts"] >= last_ts - timedelta(seconds=C.NOISE_S)]
    tick = seg["tick"].astype(int).values
    if len(tick) < 3:
        return True, "janela_curta"

    flips = 0
    for i in range(2, len(tick)):
        a = tick[i-1] - tick[i-2]
        b = tick[i]   - tick[i-1]
        if a == 0 or b == 0:
            continue
        if (a > 0 and b < 0) or (a < 0 and b > 0):
            flips += 1

    rng = int(tick.max() - tick.min())
    ok = (flips <= C.NOISE_MAX_FLIPS) or (rng > C.NOISE_MAX_RANGE)
    return ok, f"flips={flips} rng={rng}"
