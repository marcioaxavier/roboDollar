# -*- coding: utf-8 -*-
"""
adapt.py — Auto-afinador, Sticky Bias e Warm-up do Robô Pivôs
"""

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, Tuple
import numpy as np
import pandas as pd

from . import constants as C
from . import bandit as B

# ------------------------------------------------------------
# Estado do AutoAdapt
# ------------------------------------------------------------

@dataclass
class AutoAdaptState:
    # wall-clock da última entrada (para janela "X min sem entrada")
    last_entry_wall_ts: float = 0.0
    # quando foi o último ajuste automático
    last_adapt_ts: float = 0.0
    # até quando o bias fica ativo
    bias_until_ts: float = 0.0
    # alvo de bias atual (RR_min/Delta_min/Vol_min/regime)
    bias_target: Optional[Dict[str, Any]] = None

    # sticky bias (key do bandit, janela de tempo e contagem de trades/perdas)
    lock_active: bool = False
    lock_key: Optional[str] = None
    lock_until_ts: float = 0.0
    lock_trades_left: int = 0
    lock_losses: int = 0

    # warm-up
    warmup_done: bool = False
    warmup_start_ts: Optional[datetime] = None
    warmup_end_ts: Optional[datetime] = None
    warmup_target: Optional[Dict[str, Any]] = None


ADAPT = AutoAdaptState()

# ------------------------------------------------------------
# Utils
# ------------------------------------------------------------

def _percentile_rank(arr: np.ndarray, v: float) -> float:
    if arr.size == 0: return 50.0
    return 100.0 * (arr < v).mean()

def _parse_hhmm(hhmm: Optional[str], base_date: datetime.date) -> Optional[datetime]:
    if not hhmm: return None
    try:
        h, m = map(int, str(hhmm).split(":"))
        return datetime(base_date.year, base_date.month, base_date.day, h, m, 0)
    except Exception:
        return None

# ------------------------------------------------------------
# Sticky Bias
# ------------------------------------------------------------

def start_sticky_bias(band_key: str):
    ADAPT.lock_active      = True
    ADAPT.lock_key         = band_key
    ADAPT.lock_trades_left = int(C.ADAPT_STICK_TRADES)
    ADAPT.lock_losses      = 0
    ADAPT.lock_until_ts    = datetime.now().timestamp() + 60 * C.ADAPT_STICK_MINUTES
    print(f"🔒 StickyBias ON: key={band_key} por {C.ADAPT_STICK_TRADES} trades / {C.ADAPT_STICK_MINUTES}min")

def maybe_end_sticky_bias(reason: str = ""):
    if ADAPT.lock_active:
        ADAPT.lock_active = False
        print(f"🔓 StickyBias OFF {('('+reason+')') if reason else ''}")

# ------------------------------------------------------------
# Regime detector — sugere thresholds de base (antes do bandit)
# ------------------------------------------------------------

def detect_regime(ts1s: pd.DataFrame) -> dict:
    """
    Examina os últimos segundos para inferir regime e thresholds-base.
    Retorna: {"regime", "RR_min", "Delta_min", "Vol_min", "detail"}
    """
    if ts1s is None or len(ts1s) < 61:
        return {"regime": "unknown", "RR_min": 2.5, "Delta_min": 450, "Vol_min": 0, "detail": "dados_curto"}

    tick = ts1s["tick"].astype(int).values
    slope15 = int(tick[-1] - tick[max(0, len(tick) - 15)])
    slope60 = int(tick[-1] - tick[max(0, len(tick) - 60)])

    ma_delta5 = float(ts1s["Delta"].rolling(5, min_periods=1).mean().iloc[-1])
    vol5_now  = float(ts1s["Vol"].rolling(5, min_periods=1).sum().iloc[-1])
    vol5_hist = ts1s["Vol"].rolling(5, min_periods=1).sum().fillna(0).values
    pctl_vol_now = _percentile_rank(vol5_hist, vol5_now)

    seg = ts1s.iloc[-min(10, len(ts1s)):]
    tk = seg["tick"].astype(int).values
    flips = 0
    for i in range(2, len(tk)):
        a = tk[i-1]-tk[i-2]; b = tk[i]-tk[i-1]
        if a == 0 or b == 0: continue
        if (a > 0 and b < 0) or (a < 0 and b > 0): flips += 1
    rng = int(tk.max() - tk.min())

    trend_same = (slope15 > 0 and slope60 > 0) or (slope15 < 0 and slope60 < 0)
    strong_flow = abs(ma_delta5) >= 450
    low_flow    = abs(ma_delta5) < 250

    if pctl_vol_now < 30 and abs(slope15) <= 1 and abs(slope60) <= 2 and low_flow:
        return {"regime":"dead", "RR_min": 2.4, "Delta_min": 300, "Vol_min": int(np.percentile(vol5_hist, 20)),
                "detail": f"vol_pctl={pctl_vol_now:.0f} slope15={slope15} slope60={slope60} Δ5={ma_delta5:.0f}"}

    if pctl_vol_now >= 60 and trend_same and strong_flow:
        rr = 2.6 if abs(slope60) < 8 else 2.8
        return {"regime": "trend_up" if slope60>0 else "trend_down",
                "RR_min": rr, "Delta_min": 600, "Vol_min": int(np.percentile(vol5_hist, 60)),
                "detail": f"vol_pctl={pctl_vol_now:.0f} slope15={slope15} slope60={slope60} Δ5={ma_delta5:.0f}"}

    if flips >= 5 and rng <= 3:
        return {"regime":"choppy", "RR_min": 2.8, "Delta_min": 450, "Vol_min": int(np.percentile(vol5_hist, 40)),
                "detail": f"flips={flips} rng={rng} vol_pctl={pctl_vol_now:.0f}"}

    return {"regime":"neutral", "RR_min": 2.5, "Delta_min": 450, "Vol_min": int(np.percentile(vol5_hist, 40)),
            "detail": f"vol_pctl={pctl_vol_now:.0f} slope15={slope15} slope60={slope60} Δ5={ma_delta5:.0f} flips={flips} rng={rng}"}

# ------------------------------------------------------------
# Bias temporário após “X min sem entrada”
# ------------------------------------------------------------

def maybe_adapt_after_idle(ts1s: pd.DataFrame, now_ts: float):
    """
    Se passou tempo suficiente sem entradas, ativa um bias temporário
    com thresholds coerentes ao regime atual.
    """
    if now_ts < ADAPT.bias_until_ts: return
    if (now_ts - ADAPT.last_adapt_ts) < C.ADAPT_MIN_GAP_SECONDS: return
    if (now_ts - ADAPT.last_entry_wall_ts) < C.IDLE_RECHECK_S: return

    tgt = detect_regime(ts1s)
    ADAPT.bias_target   = {"RR_min": float(tgt["RR_min"]), "Delta_min": int(tgt["Delta_min"]),
                           "Vol_min": int(tgt["Vol_min"]), "regime": tgt["regime"]}
    ADAPT.bias_until_ts = now_ts + C.ADAPT_EFFECT_SECONDS
    ADAPT.last_adapt_ts = now_ts

    # log leve de console
    print(f"🧠 AutoAdapt: regime={ADAPT.bias_target['regime']} | "
          f"RR={ADAPT.bias_target['RR_min']} Δ={ADAPT.bias_target['Delta_min']} "
          f"Vol>={ADAPT.bias_target['Vol_min']} (ativo por {C.ADAPT_EFFECT_SECONDS}s)")

# ------------------------------------------------------------
# Warm-up
# ------------------------------------------------------------

def _nearest_combo_to_target(ts1s: pd.DataFrame, rr_tgt: float, dm_tgt: int, vol_tgt: int):
    """
    Seleciona a combinação válida (lista do Bandit) mais próxima do alvo sugerido pelo regime.
    """
    if ts1s is None or ts1s.empty:
        vol20 = vol40 = vol60 = 0
    else:
        vv = ts1s["Vol"].rolling(C.MA_VOLUME_S, min_periods=1).sum().fillna(0).values
        vol20, vol40, vol60 = [int(np.percentile(vv, p)) for p in (20, 40, 60)]

    combos = [(rr, dm, int(vol))
              for rr in C.BANDIT_RR_MIN
              for dm in C.BANDIT_DELTA_MIN
              for vol in (vol20, vol40, vol60)]
    if not combos:
        key = B.bandit_key(rr_tgt, dm_tgt, vol_tgt)
        return rr_tgt, dm_tgt, vol_tgt, key

    best = min(combos, key=lambda c: abs(c[0]-rr_tgt) + abs(c[1]-dm_tgt) + abs(c[2]-vol_tgt))
    rr, dm, vol = best
    return rr, dm, vol, B.bandit_key(rr, dm, vol)

def warmup_handle(ts1s: pd.DataFrame) -> bool:
    """
    Executa a fase de aquecimento:
      - Aguarda janela de leitura (C.WARMUP_READ_MIN) a partir de HORARIO_INICIO
      - Ao concluir, fixa um Sticky Bias (key do bandit) por N trades/minutos
    Retorna True quando a estratégia está liberada para operar.
    """
    if ADAPT.warmup_done:
        return True
    if ts1s is None or ts1s.empty:
        return False

    now_ts = ts1s["ts"].iloc[-1].to_pydatetime()
    day = now_ts.date()

    # define janela de warm-up
    if ADAPT.warmup_start_ts is None or ADAPT.warmup_end_ts is None:
        start = _parse_hhmm(C.HORARIO_INICIO, day)
        if start is None:
            start = datetime(day.year, day.month, day.day, now_ts.hour, now_ts.minute, 0)
        end = start + timedelta(minutes=C.WARMUP_READ_MIN)
        ADAPT.warmup_start_ts = start
        ADAPT.warmup_end_ts   = end

    # ainda antes do start
    if now_ts < ADAPT.warmup_start_ts:
        return False

    # dentro da janela de leitura
    if now_ts < ADAPT.warmup_end_ts:
        if C.WARMUP_SHOW_BANNER:
            rem = int((ADAPT.warmup_end_ts - now_ts).total_seconds())
            if rem % 15 == 0:
                print(f"⏳ WARM-UP lendo mercado... libera em {rem}s (até {ADAPT.warmup_end_ts.strftime('%H:%M:%S')})")
        return False

    # janela terminou — calcula regime e escolhe combo próximo
    seg = ts1s[(ts1s["ts"] >= pd.Timestamp(ADAPT.warmup_start_ts)) &
               (ts1s["ts"] <= pd.Timestamp(ADAPT.warmup_end_ts))]
    if seg.empty:
        ADAPT.warmup_done = True
        return True

    tgt = detect_regime(seg)
    rr_t, dm_t, vol_t = float(tgt["RR_min"]), int(tgt["Delta_min"]), int(tgt["Vol_min"])
    rr, dm, vol, key  = _nearest_combo_to_target(ts1s, rr_t, dm_t, vol_t)

    # ativa Sticky Bias de arranque
    ADAPT.lock_active      = True
    ADAPT.lock_key         = key
    ADAPT.lock_trades_left = int(C.WARMUP_LOCK_TRADES)
    ADAPT.lock_losses      = 0
    ADAPT.lock_until_ts    = datetime.now().timestamp() + 60 * C.WARMUP_LOCK_MINUTES
    ADAPT.warmup_target    = {"regime": tgt["regime"], "RR_min": rr, "Delta_min": dm, "Vol_min": vol, "key": key}

    banner = (f"🚀 WARM-UP concluído | regime={tgt['regime']} | key={key} | "
              f"RR_min={rr:.1f} Δ_min={dm} Vol_min={vol} | "
              f"lock: {C.WARMUP_LOCK_TRADES} trades / {C.WARMUP_LOCK_MINUTES} min")
    print(banner)

    ADAPT.warmup_done = True
    return True

# ------------------------------------------------------------
# Hooks para o main (para manutenção do Sticky Bias)
# ------------------------------------------------------------

def on_trade_closed(win: bool):
    """
    Deve ser chamado pelo main quando um trade fechar.
    Atualiza contadores do Sticky Bias; desarma se bater limite de perdas
    ou se acabar a janela de trades.
    """
    # decrementar slot de trades restantes no modo lock
    if ADAPT.lock_active:
        ADAPT.lock_trades_left = max(0, ADAPT.lock_trades_left - 1)
        if not win:
            ADAPT.lock_losses += 1

        # fim por limite de perdas
        if ADAPT.lock_losses >= C.ADAPT_STICK_MAX_LOSSES:
            maybe_end_sticky_bias("max_losses")
        # fim por número de trades
        elif ADAPT.lock_trades_left <= 0:
            maybe_end_sticky_bias("trades_exhausted")
        # fim por tempo
        elif datetime.now().timestamp() >= ADAPT.lock_until_ts:
            maybe_end_sticky_bias("time_exhausted")
