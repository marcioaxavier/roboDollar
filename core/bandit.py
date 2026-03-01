# -*- coding: utf-8 -*-
"""
bandit.py — seleção leve de parâmetros (RR_min, Delta_min, Vol_min)
"""

from __future__ import annotations
import os, json, re
from typing import Tuple, Optional, Dict, Any
import numpy as np
import pandas as pd
from . import constants as C

# --------------------------------------------------------------------
# Estado em disco
# --------------------------------------------------------------------

def load_state(today_key: str) -> dict:
    """
    Carrega estado do bandit (wins/losses por combinação), isolado por dia.
    """
    os.makedirs(os.path.dirname(C.BANDIT_STATE), exist_ok=True)
    st = {"today": today_key, "n": 0, "wins": {}, "losses": {}, "active_key": None}
    try:
        if os.path.exists(C.BANDIT_STATE):
            with open(C.BANDIT_STATE, "r", encoding="utf-8") as f:
                cur = json.load(f)
            if cur.get("today") == today_key:
                st = cur
    except Exception:
        pass
    return st

def save_state(state: dict):
    try:
        with open(C.BANDIT_STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

# --------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------

def bandit_key(rr: float, dmin: int, vmin: int) -> str:
    return f"RR{rr:.1f}_D{int(dmin)}_V{int(vmin)}"

def _epsilon_for(n: int) -> float:
    # decai conforme o dia avança; mesmo espírito do monolito
    return max(C.EPSILON_END, C.EPSILON_START * (0.65 ** (n // 6)))

def _vol_triplet_from_ts(ts1s: Optional[pd.DataFrame]) -> tuple[int, int, int]:
    """Extrai (pctl20, pctl40, pctl60) da soma móvel de 5s do volume."""
    if ts1s is None or ts1s.empty or "Vol" not in ts1s.columns:
        return (0, 0, 0)
    vv = ts1s["Vol"].rolling(C.MA_VOLUME_S, min_periods=1).sum().fillna(0).values
    return tuple(int(np.percentile(vv, p)) for p in (20, 40, 60))

def _score_of(state: dict, k: str) -> int:
    return int(state.get("wins", {}).get(k, 0)) - int(state.get("losses", {}).get(k, 0))

# --------------------------------------------------------------------
# API principal
# --------------------------------------------------------------------

def choose_bandit_set(
    ts1s: Optional[pd.DataFrame],
    state: dict,
    bias: Optional[Dict[str, Any]] = None,
    sticky_key: Optional[str] = None,
) -> Tuple[float, int, int, str]:
    """
    Seleciona (RR_min, Delta_min, Vol_min, key) para a próxima entrada.

    Parâmetros:
      - ts1s: série 1s com colunas ["Vol"] (usa para estimar percentis).
      - state: dict do bandit (use load_state / save_state).
      - bias: opcional {"RR_min": float, "Delta_min": int, "Vol_min": int} vindo do AutoAdapt.
      - sticky_key: opcional string "RRx.x_Dxxx_Vxxx" para forçar chave (Sticky Bias/Warmup).

    Estratégia:
      - Se sticky_key existir (ainda válido), prioriza essa chave.
      - Caso contrário, e com prob. epsilon, faz exploração (próximas do bias, se houver).
      - Senão, escolhe a melhor pelo score (wins - losses), penalizando distância do bias.
    """
    # 1) lista de combinações possíveis
    v20, v40, v60 = _vol_triplet_from_ts(ts1s)
    combos = [(rr, dm, int(vol))
              for rr in C.BANDIT_RR_MIN
              for dm in C.BANDIT_DELTA_MIN
              for vol in (v20, v40, v60)]

    if not combos:
        # fallback robusto
        rr, dm, vol = 2.5, 450, 0
        key = bandit_key(rr, dm, vol)
        state["active_key"] = key
        save_state(state)
        return rr, dm, vol, key

    # 2) Sticky Bias (se fornecido)
    if sticky_key:
        m = re.match(r"RR(\d\.\d)_D(\d+)_V(\d+)", sticky_key)
        if m:
            rr, dm, vol = float(m.group(1)), int(m.group(2)), int(m.group(3))
            key = bandit_key(rr, dm, vol)
            state["active_key"] = key
            save_state(state)
            return rr, dm, vol, key

    # 3) Exploração vs Exploração
    n = int(state.get("n", 0))
    eps = _epsilon_for(n)

    # utilitário para medir proximidade do bias (se existir)
    def bias_distance(c):
        if not bias:
            return 0.0
        rr, dm, vol = c
        return abs(rr - float(bias.get("RR_min", rr))) + \
               abs(dm - int(bias.get("Delta_min", dm))) + \
               abs(vol - int(bias.get("Vol_min", vol)))

    if np.random.random() < eps:
        # exploração — se houver bias, escolhe dentre as 5 mais próximas
        near = sorted(combos, key=bias_distance)
        pick_pool = near[:5] if len(near) >= 5 else (near or combos)
        rr, dm, vol = pick_pool[int(np.random.randint(0, len(pick_pool)))]
    else:
        # exploração — melhor score, penalizando distância do bias
        best = None
        best_score = -1e18
        for rr, dm, vol in combos:
            k = bandit_key(rr, dm, vol)
            sc = _score_of(state, k)
            if bias:
                sc = (sc * 1000.0) - bias_distance((rr, dm, vol))
            if sc > best_score:
                best_score = sc
                best = (rr, dm, vol)
        rr, dm, vol = best if best else combos[0]

    key = bandit_key(rr, dm, vol)
    state["active_key"] = key
    save_state(state)
    return rr, dm, vol, key


def update_bandit(state: dict, key: str, win: bool):
    """
    Atualiza o estado do bandit após um trade (vitória/derrota) e registra métricas.
    """
    state["n"] = int(state.get("n", 0)) + 1
    bucket = "wins" if win else "losses"
    d = state.setdefault(bucket, {})
    d[key] = int(d.get(key, 0)) + 1
    save_state(state)

    # loga métricas por chave (CSV)
    try:
        wins = int(state.get("wins", {}).get(key, 0))
        losses = int(state.get("losses", {}).get(key, 0))
        score = wins - losses

        m = re.match(r"RR(\d\.\d)_D(\d+)_V(\d+)", key)
        rr, dmin, vmin = (float(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (0.0, 0, 0)

        row = {
            "Data": pd.Timestamp.now().strftime("%d/%m/%Y"),
            "Key": key,
            "RR_min": rr,
            "Delta_min": dmin,
            "Vol_min": vmin,
            "wins": wins,
            "losses": losses,
            "score": score,
        }
        pd.DataFrame([row]).to_csv(C.BANDIT_METRICS, mode="a", header=not os.path.exists(C.BANDIT_METRICS),
                                   index=False, sep=";", encoding="utf-8")
    except Exception:
        pass
