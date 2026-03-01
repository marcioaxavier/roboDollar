# -*- coding: utf-8 -*-
"""
pivots.py — detecção de pivôs (S2) em séries de 1s
Requer um DataFrame 1s com colunas: ["ts","Preco_last","Vol","Delta","tick"].
"""

from __future__ import annotations
import pandas as pd
import numpy as np
from typing import Tuple
from . import constants as C

# ------------------------------------------------------------
# Helpers locais
# ------------------------------------------------------------

def _ensure_cols(df: pd.DataFrame, cols: list[str]) -> bool:
    return all(c in df.columns for c in cols)

def _append_rows_csv(path: str, rows: list[dict], sep: str = ";"):
    if not rows:
        return
    try:
        pd.DataFrame(rows).to_csv(path, mode="a", header=False, index=False, sep=sep, encoding="utf-8")
    except PermissionError:
        # tentativa leve extra
        try:
            pd.DataFrame(rows).to_csv(path, mode="a", header=False, index=False, sep=sep, encoding="utf-8")
        except Exception as e:
            print(f"[PIVOTS] Falha ao gravar {path}: {e!r}")
    except Exception as e:
        print(f"[PIVOTS] Falha ao gravar {path}: {e!r}")

# ------------------------------------------------------------
# Detectores
# ------------------------------------------------------------

def reversoes_classico(ts1s: pd.DataFrame) -> pd.DataFrame:
    """
    Detector clássico (janela maior, usa flip de Delta cumulativo).
    Retorna DF com colunas: ["Tipo","ts_pivo","Deslocamento_ticks","tick_extremo","Hora_pivo"].
    """
    need = ["ts", "Delta", "tick"]
    if ts1s is None or ts1s.empty or not _ensure_cols(ts1s, need) or len(ts1s) < (12 + 3):
        return pd.DataFrame(columns=["Tipo", "ts_pivo", "Deslocamento_ticks", "tick_extremo", "Hora_pivo"])

    pt = ts1s["tick"].astype(int)
    cum_d = ts1s["Delta"].astype(float).cumsum()
    win = 12
    ev = []

    for i in range(2, len(ts1s) - win):
        # topo -> baixa
        if (pt.iloc[i - 1] >= pt.iloc[i - 2]) and (pt.iloc[i - 1] > pt.iloc[i]):
            start, end = i - 1, min(i - 1 + win, len(ts1s) - 1)
            desloc = int(pt.iloc[start] - pt.iloc[start:end + 1].min())
            flip = (cum_d.iloc[end] - cum_d.iloc[start]) < -1
            if desloc >= C.PIVO_MIN_TICKS and flip:
                ev.append(("TOP->BAIXA", ts1s["ts"].iloc[start], desloc, int(pt.iloc[start])))

        # fundo -> alta
        if (pt.iloc[i - 1] <= pt.iloc[i - 2]) and (pt.iloc[i - 1] < pt.iloc[i]):
            start, end = i - 1, min(i - 1 + win, len(ts1s) - 1)
            desloc = int(pt.iloc[start:end + 1].max() - pt.iloc[start])
            flip = (cum_d.iloc[end] - cum_d.iloc[start]) > 1
            if desloc >= C.PIVO_MIN_TICKS and flip:
                ev.append(("FUNDO->ALTA", ts1s["ts"].iloc[start], desloc, int(pt.iloc[start])))

    rev = pd.DataFrame(ev, columns=["Tipo", "ts_pivo", "Deslocamento_ticks", "tick_extremo"])
    if not rev.empty:
        rev["Hora_pivo"] = pd.to_datetime(rev["ts_pivo"]).dt.strftime("%H:%M:%S")
    return rev


def reversoes_lowlat(ts1s: pd.DataFrame) -> pd.DataFrame:
    """
    Detector rápido (low-latency) com confirmação por médias de Delta.
    Também loga (opcional) pivôs geométricos de debug em C.CSV_PIVOS_RAW.
    """
    need = ["ts", "Delta", "tick"]
    if ts1s is None or ts1s.empty or not _ensure_cols(ts1s, need) or len(ts1s) < 5:
        return pd.DataFrame(columns=["Tipo", "ts_pivo", "Deslocamento_ticks", "tick_extremo", "Hora_pivo"])

    df = ts1s.copy().reset_index(drop=True)
    pt = df["tick"].astype(int)
    d1 = df["Delta"].astype(float)
    ts = df["ts"]

    W = max(4, int(C.LOOKBACK_PIVO_S))
    ma_fast = d1.rolling(3, min_periods=1).mean()
    ma_slow = d1.rolling(5, min_periods=1).mean()

    ev = []        # pivôs oficiais (com flip)
    ev_geom = []   # pivôs geométricos (para debug)

    for i in range(2, len(df)):
        j = i - 1
        if j < 2:
            continue
        j0 = max(0, j - W)
        window_ticks = pt.iloc[j0:j + 1]
        if len(window_ticks) < 3:
            continue

        # topo
        if pt.iloc[j - 1] <= pt.iloc[j] and pt.iloc[j] > pt.iloc[j + 1 if j + 1 < len(pt) else j]:
            desloc = int(pt.iloc[j] - window_ticks.min())
            flip = (ma_fast.iloc[j] < 0) and (ma_slow.iloc[j] <= 0)
            if desloc >= C.PIVO_MIN_TICKS:
                ev_geom.append(("TOP->BAIXA", ts.iloc[j], desloc, int(pt.iloc[j]), bool(flip)))
            if desloc >= C.PIVO_MIN_TICKS and flip:
                ev.append(("TOP->BAIXA", ts.iloc[j], desloc, int(pt.iloc[j])))

        # fundo
        if pt.iloc[j - 1] >= pt.iloc[j] and pt.iloc[j] < pt.iloc[j + 1 if j + 1 < len(pt) else j]:
            desloc = int(window_ticks.max() - pt.iloc[j])
            flip = (ma_fast.iloc[j] > 0) and (ma_slow.iloc[j] >= 0)
            if desloc >= C.PIVO_MIN_TICKS:
                ev_geom.append(("FUNDO->ALTA", ts.iloc[j], desloc, int(pt.iloc[j]), bool(flip)))
            if desloc >= C.PIVO_MIN_TICKS and flip:
                ev.append(("FUNDO->ALTA", ts.iloc[j], desloc, int(pt.iloc[j])))

    rev = pd.DataFrame(ev, columns=["Tipo", "ts_pivo", "Deslocamento_ticks", "tick_extremo"])
    if not rev.empty:
        rev["Hora_pivo"] = pd.to_datetime(rev["ts_pivo"]).dt.strftime("%H:%M:%S")

    # DEBUG: salva geométricos em CSV próprio
    if C.DEBUG_LOG_PIVOTS_GEOM and ev_geom:
        rows = [{
            "Data": pd.Timestamp(x[1]).date().strftime("%d/%m/%Y"),
            "Hora_pivo": pd.Timestamp(x[1]).strftime("%H:%M:%S"),
            "Tipo": x[0],
            "Deslocamento_ticks": int(x[2]),
            "tick_extremo": int(x[3]),
            "FlipOK": int(x[4])
        } for x in ev_geom]
        _append_rows_csv(C.CSV_PIVOS_RAW, rows, sep=";")

    return rev


def reversoes(ts1s: pd.DataFrame) -> pd.DataFrame:
    """
    Wrapper que escolhe automaticamente o detector conforme o modo.
    """
    return reversoes_lowlat(ts1s) if C.USE_LOW_LATENCY else reversoes_classico(ts1s)
